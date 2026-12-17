"""Freeze experimental metadata only; never changes flags, repository or model state."""
import json,hashlib,subprocess,importlib.metadata as md
from pathlib import Path
R=Path(__file__).resolve().parent;repo=R.parents[1]
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
source={str(p.relative_to(repo)):digest(p) for p in (repo/'backend/src/docket').rglob('*.py')}
source['backend/pyproject.toml']=digest(repo/'backend/pyproject.toml')
for p in [repo/'backend/tests/unit/test_semantic_integration_properties.py',repo/'backend/tests/unit/ingestion/test_semantic_integration.py']:source[str(p.relative_to(repo))]=digest(p)
settings=json.loads((repo/'docs/research/upgrade/candidate-freeze-2026-12-17/candidate-settings.json').read_text())
settings.update(semantic_recovery_enabled=True,temporal_normalization_enabled=True,physical_units_enabled=True)
(R/'experimental-settings.json').write_text(json.dumps(settings,indent=2))
summary=json.loads((R/'results/summary.json').read_text())
files={str(p.relative_to(R)):digest(p) for p in R.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.name!='CHECKPOINT.json'}
checkpoint={'status':'EXPERIMENTAL_NO_GO_INDEPENDENT_SCREENING','production_ready':False,'date_timezone':'2026-12-17 Asia/Kolkata',
 'branch':subprocess.check_output(['git','branch','--show-current'],cwd=repo,text=True).strip(),
 'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,text=True).strip(),
 'identity_note':'HEAD plus these working-tree hashes; no commit created.',
 'source_sha256':source,'settings':settings,'models':json.loads((R/'results/models.json').read_text()),
 'daemon':{'path':'voice-rd/build/docketd-target/release/docketd','sha256':digest(repo/'voice-rd/build/docketd-target/release/docketd')},
 'packages':{n:md.version(n) for n in ['Pint','recognizers-text-date-time','emoji','hypothesis','ollama','pydantic']},
 'environment':'Existing isolated research/external-tech-eval/.venv with backend dependencies inherited read-only; see audited requirements.lock there.',
 'inference':summary['inference'],'artifacts_sha256':files}
(R/'CHECKPOINT.json').write_text(json.dumps(checkpoint,indent=2));print('Experimental checkpoint written.')
