from ctx import *
setup(); ctx, svc, scope = build(); eng, allowed, recs, byname = tables_engine(ctx)
def rows(name,i=0):
    t=recs[byname[name]]['tables'][i]; return [[c['value'] for c in r['cells']] for r in t['rows']]
print('SAKURA', rows('Sakura_Institute_Project_Mirai_Budget.pdf'))
print('LARKSPUR', rows('Larkspur_Summit_Budget_Memo.docx'))
b=recs[byname['Larkspur_Summit_Budget_Memo.docx']]['blocks']; print('blocks keys', list(b[0].keys()) if b else None)
def texts(name):
    return [ (x.get('text') or x.get('value') or '') for x in recs[byname[name]]['blocks']]
import re
for name,pat in (('Larkspur_Summit_Budget_Memo.docx','increase|venue'),('Altamira_Services_Agreement.docx','days'),('Brightwave_Services_Agreement.docx','days'),('Sakura_Institute_Project_Mirai_Budget.pdf','illion|JPY|yen|¥')):
    hits=[t for t in texts(name) if re.search(pat,t,re.I)]
    print(name,len(hits)); [print('   ',h[:260].replace('\n',' / ')) for h in hits[:4]]
