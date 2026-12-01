"""Validate materialized resources against retained inventories; write provenance."""
import argparse
import hashlib
import json
from pathlib import Path


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--resources', type=Path, required=True)
    p.add_argument('--c8-inventory', type=Path, required=True)
    p.add_argument('--claude-hub', type=Path, required=True)
    a=p.parse_args()
    repos={
      'docling-project/docling-layout-heron':('8f39ad3c0b4c58e9c2d2c84a38465abf757272d8','main','Apache-2.0'),
      'docling-project/docling-models':('fc0f2d45e2218ea24bce5045f58a389aed16dc23','v2.3.0','CDLA-Permissive-2.0'),
      'Qwen/Qwen3-Embedding-0.6B':('97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3','main','Apache-2.0')}
    old=json.loads(a.c8_inventory.read_text())
    files={}
    for repo,(revision,ref,license) in repos.items():
        folder='models--'+repo.replace('/','--')
        root=a.resources/'hf/hub'/folder
        assert (root/'refs'/ref).read_text().strip()==revision
        for path in root.rglob('*'):
            if not path.is_file():continue
            assert not path.is_symlink()
            relative=path.relative_to(root)
            h=sha(path)
            assert h==sha(a.claude_hub/folder/relative)
            expected=old['existing_external_cache'].get(folder,{}).get('files',{}).get(str(relative))
            if expected:assert h==expected['sha256'] and path.stat().st_size==expected['bytes']
            member=relative.relative_to('snapshots/'+revision) if str(relative).startswith('snapshots/') else None
            files[str(path.relative_to(a.resources))]={'sha256':h,'bytes':path.stat().st_size,'repo':repo,'revision':revision,'license':license,'source':f'https://huggingface.co/{repo}/resolve/{revision}/{member}' if member else f'Pinned local ref {ref} = {revision}'}
    ocr_hashes={'PP-OCRv6_det_small.pth':'fbdc74c97ea7b770ab22cbdc1bba01a52bdf1975efcf3442057356d622b05d54',
      'PP-OCRv6_rec_small.pth':'0107b2ad694ccc9b1db7cf9ed3ffbc93d1795d9e08d9cf823127243a87bce516',
      'ch_ppocr_mobile_v2.0_cls_mobile.pth':'bfe13860824b3365c0c7f7ccfcddc8ff11645c60051739ff18bc9913f60c98e1',
      'ppocrv6_dict.txt':'b5f2bfe2bdd9448429e3e82b51c789775d9b42f2403d082b00662eb77e401c5d'}
    for name,expected in ocr_hashes.items():
        path=a.resources/'ocr'/name
        assert not path.is_symlink() and sha(path)==expected
        files['ocr/'+name]={'sha256':expected,'bytes':path.stat().st_size,'repo':'RapidAI/RapidOCR','release':'v3.10.0','license':'Apache-2.0','license_evidence':'licenses/modelscope-release-readme.txt','identity_evidence':'RapidOCR 3.10.0 wheel default_models.yaml registry; dictionary pinned from Claude-tested local bytes','note':'Release tag plus immutable SHA-256; no upstream dictionary digest published in registry.'}
    for path in (a.resources/'licenses').iterdir():
        if path.is_file():files[str(path.relative_to(a.resources))]={'sha256':sha(path),'bytes':path.stat().st_size,'role':'redistribution licence/provenance evidence'}
    assert (a.resources/'licenses/Apache-2.0.txt').is_file()
    assert (a.resources/'licenses/CDLA-Permissive-2.0.txt').is_file()
    out={'format':1,'repos':{k:{'revision':v[0],'cache_ref':v[1],'license':v[2]} for k,v in repos.items()},'ocr_release':'RapidOCR v3.10.0','redistribution':'Apache-2.0 permits redistribution subject to attribution/licence/NOTICE retention; CDLA-Permissive-2.0 requires accompanying agreement. Original model cards and release licensing evidence retained. No formula model or embedding weights included.','files':files}
    (a.resources/'asset-manifest.json').write_text(json.dumps(out,indent=2,sort_keys=True)+'\n')
    print(len(files),'resource files verified; no external symlinks; revisions pinned')


if __name__=='__main__':main()
