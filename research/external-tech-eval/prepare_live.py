import os,json,tempfile,subprocess,sys
from pathlib import Path
R=Path(__file__).resolve().parent; repo=R.parents[1]
work=Path(tempfile.mkdtemp(prefix='dk-external-',dir='/tmp'))
docs=work/'docs';docs.mkdir()
(docs/'Revenue-2025.csv').write_text('Month,Revenue (USD),Cost (USD)\nApril,100.10,40.10\nMay,200.20,60.20\nJune,300.30,90.30\n')
(docs/'Energy-2025.csv').write_text('Month,Energy (kWh)\nApril,12\nMay,15\nJune,18\n')
# Persist caller-visible recipes and bytes, generated here; no prior evaluator data.
(R/'results/live-work.json').write_text(json.dumps({'work':str(work),'docs':str(docs)},indent=2))
env={k:v for k,v in os.environ.items() if not k.startswith('DOCKET_')}
env.update(DOCKET_DATA_DIR=str(work/'library'),DOCKET_EMBED_TOKENIZER='heuristic',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',OLLAMA_HOST='http://127.0.0.1:11434',DOCKET_PARSE_WORKERS='1',DOCKET_NO_HISTORY='1')
cli=str(repo/'backend/.venv/bin/docket')
for cmd in ([cli,'sources','add',str(docs)],[cli,'ingest','--all']):
    p=subprocess.run(cmd,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    with open(R/'results/live-ingestion.log','a') as f:f.write(p.stdout)
    if p.returncode:raise SystemExit(p.returncode)
print(work)
