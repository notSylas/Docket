#!/usr/bin/env python3
"""Reproduce C14 from the verified C9 binary/dependency payload without rebuilding backend."""
import argparse,gzip,hashlib,json,shutil,tarfile,tempfile
from pathlib import Path
HERE=Path(__file__).resolve().parent
INPUTS=('runtime.py','README.md','runtime.lock','build.lock','repack.py','notices.py')
BASE_SHA='1a28ac90d5c99b1022a3474a75de1469d9ba39d46b311afdc524472b01cc4c6b'
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def build(archive,out,notices,native_bin,native_provenance):
    assert sha(archive)==BASE_SHA,'C9 checksum mismatch'
    if out.exists() or out.with_suffix('.tar.gz').exists():raise ValueError('Refusing existing candidate')
    native=json.loads(native_provenance.read_text())
    native_lock=native_provenance.parent/'Cargo.lock'
    assert sha(native_lock)==native['cargo_lock_sha256']
    for name in ('docket-app','docketd'):assert sha(native_bin/name)==native['binary_sha256'][name]
    with tempfile.TemporaryDirectory(prefix='docket-c14-repack-') as tmp:
        with tarfile.open(archive) as t:t.extractall(tmp,filter='data')
        base=next(Path(tmp).iterdir()); m=json.loads((base/'manifest.json').read_text())
        assert m['source_revision']=='51e05c2ffb3feb20918d54b6e249cb2096219204'
        for name,h in m['files'].items():assert sha(base/name)==h,name
        shutil.copytree(base,out)
        (out/'manifest.json').unlink()
    original=dict(m)
    native=json.loads(native_provenance.read_text())
    assert native['source_revision']==m['source_revision']
    for name in ('docket-app','docketd'):
        assert sha(native_bin/name)==native['binary_sha256'][name]
        shutil.copy2(native_bin/name,out/'bin'/name)
    shutil.copytree(notices,out/'third-party')
    (out/'reproduction').mkdir()
    for name in INPUTS:shutil.copyfile(HERE/name,out/'reproduction'/name)
    shutil.copyfile(native_provenance,out/'reproduction/native-build.json')
    native_lock=native_provenance.parent/'Cargo.lock'
    assert sha(native_lock)==native['cargo_lock_sha256']
    shutil.copyfile(native_lock,out/'reproduction/Cargo.lock')
    shutil.copyfile(HERE/'runtime.py',out/'libexec/runtime.py')
    shutil.copyfile(HERE/'README.md',out/'README.md')
    (out/'preview').write_text('#!/bin/sh\nexec /usr/bin/python3 -I "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/libexec/runtime.py" "$@"\n')
    (out/'THIRD_PARTY.md').write_text('''# Third-party components\n\nNative/backend/wheel payloads retain their original licenses and embedded distribution metadata. Docket LICENSE is included. See resources/asset-manifest.json for exact model revisions, provenance, complete SHA-256 hashes and redistribution terms; model license texts are under resources/licenses. Wheel METADATA and *.dist-info/licenses contain per-distribution license notices. See third-party/python-dependencies.json and third-party/native-dependencies.json for versions, hashes, license metadata and copied native notices. install.lock records all exact runtime versions and wheel hashes. No new dependency, model or framework is introduced in C14.\n''')
    m.update(candidate='C14',native_build_provenance=native,native_payload_reused=False,base_archive_sha256=BASE_SHA,base_build_provenance={k:v for k,v in original.items() if k!='files'},packaging_tooling_sha256={n:sha(HERE/n) for n in INPUTS},repack_network_used=False)
    m['files']={str(p.relative_to(out)):sha(p) for p in sorted(out.rglob('*')) if p.is_file() and p!=out/'manifest.json'}
    (out/'manifest.json').write_text(json.dumps(m,indent=2,sort_keys=True)+'\n')
    epoch=m['source_date_epoch']; artifact=out.with_suffix('.tar.gz')
    with artifact.open('xb') as raw,gzip.GzipFile(fileobj=raw,mode='wb',filename='',mtime=epoch,compresslevel=1) as gz,tarfile.open(fileobj=gz,mode='w') as tar:
        for p in sorted(out.rglob('*')):
            info=tar.gettarinfo(str(p),arcname=out.name+'/'+str(p.relative_to(out)))
            info.uid=info.gid=0;info.uname=info.gname='';info.mtime=epoch;info.mode=0o755 if p.is_dir() or p.stat().st_mode&0o111 else 0o644
            if p.is_file():
                with p.open('rb') as f:tar.addfile(info,f)
            else:tar.addfile(info)
    artifact.with_suffix('.gz.sha256').write_text(sha(artifact)+'  '+artifact.name+'\n')
    print(json.dumps({'archive':str(artifact),'sha256':sha(artifact),'bytes':artifact.stat().st_size}))
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--base',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--notices',type=Path,required=True);p.add_argument('--native-bin',type=Path,required=True);p.add_argument('--native-provenance',type=Path,required=True);a=p.parse_args();build(a.base,a.output,a.notices,a.native_bin,a.native_provenance)
