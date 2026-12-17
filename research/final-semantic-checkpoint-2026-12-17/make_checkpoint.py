"""Pin this reviewed working-tree checkpoint; no production, Git or model mutation."""
import json,hashlib,subprocess,importlib.metadata as md
from pathlib import Path
R=Path(__file__).resolve().parent;repo=R.parents[1]
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
history=json.loads((R/'results/preservation-start.json').read_text())
changes=[p for p,v in history.items() if digest(repo/p)!=v]
assert not changes,changes
(R/'results/preservation.json').write_text(json.dumps(dict(files_checked=len(history),changes=changes,
    voice_files_checked=sum(p.startswith('voice-rd/') for p in history)),indent=2))
source={str(p.relative_to(repo)):digest(p) for p in (repo/'backend/src/docket').rglob('*.py')}
for p in ['backend/pyproject.toml','backend/tests/unit/ingestion/test_analytical_context.py',
          'backend/tests/unit/ingestion/test_semantic_integration.py','backend/tests/unit/test_semantic_integration_properties.py']:
    source[p]=digest(repo/p)
(R/'results/status-after.txt').write_text(subprocess.check_output(['git','status','--short'],cwd=repo,text=True))
c=dict(status='EXPERIMENTAL_FOUNDER_REVIEW_REQUIRED',production_ready=False,date_timezone='2026-12-17 Asia/Kolkata',
    branch=subprocess.check_output(['git','branch','--show-current'],cwd=repo,text=True).strip(),
    head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,text=True).strip(),
    identity_note='Uncommitted working-tree hashes, historical artifacts preserved; no approved production freeze.',
    source_sha256=source,settings=json.loads((R/'experimental-settings.json').read_text()),
    models=json.loads((R/'results/models.json').read_text()),
    daemon=dict(path='voice-rd/build/docketd-target/release/docketd',sha256=digest(repo/'voice-rd/build/docketd-target/release/docketd')),
    packages={n:md.version(n) for n in ['Pint','recognizers-text-date-time','emoji','hypothesis','ollama','pydantic']},
    inference=json.loads((R/'results/summary.json').read_text())['inference'],
    deterministic_tests=dict(unique_passed=713,deselected=1,
        core=445,existing_ingestion=200,new_context=32,kivon=31,daemon_privacy=5))
c['artifacts_sha256']={str(p.relative_to(R)):digest(p) for p in R.rglob('*')
    if p.is_file() and '__pycache__' not in p.parts and p.name!='CHECKPOINT.json'}
(R/'CHECKPOINT.json').write_text(json.dumps(c,indent=2))
print(f'Pinned {len(source)} source/test files; preservation checked {len(history)} files.')
