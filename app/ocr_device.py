"""Picks the processor or the graphics card for OCR by timing both on this PC.

The card is used only when it is clearly faster or clearly lighter for the
processor, and any error on it falls back to the processor for good.
"""
import os
import threading
import time

from app import core

DEBUG = bool(os.environ.get("SPOLSZCZENIE_DEBUG"))
GPU_PROVIDERS = ("DmlExecutionProvider", "MIGraphXExecutionProvider", "ROCMExecutionProvider")
FASTER = .7
LIGHTER = .5
SIMILAR = 1.1
ROUNDS = 3

force_cpu = None
_lock = threading.Lock()


def set_force_cpu(value):
    global force_cpu
    force_cpu = bool(value)
    core.update_state(ocr_cpu=force_cpu)


def forced():
    global force_cpu
    if force_cpu is None:
        force_cpu = bool(core.load_state().get("ocr_cpu"))
    return force_cpu


def runtime():
    try:
        import onnxruntime
    except Exception:
        return None, ()
    try:
        return onnxruntime.__version__, tuple(onnxruntime.get_available_providers())
    except Exception:
        return onnxruntime.__version__, ()


def gpu_provider():
    version, providers = runtime()
    return next((p for p in GPU_PROVIDERS if p in providers), None)


def build(provider, **options):
    from rapidocr_onnxruntime import RapidOCR
    if provider == "DmlExecutionProvider":
        options.update(det_use_dml=True, rec_use_dml=True, cls_use_dml=True)
    engine = RapidOCR(**options)
    if provider is None:
        return engine
    parts = (engine.text_det.infer, engine.text_rec.session, engine.text_cls.infer)
    if provider != "DmlExecutionProvider":
        from onnxruntime import InferenceSession
        for part in parts:
            old = part.session
            part.session = InferenceSession(old._model_path, sess_options=old.get_session_options(),
                                            providers=[provider, "CPUExecutionProvider"])
    if any(part.session.get_providers()[0] != provider for part in parts):
        raise RuntimeError(f"{provider} nie przyjął modelu OCR")
    return engine


def texts(result):
    rows = result[0] if isinstance(result, tuple) else result
    return [row[1] for row in rows or ()]


def measure(engine, images):
    for image in images:
        engine(image, use_cls=False)
    wall = cpu = 0.0
    found = []
    for _ in range(ROUNDS):
        for image in images:
            started, used = time.perf_counter(), time.process_time()
            result = engine(image, use_cls=False)
            wall += time.perf_counter() - started
            cpu += time.process_time() - used
            found.append(texts(result))
    calls = ROUNDS * len(images)
    return wall / calls * 1000, cpu / calls * 1000, found


def better(cpu, gpu):
    cpu_ms, cpu_load = cpu
    gpu_ms, gpu_load = gpu
    return gpu_ms <= cpu_ms * FASTER or (gpu_ms <= cpu_ms * SIMILAR and gpu_load <= cpu_load * LIGHTER)


def samples(image):
    import numpy as np
    image = np.ascontiguousarray(image)
    h, w = image.shape[:2]
    return [image, np.ascontiguousarray(image[:, :max(32, int(w * .8))])]


def saved_choice(provider):
    test = core.load_state().get("ocr_test")
    version, _ = runtime()
    if isinstance(test, dict) and test.get("provider") == provider and test.get("runtime") == version:
        return test.get("device")
    return None


def remember(provider, device, cpu=None, gpu=None, reason=""):
    version, _ = runtime()
    test = {"provider": provider, "runtime": version, "device": device, "reason": reason}
    if cpu:
        test["cpu_ms"], test["cpu_load_ms"] = round(cpu[0], 1), round(cpu[1], 1)
    if gpu:
        test["gpu_ms"], test["gpu_load_ms"] = round(gpu[0], 1), round(gpu[1], 1)
    core.update_state(ocr_test=test)
    if DEBUG:
        print(f"OCR: wybrano {'kartę graficzną' if device == 'gpu' else 'procesor'} ({provider}); "
              f"procesor {test.get('cpu_ms', '?')} ms (obciążenie {test.get('cpu_load_ms', '?')} ms), "
              f"karta {test.get('gpu_ms', '?')} ms (obciążenie {test.get('gpu_load_ms', '?')} ms)"
              + (f"; {reason}" if reason else ""), flush=True)


class Engine:
    """Callable like RapidOCR. Starts on the processor, tests the card on the first real frame."""

    def __init__(self, **options):
        self.options = options
        self.cpu = build(None, **options)
        self.active = self.cpu
        self.gpu = None
        self.provider = None if forced() else gpu_provider()
        self.pending = self.provider is not None
        if self.pending and saved_choice(self.provider) is not None:
            self.pending = False
            if saved_choice(self.provider) == "gpu":
                self.use_gpu()
            elif DEBUG:
                print("OCR: procesor (zapisany wynik testu)", flush=True)

    def use_gpu(self):
        try:
            self.gpu = self.gpu or build(self.provider, **self.options)
            self.active = self.gpu
            if DEBUG:
                print(f"OCR: karta graficzna ({self.provider})", flush=True)
        except Exception as error:
            self.active = self.cpu
            remember(self.provider, "cpu", reason=f"karta nie ruszyła: {error}")

    def test(self, image):
        with _lock:
            choice = saved_choice(self.provider)
            if choice is None:
                images = samples(image)
                cpu_ms, cpu_load, cpu_found = measure(self.cpu, images)
                cpu = (cpu_ms, cpu_load)
                try:
                    self.gpu = build(self.provider, **self.options)
                    gpu_ms, gpu_load, gpu_found = measure(self.gpu, images)
                except Exception as error:
                    self.gpu = None
                    return remember(self.provider, "cpu", cpu, reason=f"karta nie ruszyła: {error}")
                gpu = (gpu_ms, gpu_load)
                if gpu_found != cpu_found:
                    choice, reason = "cpu", "karta czyta inaczej niż procesor"
                elif better(cpu, gpu):
                    choice, reason = "gpu", ""
                else:
                    choice, reason = "cpu", "karta nie jest wyraźnie szybsza ani lżejsza"
                remember(self.provider, choice, cpu, gpu, reason)
        if choice == "gpu" and not force_cpu:
            self.use_gpu()
        else:
            self.gpu = None

    def __call__(self, image, **options):
        if self.pending and not force_cpu:
            self.pending = False
            try:
                self.test(image)
            except Exception as error:
                self.active = self.cpu
                remember(self.provider, "cpu", reason=f"test się nie udał: {error}")
        if force_cpu:
            self.active = self.cpu
        elif self.gpu is not None:
            self.active = self.gpu
        if self.active is self.cpu:
            return self.cpu(image, **options)
        try:
            return self.active(image, **options)
        except Exception as error:
            self.active, self.gpu = self.cpu, None
            remember(self.provider, "cpu", reason=f"błąd na karcie: {error}")
            return self.cpu(image, **options)
