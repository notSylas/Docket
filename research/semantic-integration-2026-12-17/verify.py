"""Read-only checkpoint, default-flag, source and preservation verification; no inference."""
import os,json,hashlib
from pathlib import Path
os.environ['DOCKET_DATA_DIR']='/tmp/dk-semantic-verification'
R=Path(__file__).resolve().parent;repo=R.parents[1]
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
c=json.loads((R/'CHECKPOINT.json').read_text())
assert all(digest(repo/p)==h for p,h in c['source_sha256'].items()),'active implementation differs'
assert all(digest(R/p)==h for p,h in c['artifacts_sha256'].items()),'research artifact differs'
old=json.loads((R/'results/preserved-artifacts.json').read_text())
assert all(digest(repo/p)==h for p,h in old.items()),'historical artifact changed'
voice=json.loads((repo/'research/external-tech-eval/results/preservation-start.json').read_text())
assert all(digest(repo/p)==h for p,h in voice.items() if p.startswith('voice-rd/')),'voice work changed'
from docket.core.config import Settings
for flag in ['semantic_recovery_enabled','temporal_normalization_enabled','physical_units_enabled']:
    assert Settings.model_fields[flag].default is False
final=json.loads((R/'results/source-identity-matched-final.json').read_text())
assert all(digest(repo/p)==h for p,h in final.items()),'final daemon did not use this source'
used=len((R/'results/inference.jsonl').read_text().splitlines())
assert 45+used==c['inference']['total']<=80
print(f'Verified experimental checkpoint; defaults off; historical/voice artifacts intact; {45+used}/80 calls.')
