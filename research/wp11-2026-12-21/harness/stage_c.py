from harness import *
out={}
for qid in "a049 a058 a073 a075 a078 a097 a059 a038 a018 a053".split():
    r=ask(qid, mode="real", allow=1)
    out[qid]=r
    print(qid,'|',r.get('table_status'),'|',(r.get('refusal') or {}).get('code'),'|',(r.get('refusal') or {}).get('message','')[:70] if r.get('refusal') else '','|ans:',(r.get('answer') or '')[:80].replace('\n',' '),'| raw:',(r.get('raw_plan') or '')[:400],'| gates',r['gates'],r.get('error') or '',r['seconds'], flush=True)
    json.dump(out, open('stage_c.json','w'), indent=1, default=str)
