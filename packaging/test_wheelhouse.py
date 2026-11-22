import importlib.util
import tempfile
import unittest
import zipfile
from pathlib import Path

spec = importlib.util.spec_from_file_location("verify", Path(__file__).with_name("verify-wheelhouse.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class WheelhouseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lock = self.root / "lock.txt"
        self.lock.write_text("torch==2.14.0+cpu\ntorchvision==0.29.0+cpu\n")
        self.wh = self.root / "wheels"
        self.wh.mkdir()
        self.wheel("docket", "0.1.0")
        self.wheel("torch", "2.14.0+cpu")
        self.wheel("torchvision", "0.29.0+cpu")

    def wheel(self, name, version, suffix=""):
        with zipfile.ZipFile(self.wh / f"{name}-{version}{suffix}.whl", "w") as z:
            z.writestr(f"{name}-{version}.dist-info/METADATA", f"Name: {name}\nVersion: {version}\n")

    def test_cpu_pair(self):
        self.assertEqual(module.verify(self.lock, self.wh), 3)

    def test_vendored_metadata_is_not_a_second_distribution(self):
        with zipfile.ZipFile(next(self.wh.glob("docket*.whl")), "a") as z:
            z.writestr("docket/_vendor/helper.dist-info/METADATA", "Name: helper\nVersion: 1\n")
        self.assertEqual(module.verify(self.lock, self.wh), 3)

    def test_gpu_wheel(self):
        self.wheel("nvidia-cublas", "13")
        with self.assertRaisesRegex(ValueError, "GPU wheel"):
            module.verify(self.lock, self.wh)

    def test_conflicting_torch(self):
        self.wheel("torch", "2.14.0")
        with self.assertRaises(ValueError):
            module.verify(self.lock, self.wh)

    def test_wrong_cpu_version(self):
        self.lock.write_text("torch==2.13.0+cpu\ntorchvision==0.29.0+cpu\n")
        with self.assertRaisesRegex(ValueError, "unpinned wheel"):
            module.verify(self.lock, self.wh)

    def test_missing_wheel(self):
        next(self.wh.glob("torchvision*.whl")).unlink()
        with self.assertRaisesRegex(ValueError, "missing wheels"):
            module.verify(self.lock, self.wh)

    def test_source_archive(self):
        (self.wh / "dependency.tar.gz").touch()
        with self.assertRaisesRegex(ValueError, "non-wheel"):
            module.verify(self.lock, self.wh)


if __name__ == "__main__":
    unittest.main()
