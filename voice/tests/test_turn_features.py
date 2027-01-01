"""The turn model's audio features (tools/turn_server.py). Needs NumPy and ONNX Runtime (.venv-kitten); skipped without them."""
import pathlib, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
try:
    import numpy as np
    import turn_server
except ImportError:
    turn_server = None


@unittest.skipIf(turn_server is None, "NumPy or ONNX Runtime is not installed here")
class Features(unittest.TestCase):
    def audio(self):
        return (np.random.default_rng(0).standard_normal(8 * 16000) * 0.05).astype(np.float32)

    def test_shape_and_range(self):
        f = turn_server.features(self.audio())
        self.assertEqual((f.shape, f.dtype), ((1, 80, 800), np.float32))
        self.assertTrue(np.isfinite(f).all())
        self.assertLessEqual(float(f.max() - f.min()), 2.0 + 1e-6)          # 8 decades below the peak, divided by 4
        self.assertTrue(np.isfinite(turn_server.features(np.zeros(8 * 16000, np.float32))).all())

    def test_same_numbers_as_the_library_it_replaced(self):
        try:
            from transformers import WhisperFeatureExtractor
        except ImportError:
            self.skipTest("transformers is not installed")
        a = self.audio()
        want = WhisperFeatureExtractor(chunk_length=8)(a, sampling_rate=16000, return_tensors="np", padding="max_length",
                                                       max_length=8 * 16000, truncation=True, do_normalize=True).input_features
        self.assertLess(float(np.abs(turn_server.features(a) - want).max()), 1e-4)


if __name__ == "__main__":
    unittest.main()
