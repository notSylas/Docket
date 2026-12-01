#!/usr/bin/env python3
"""Inventory bundled wheel licences and selected existing parser assets offline.

Metadata claims are recorded for review; this is not a licence-compliance or
provenance attestation. Cache symlinks are resolved before hashing/copying.
"""
import argparse
from email.parser import BytesParser
import hashlib
import json
from pathlib import Path
import zipfile


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--bundle', type=Path, required=True)
    p.add_argument('--hub', type=Path)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    result = {'wheel_metadata': [], 'existing_external_cache': {},
              'warning': 'Wheel metadata and cached model cards are declarations, not full redistribution review. External cache is not bundled.'}
    for path in sorted((a.bundle / 'wheelhouse').glob('*.whl')):
        with zipfile.ZipFile(path) as z:
            meta = BytesParser().parsebytes(z.read(next(n for n in z.namelist() if n.endswith('.dist-info/METADATA'))))
            result['wheel_metadata'].append({
                'wheel': path.name, 'sha256': digest(path), 'name': meta['Name'], 'version': meta['Version'],
                'license_expression': str(meta['License-Expression']) if meta['License-Expression'] else None,
                'license': str(meta['License']) if meta['License'] else None,
                'license_classifiers': [v for v in meta.get_all('Classifier', []) if v.startswith('License ::')],
                'license_files': {n: hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist()
                                  if '.dist-info/' in n and any(s in n.lower() for s in ['license', 'copying', 'notice'])},
                'embedded_model_files': [n for n in z.namelist() if n.lower().endswith(('.safetensors', '.onnx', '.pth', '.pt', '.bin'))],
                'embedded_model_sha256': {n: hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist()
                                          if n.lower().endswith(('.safetensors', '.onnx', '.pt', '.bin'))},
            })
    if a.hub:
        for name in ['models--docling-project--docling-layout-heron', 'models--docling-project--docling-models']:
            root = a.hub / name
            if not root.is_dir():
                result['existing_external_cache'][name] = {'missing': True}
                continue
            result['existing_external_cache'][name] = {
                'refs': {p.name: p.read_text().strip() for p in (root / 'refs').iterdir()},
                'files': {str(p.relative_to(root)): {'bytes': p.stat().st_size, 'sha256': digest(p)}
                          for p in sorted((root / 'snapshots').rglob('*')) if p.is_file()},
                'model_card_license_headers': {str(p.relative_to(root)): '\n'.join(p.read_text().splitlines()[:4])
                                               for p in (root / 'snapshots').glob('*/README.md')},
            }
    a.output.write_text(json.dumps(result, indent=2))
    print(len(result['wheel_metadata']), 'wheels inventoried; no network or parser invoked')


if __name__ == '__main__':
    main()
