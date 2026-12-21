from harness import *
b=boot(); svc=b['svc']
svc._ask_table=lambda *a,**k:(None,None)   # diagnostic only: remove the table path's refusal so the prose route runs
r=ask('a053',mode='real',allow=2)
print(json.dumps({k:r[k] for k in ('answer','abstained','route','citations','gates','seconds')},indent=1))
json.dump(r,open('/tmp/claude-1000/s/007712336179/scratchpad/wp11/stage_e.json','w'),indent=1,default=str)
