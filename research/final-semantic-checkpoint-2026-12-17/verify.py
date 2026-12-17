"""Read-only verification of checkpoint, active source and preserved work. No inference."""
import hashlib,json
from pathlib import Path
R=Path(__file__).resolve().parent;repo=R.parents[1]
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
c=json.loads((R/'CHECKPOINT.json').read_text())
assert all(digest(repo/p)==v for p,v in c['source_sha256'].items()),'active source/test identity changed'
assert all(digest(R/p)==v for p,v in c['artifacts_sha256'].items()),'checkpoint artifact changed'
preserved=json.loads((R/'results/preservation-start.json').read_text())
assert all(digest(repo/p)==v for p,v in preserved.items()),'historical work changed'
source=json.loads((R/'results/source-identity.json').read_text())
assert all(digest(repo/p)==v for p,v in source.items()),'daemon used different source'
assert digest(repo/c['daemon']['path'])==c['daemon']['sha256']
ledgers=[repo/'research/external-tech-eval/results/inference.jsonl',
         repo/'research/semantic-integration-2026-12-17/results/inference.jsonl',R/'results/inference.jsonl']
counts=[sum(bool(x.strip()) for x in p.read_text().splitlines()) for p in ledgers]
assert counts==[45,28,7] and sum(counts)==c['inference']['total']==80
from docket.core.config import Settings
for flag in ['semantic_recovery_enabled','temporal_normalization_enabled','physical_units_enabled',
             'table_period_binding','planner_typed_schema','table_combine']:
    assert Settings.model_fields[flag].default is False,flag
print(f'Verified final experimental checkpoint: {len(preserved)} historical/voice artifacts intact; 80/80 calls; defaults unchanged.')
