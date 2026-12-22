import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import ocr_device


def engine(text="Hello there", error=None):
    found = Mock(side_effect=error) if error else Mock(return_value=([[None, text, 1.0]], None))
    return found


class OcrDeviceTest(unittest.TestCase):
    def setUp(self):
        self.state = {}
        patches = [
            patch.object(ocr_device.core, "load_state", side_effect=lambda: dict(self.state)),
            patch.object(ocr_device.core, "update_state", side_effect=lambda **c: self.state.update(c)),
            patch.object(ocr_device, "runtime", return_value=("1.24", ("DmlExecutionProvider", "CPUExecutionProvider"))),
            patch.object(ocr_device, "force_cpu", None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.image = np.zeros((40, 400, 3), np.uint8)

    def make(self, cpu, gpu, times):
        clock = iter(times)
        self.state.clear()
        with patch.object(ocr_device, "build", side_effect=lambda provider, **_: gpu if provider else cpu):
            made = ocr_device.Engine()
            with patch.object(ocr_device, "measure", side_effect=lambda e, images: next(clock)):
                made(self.image)
        return made

    def test_card_is_used_only_when_clearly_faster_and_reads_the_same(self):
        cpu, gpu = engine(), engine()
        made = self.make(cpu, gpu, [(40, 40, [["a"]]), (20, 5, [["a"]])])
        self.assertIs(made.active, gpu)
        self.assertEqual(self.state["ocr_test"]["device"], "gpu")
        made = self.make(cpu, gpu, [(40, 40, [["a"]]), (35, 30, [["a"]])])
        self.assertIs(made.active, cpu)
        made = self.make(cpu, gpu, [(40, 40, [["a"]]), (10, 5, [["b"]])])
        self.assertIs(made.active, cpu)

    def test_lighter_card_wins_when_about_as_fast(self):
        self.assertTrue(ocr_device.better((40, 40), (42, 10)))
        self.assertFalse(ocr_device.better((40, 40), (50, 10)))

    def test_saved_result_is_reused_without_a_new_test(self):
        self.state["ocr_test"] = {"provider": "DmlExecutionProvider", "runtime": "1.24", "device": "gpu"}
        cpu, gpu = engine(), engine()
        with patch.object(ocr_device, "build", side_effect=lambda provider, **_: gpu if provider else cpu), \
                patch.object(ocr_device, "measure") as measure:
            made = ocr_device.Engine()
            made(self.image)
        measure.assert_not_called()
        gpu.assert_called_once()

    def test_any_error_on_the_card_falls_back_to_the_processor(self):
        self.state["ocr_test"] = {"provider": "DmlExecutionProvider", "runtime": "1.24", "device": "gpu"}
        cpu, gpu = engine("Hello"), engine(error=RuntimeError("device lost"))
        with patch.object(ocr_device, "build", side_effect=lambda provider, **_: gpu if provider else cpu):
            made = ocr_device.Engine()
            self.assertEqual(made(self.image)[0][0][1], "Hello")
            made(self.image)
        self.assertEqual(gpu.call_count, 1)
        self.assertEqual(self.state["ocr_test"]["device"], "cpu")

    def test_card_that_does_not_start_leaves_the_processor(self):
        cpu = engine()

        def build(provider, **_):
            if provider:
                raise RuntimeError("no DirectX 12")
            return cpu

        with patch.object(ocr_device, "build", side_effect=build):
            made = ocr_device.Engine()
            made(self.image)
        self.assertIs(made.active, cpu)
        self.assertEqual(self.state["ocr_test"]["device"], "cpu")

    def test_processor_only_setting_skips_the_card(self):
        self.state["ocr_cpu"] = True
        cpu = engine()
        with patch.object(ocr_device, "build", return_value=cpu) as build:
            made = ocr_device.Engine()
            made(self.image)
        build.assert_called_once_with(None)
        self.assertNotIn("ocr_test", self.state)

    def test_switching_to_processor_takes_effect_at_once(self):
        self.state["ocr_test"] = {"provider": "DmlExecutionProvider", "runtime": "1.24", "device": "gpu"}
        cpu, gpu = engine(), engine()
        with patch.object(ocr_device, "build", side_effect=lambda provider, **_: gpu if provider else cpu):
            made = ocr_device.Engine()
            ocr_device.set_force_cpu(True)
            made(self.image)
        gpu.assert_not_called()
        cpu.assert_called_once()

    def test_no_card_runtime_means_processor_without_a_test(self):
        cpu = engine()
        with patch.object(ocr_device, "runtime", return_value=("1.32", ("CPUExecutionProvider",))), \
                patch.object(ocr_device, "build", return_value=cpu), \
                patch.object(ocr_device, "measure") as measure:
            made = ocr_device.Engine()
            made(self.image)
        measure.assert_not_called()
        self.assertIs(made.active, cpu)


if __name__ == "__main__":
    unittest.main()
