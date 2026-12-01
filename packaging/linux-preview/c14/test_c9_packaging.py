import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('c9_runtime',Path(__file__).with_name('runtime.py'))
r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)


class C9PackagingTests(unittest.TestCase):
    def test_relocated_resources_and_hostile_parent_environment(self):
        with tempfile.TemporaryDirectory() as d:
            original=Path(d)/'original';original.mkdir()
            (original/'resources/hf/hub').mkdir(parents=True)
            file=original/'resources/hf/hub/pinned-ref';file.write_text('fixed-commit')
            h=hashlib.sha256(file.read_bytes()).hexdigest()
            (original/'manifest.json').write_text(json.dumps({'format':1,'files':{'resources/hf/hub/pinned-ref':h}}))
            relocated=Path(d)/'relocated bundle';shutil.move(original,relocated)
            self.assertEqual(r.manifest(relocated)['format'],1)
            with patch.object(r,'ROOT',relocated),patch.dict(os.environ,{'HF_HOME':'/host/cache','HF_HUB_CACHE':'/host/hub','DOCLING_ARTIFACTS_PATH':'/host/models','DOCKET_EMBED_TOKENIZER':'heuristic'}):
                env=r.isolated_env(Path(d)/'library')
            self.assertEqual(env['HF_HOME'],str(relocated/'resources/hf'))
            self.assertEqual(env['HF_HUB_CACHE'],str(relocated/'resources/hf/hub'))
            self.assertEqual(env['HF_HUB_OFFLINE'],'1')
            self.assertEqual(env['DOCKET_EMBED_TOKENIZER'],'Qwen/Qwen3-Embedding-0.6B')
            self.assertNotIn('DOCLING_ARTIFACTS_PATH',env)
            file=relocated/'resources/hf/hub/pinned-ref';file.unlink()
            with self.assertRaisesRegex(r.PreviewError,'no download attempted'):
                r.manifest(relocated,full=False)

    def test_missing_and_corrupted_installed_ocr_are_refused(self):
        with tempfile.TemporaryDirectory() as d:
            prefix=Path(d);folder=prefix/'lib/python3.12/site-packages/rapidocr/models';folder.mkdir(parents=True)
            python=prefix/'bin/python';python.parent.mkdir();python.touch()
            state={'python':[3,12],'prefix':str(prefix),'origin':str(prefix/'lib/python3.12/site-packages/docket/__init__.py'),'versions':{}}
            m={'runtime_packages':{},'installed_ocr_files':{'det.pth':hashlib.sha256(b'verified').hexdigest()}}
            fake=subprocess.CompletedProcess([],0,stdout=json.dumps(state))
            with patch.object(r.subprocess,'run',return_value=fake):
                with self.assertRaisesRegex(r.PreviewError,'No download attempted'):
                    r.verify_environment(python,m,require_stamp=False)
                (folder/'det.pth').write_bytes(b'corrupt')
                with self.assertRaisesRegex(r.PreviewError,'No download attempted'):
                    r.verify_environment(python,m,require_stamp=False)
                (folder/'det.pth').write_bytes(b'verified')
                self.assertEqual(r.verify_environment(python,m,require_stamp=False),state)


if __name__=='__main__':unittest.main()
