from harness import *
from oracles import *
import copy
OUT='/tmp/claude-1000/s/007712336179/scratchpad/wp11/stage_d.json'
res={}
def run(tag,qid,plan,question=None):
    r=ask(qid,mode="oracle",plan=plan,question=question)
    res[tag]=r
    ref=r.get('refusal') or {}
    print(f"{tag:34s}|{r.get('table_status')}|{ref.get('code')}|{(ref.get('message') or '')[:75]}|val={r.get('value')} {r.get('shown') or ''}|{(r.get('answer') or '')[:60]!r}|gen={[g[1] for g in r['gates']]}",flush=True)
# Part 1: mutations of the one oracle plan the validator accepts (a075: Q4 minus Q1 style difference over non-total wards)
base=ORACLE['a075']
def mut(f):
    p=copy.deepcopy(base); f(p); return p
run('a075/oracle','a075',base)
run('a075/wrong-measure-Q2','a075',mut(lambda p:p['parts'][0].update(column='Q2 (Apr-Jun)')))
run('a075/wrong-row-filter-Cardiology','a075',mut(lambda p:[pp.update(filters=[f("Ward","Cardiology")]) for pp in p['parts']]))
run('a075/no-filter-double-count-total','a075',mut(lambda p:[pp.update(filters=[]) for pp in p['parts']]))
run('a075/wrong-op-average','a075',mut(lambda p:[pp.update(operation='average') for pp in p['parts']]))
run('a075/wrong-combine-ratio','a075',mut(lambda p:p.update(combine='ratio')))
run('a075/unrelated-column-Staffed-beds','a075',mut(lambda p:p['parts'][0].update(column='Staffed beds')))
run('a075/wrong-table-sheet1','a075',mut(lambda p:[pp.update(table_index=1) for pp in p['parts']]))
run('a075/same-column-both-parts','a075',mut(lambda p:p['parts'][1].update(column=p['parts'][0]['column'])))
# Part 2: isolation probes - one blocker removed from the QUESTION text only (dev probe, not a product change)
run('a019/probe-question-names-2025-08','a019',ORACLE['a019'],"Which solar site had the highest capacity factor in 2025-08?")
run('a038/probe-question-names-months','a038',ORACLE['a038'],"What was Salt Pan's total energy generation over 2025-01 to 2025-12 in MWh?")
run('a049/probe-names-file','a049',ORACLE['a049'],"What was Meridian_Sales_2024.csv's Americas revenue in the first half of 2024 (Q1 plus Q2)?")
run('a058/probe-names-file','a058',ORACLE['a058'],"What was Meridian_Sales_2024.csv total revenue across all regions in 2024?")
json.dump(res,open(OUT,'w'),indent=1,default=str)
