"""Checks on a build machine that OCR starts and reads a line, on the card or the processor."""
import os
import sys
import tempfile
import time

os.environ.setdefault("SPOLSZCZENIE_DEBUG", "1")


def main():
    import cv2
    import numpy as np
    state = tempfile.mkdtemp()
    os.environ["APPDATA"] = os.environ["XDG_CONFIG_HOME"] = state
    from app import ocr_device
    print("onnxruntime:", *ocr_device.runtime(), flush=True)
    image = np.full((150, 1500, 3), 24, np.uint8)
    cv2.putText(image, "Silver Palace needs a careful detective tonight.", (30, 95),
                cv2.FONT_HERSHEY_SIMPLEX, 1.4, (245, 245, 245), 3, cv2.LINE_AA)
    engine = ocr_device.Engine(intra_op_num_threads=1, inter_op_num_threads=1,
                               det_limit_side_len=960, det_limit_type="max")
    for attempt in range(2):
        started = time.perf_counter()
        result, _ = engine(image, use_cls=False)
        found = " ".join(ocr_device.texts(result))
        print(f"odczyt {attempt + 1}: {round((time.perf_counter() - started) * 1000)} ms, "
              f"{'karta' if engine.active is not engine.cpu else 'procesor'}: {found!r}", flush=True)
        if "Palace" not in found:
            sys.exit("OCR nie przeczytał linii testowej")


if __name__ == "__main__":
    main()
