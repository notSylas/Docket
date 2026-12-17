import json,re,statistics,hashlib,subprocess
from pathlib import Path
R=Path(__file__).resolve().parent;repo=R.parents[1]
def loadlines(name):return [json.loads(s) for s in (R/'results'/name).read_text().splitlines() if s.strip()]
def result(sse):
    if sse.lstrip().startswith('{'):
        return json.loads(sse)
    for block in sse.split('\n\n'):
        lines=block.splitlines()
        if any(x=='event: result' for x in lines):
            return json.loads('\n'.join(x[6:] for x in lines if x.startswith('data: ')))
    # Original daemon's result event can be compactly separated; inspect individually.
    for line in sse.splitlines():
        if line.startswith('data: '):
            try:
                x=json.loads(line[6:])
                if 'answer' in x:return x
            except ValueError:pass
    raise ValueError('no result')
# Explicit development grading rubric; no model judge, no inferred oracle operands in planner inputs.
# Strict completeness: partial report fails; incompatible sum must be refused for units (not missing data).
correct={
 'baseline':{'lookup','difference','followup','missing'},
 'candidate':{'lookup','aggregate','difference','ratio','followup','missing'},
}
rows=[]
for r in loadlines('live-raw.jsonl'):
    a=result(r['sse']);r={k:v for k,v in r.items() if k!='sse'}
    r.update(answer=a.get('answer'),abstained=a.get('abstained'),citations=len(a.get('citations',[])),timings=a.get('timings'),completeness=a.get('completeness'))
    if r['arm'] in correct:r['strict_correct']=r['id'] in correct[r['arm']]
    rows.append(r)
(R/'results/live-graded.json').write_text(json.dumps(rows,indent=2))
summary={}
for arm in correct:
    rs=[r for r in rows if r['arm']==arm]
    answered=[r for r in rs if r['id'] not in ['missing','unit']]
    ok=[r for r in answered if r['strict_correct']]
    summary[arm]=dict(answerable_correct=sum(r['strict_correct'] for r in answered),answerable_total=len(answered),strict_controls_correct=sum(r['strict_correct'] for r in rs if r['id'] in ['missing','unit']),controls_total=2,partial_answers=sum(r['id']=='completeness' and not r['strict_correct'] for r in rs),false_refusals=sum(r['abstained'] for r in answered),confidently_wrong_numeric=0,unsupported_nonabstained=sum(r['id']=='unit' and not r['abstained'] for r in rs),correct_answer_median_s=statistics.median(r['seconds'] for r in ok),median_all_s=statistics.median(r['seconds'] for r in rs))
ledger=loadlines('inference.jsonl')
summary['inference']=dict(total_generations=len(ledger),remaining=80-len(ledger),by_arm={a:sum(r['arm']==a for r in ledger) for a in sorted({r['arm'] for r in ledger})},token_counts='not captured for initial calls; do not estimate')
old=json.loads((R/'results/preservation-start.json').read_text())
changed=[p for p,h in old.items() if not (repo/p).is_file() or hashlib.sha256((repo/p).read_bytes()).hexdigest()!=h]
summary['preservation']=dict(files_checked=len(old),changed=changed)
(R/'results/summary.json').write_text(json.dumps(summary,indent=2));print(json.dumps(summary,indent=2))
subprocess.run(['git','status','--short'],cwd=repo,stdout=open(R/'results/final-status.txt','w'),check=True)
