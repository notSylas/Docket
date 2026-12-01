import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('runtime',Path(__file__).with_name('runtime.py'))
r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)

class Prerequisites(unittest.TestCase):
    def test_missing_ensurepip_has_actionable_error_before_mutation(self):
        find=r.importlib.util.find_spec
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/'untouched parent'/'environment'
            with patch.object(r.importlib.util,'find_spec',side_effect=lambda n: None if n=='ensurepip' else find(n)):
                with self.assertRaisesRegex(r.PreviewError,'python3.12-venv'):
                    r.install(target,{})
            self.assertFalse(target.parent.exists())
    def test_developer_interpreter_is_rejected_before_mutation(self):
        with patch.object(r.sys,'prefix','/developer/venv'):
            with self.assertRaisesRegex(r.PreviewError,'system interpreter'):
                r.install(Path('/must-not-create'),{})
    def test_missing_xkbcommon_x11_has_actionable_error(self):
        real=r.ctypes.CDLL
        with patch.object(r.ctypes,'CDLL',side_effect=lambda n: (_ for _ in ()).throw(OSError('missing')) if n=='libxkbcommon-x11.so.0' else real(n)):
            with self.assertRaisesRegex(r.PreviewError,'libxkbcommon-x11-0'):
                r.native_prerequisites()

    def test_missing_native_provenance_does_not_create_partial_bundle(self):
        spec=importlib.util.spec_from_file_location('repack',Path(__file__).with_name('repack.py'))
        repack=importlib.util.module_from_spec(spec);spec.loader.exec_module(repack)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);out=root/'candidate'
            with patch.object(repack,'sha',return_value=repack.BASE_SHA):
                with self.assertRaises(FileNotFoundError):
                    repack.build(root/'base.tar.gz',out,root/'notices',root/'bin',root/'missing-receipt.json')
            self.assertFalse(out.exists())

    def test_system_prerequisites_do_not_download(self):
        self.assertFalse(r.installation_prerequisites()['network_downloads'])
    def test_wrapper_and_cpu_refresh_are_explicit(self):
        source=Path(__file__).with_name('build.py').read_text()
        self.assertIn('exec /usr/bin/python3 -I',source)
        self.assertIn('torchvision==0.29.0+cpu',source)
        self.assertIn('setuptools==84.0.0',source)

if __name__=='__main__':unittest.main()
