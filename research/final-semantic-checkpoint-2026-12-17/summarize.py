"""Deterministic assertions plus the explicitly recorded development-case review."""
import json,re,hashlib,statistics
from pathlib import Path
R=Path(__file__).resolve().parent;repo=R.parents[1]
def lines(p):return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
raw=lines(R/'results/daemon-raw.jsonl');rows={r['id']:r for r in raw}
expected={'lookup':'200.20','aggregate':'600.60','difference':'200.20','ratio':'30.07%',
          'followup':'500.5','actual-chain-sum':'500.5','actual-chain-compare':'100.1'}
for key,value in expected.items():
    response=rows[key]['response']
    assert not response['abstained'] and value in response['answer'] and response['citations'],key
for key in ['followup','actual-chain-sum']:
    answer=rows[key]['response']['answer']
    assert 'Combined result (sum): 500.5 ' in answer and '200.20' in answer and '300.30' in answer
for key in ['missing','actual-chain-wrong-year','actual-chain-incompatible','ambiguous-reference']:
    assert rows[key]['response']['abstained'] and not rows[key]['response']['citations'],key
complete=rows['completeness']['response']
assert not complete['abstained'] and '300.30' in complete['answer'] and '18 kwh' in complete['answer']
assert {c['source_display_name'] for c in complete['citations']}=={'Revenue-2025.csv','Energy-2025.csv'}
assert 'incompatible' in rows['unit']['response']['answer'] and 'not combined' in rows['unit']['response']['answer']
assert rows['actual-chain-sum']['request']['history'][0]['answer']==rows['lookup']['response']['answer']
ledger=lines(R/'results/inference.jsonl')
assert [r['number'] for r in ledger]==list(range(74,81))
assert sum(r['calls'] for r in raw)==len(ledger)==7
assert all(rows[k]['calls']==0 for k in ['followup','actual-chain-sum','actual-chain-compare','actual-chain-wrong-year','actual-chain-incompatible','ambiguous-reference'])
source=json.loads((R/'results/source-identity.json').read_text())
assert all(hashlib.sha256((repo/p).read_bytes()).hexdigest()==v for p,v in source.items())
matched=json.loads((repo/'research/external-tech-eval/results/live-cases.json').read_text())
assert all({k:v for k,v in r.items() if k!='id'}==rows[r['id']]['request'] for r in matched)
# Literal assertions are supplemented by human review of operations, row labels,
# units, completeness, citation versions and refusal reasons in all 13 records.
summary=dict(matched_answerable_correct=6,matched_answerable_total=6,controls_correct=2,controls_total=2,
    matched_requests_identical=True, additional_daemon_cases_correct=5, additional_daemon_cases_total=5,
    partial_answers_observed=0,wrong_numeric_answers_observed=0,
    inference=dict(prior=73,additional=len(ledger),total=73+len(ledger),remaining=7-len(ledger),retries=0),
    correct_matched_median_seconds=statistics.median(rows[c['id']]['seconds'] for c in matched if c['id'] not in ('missing','unit')),
    followup_seconds=rows['followup']['seconds'],actual_chain_seconds=rows['actual-chain-sum']['seconds'],
    qualification='Exposed development subset only; no independent accuracy or production-readiness claim.')
(R/'results/summary.json').write_text(json.dumps(summary,indent=2))
print(json.dumps(summary,indent=2))
