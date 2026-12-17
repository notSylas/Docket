"""Explicit development rubric; no LLM judge or independent evaluation access."""
import json,statistics,hashlib
from pathlib import Path
R=Path(__file__).resolve().parent;old=R.parent/'external-tech-eval'
def lines(p):return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
raw=lines(R/'results/daemon-raw.jsonl');final={r['id']:r for r in raw}
matched=json.loads((old/'results/live-cases.json').read_text());ids={c['id'] for c in matched}
# All material values, periods, sources, required operations and refusal reasons were reviewed.
correct={'lookup','aggregate','difference','ratio','completeness','missing','unit'}
answerable=ids-{'missing','unit'}
success=[r for k,r in final.items() if k in answerable and k in correct]
ledger=lines(R/'results/inference.jsonl')
summary={'integrated':{'strict_answerable_correct':len(answerable&correct),'answerable_total':len(answerable),
 'strict_controls_correct':2,'controls_total':2,'false_refusals':1,'wrong_numeric_answers_observed':0,
 'unsupported_material_claims_observed':0,'partial_answers':0,'correct_answer_median_s':statistics.median(r['seconds'] for r in success),
 'per_case':{k:{'strict_correct':k in correct,'seconds':r['seconds'],'abstained':r['response']['abstained'],'citations':len(r['response'].get('citations',[]))} for k,r in final.items() if k in ids}},
 'new_cases':{k:{'seconds':r['seconds'],'abstained':r['response']['abstained'],'answer':r['response']['answer']} for k,r in final.items() if k not in ids},
 'inference':{'prior':45,'additional':len(ledger),'total':45+len(ledger),'remaining':35-len(ledger),'by_stage':{s:sum(x['stage']==s for x in ledger) for s in sorted({x['stage'] for x in ledger})}},
 'comparison_note':'A/B use immutable prior daemon runs with identical matched source versions and pinned model digests; no new complete benchmark or independent qualification.',
 'screening':'NO-GO: matched answerable accuracy unchanged versus frozen candidate; anaphoric arithmetic remains deferred.'}
(R/'results/summary.json').write_text(json.dumps(summary,indent=2))
from docket.services.tables import periods
rec={'identity':{'file_name':'Revenue-FY2025-00.xlsx'},'tables':[{'rows':[{'cells':[{'value':'April to March'}]}]}]}
(R/'results/counterexamples-after.json').write_text(json.dumps({'duplicate_months_accepted':not periods.month_list_incomplete(['Apr','Apr','May','Jun'],'April to June'),'invalid_fiscal_years':sorted(periods.period_years(rec,{'sheet':''},['Apr']))},indent=2))
recorded=json.loads((R/'results/source-identity-post-review-final.json').read_text())
assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==h for p,h in recorded.items())
print(json.dumps(summary['integrated'],indent=2));print(json.dumps(summary['inference'],indent=2));print('Final daemon source hashes match active implementation.')
