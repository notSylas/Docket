#!/usr/bin/env python3
"""Read-only C9 input audit. Never imports a parser or acquires assets."""
import argparse
from email.parser import BytesParser
import hashlib
import json
from pathlib import Path
import zipfile


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--c8-inventory', type=Path, required=True)
    p.add_argument('--pip-cache', type=Path, required=True)
    p.add_argument('--hub', type=Path, required=True)
    p.add_argument('--ocr-models', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    old = json.loads(a.c8_inventory.read_text())
    expected = {w['sha256']: w for w in old['wheel_metadata']}
    found = {}
    cpu_wheels = []
    rapidocr_licenses = {}
    rapidocr_registry = ''
    for path in sorted(a.pip_cache.rglob('*')):
        if not path.is_file() or path.suffix not in ('.body', '.whl'):
            continue
        with path.open('rb') as stream:
            if stream.read(4) != b'PK\x03\x04':
                continue
        try:
            with zipfile.ZipFile(path) as z:
                metadata = [n for n in z.namelist() if n.endswith('.dist-info/METADATA')]
                if len(metadata) != 1:
                    continue
                m = BytesParser().parsebytes(z.read(metadata[0]))
                digest = sha(path)
                if digest in expected:
                    found[digest] = str(path)
                if m['Name'].lower() in ('torch', 'torchvision') and '+cpu' in m['Version']:
                    cpu_wheels.append({'name': m['Name'], 'version': m['Version'], 'sha256': digest,
                                       'path': str(path), 'requires': m.get_all('Requires-Dist', [])})
                if m['Name'] == 'rapidocr' and m['Version'] == '3.10.0':
                    rapidocr_registry = z.read('rapidocr/default_models.yaml').decode()
                    rapidocr_licenses = {n: {'sha256': hashlib.sha256(z.read(n)).hexdigest(),
                                             'text': z.read(n).decode()}
                                           for n in z.namelist() if n.endswith(('MODEL_LICENSES.md', '/LICENSE'))}
        except zipfile.BadZipFile:
            continue
    wheels = [{**w, 'cached_path': found.get(w['sha256']),
               'verified_cached_bytes': w['sha256'] in found} for w in old['wheel_metadata']]
    assets = {}
    for repo, spec in old['existing_external_cache'].items():
        assets[repo] = {'refs': {}, 'files': {}, 'license_declarations': spec['model_card_license_headers']}
        for ref, revision in spec['refs'].items():
            path = a.hub / repo / 'refs' / ref
            actual = path.read_text().strip() if path.is_file() else None
            assets[repo]['refs'][ref] = {'expected': revision, 'actual': actual, 'match': actual == revision}
        for name, expected_file in spec['files'].items():
            path = a.hub / repo / name
            present = path.is_file()
            actual_hash = sha(path) if present else None
            assets[repo]['files'][name] = {**expected_file, 'present': present,
                'resolved_path': str(path.resolve()), 'actual_sha256': actual_hash,
                'verified': present and actual_hash == expected_file['sha256'] and path.stat().st_size == expected_file['bytes']}
    ocr = {}
    for name in ('PP-OCRv6_det_small.pth', 'ch_ppocr_mobile_v2.0_cls_mobile.pth', 'PP-OCRv6_rec_small.pth', 'ppocrv6_dict.txt'):
        path = a.ocr_models / name
        ocr[name] = {'present': path.is_file(), 'path': str(path),
                     'sha256': sha(path) if path.is_file() else None,
                     'bytes': path.stat().st_size if path.is_file() else None,
                     'provenance_verified': False,
                     'note': 'Development-environment bytes only; no upstream digest or immutable provenance verified.'}
    registry_lines = rapidocr_registry.splitlines()
    for name, entry in ocr.items():
        expected_hashes = set()
        urls = set()
        for i, line in enumerate(registry_lines):
            if line.strip().startswith('model_dir:') and line.strip().endswith('/' + name):
                urls.add(line.split('model_dir:', 1)[1].strip())
                if i + 1 < len(registry_lines) and registry_lines[i + 1].strip().startswith('SHA256:'):
                    expected_hashes.add(registry_lines[i + 1].split('SHA256:', 1)[1].strip())
        entry['registry_urls'] = sorted(urls)
        entry['registry_sha256'] = sorted(expected_hashes)
        entry['matches_release_registry'] = entry['present'] and entry['sha256'] in expected_hashes
        entry['note'] = 'Release-registry hash match is recorded separately from immutable provenance and licence review.'
    result = {'rapidocr_registry_sha256': hashlib.sha256(rapidocr_registry.encode()).hexdigest(), 'c8_inventory_sha256': sha(a.c8_inventory), 'wheel_metadata': wheels,
              'cpu_wheels': cpu_wheels, 'parser_hub_assets': assets, 'existing_ocr_files': ocr,
              'rapidocr_wheel_license_texts': rapidocr_licenses,
              'original_archive': {'path': '/tmp/docket-preview-c7-tested.tar.gz',
                                   'present': Path('/tmp/docket-preview-c7-tested.tar.gz').is_file()},
              'warning': 'Metadata and model cards are declarations. Cached bytes do not establish redistribution permission or inference success.'}
    a.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'c8_wheels': len(wheels), 'verified_cached_wheels': len(found),
                      'cpu_wheels': [(w['name'], w['version']) for w in cpu_wheels],
                      'missing_ocr': [n for n, s in ocr.items() if not s['present']]}))


if __name__ == '__main__':
    main()
