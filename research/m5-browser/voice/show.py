import json, sys
ev=[json.loads(l) for l in open(sys.argv[1])]
t0=next(e['t_ms'] for e in ev if e['event']=='room_start')
for e in ev:
    d=e.get('data') or {}; t=round((e['t_ms']-t0)/1000,1); n=e['event']
    if n=='transcript': print(t,'HEARD',d['text'])
    elif n=='speak' and d.get('kind')!='progress': print(t,'  say',d['spoken'][:120])
    elif 'interrupt' in n: print(t,n,d)
    elif n=='result': print(t,'  SCREEN',d['answer'].replace(chr(10),' / ')[:120])
