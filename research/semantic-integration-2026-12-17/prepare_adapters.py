"""New small source-only adapter smoke library; no generation or model downloads."""
import os,json,tempfile,subprocess
from pathlib import Path
R=Path(__file__).resolve().parent;repo=R.parents[1]
work=Path(tempfile.mkdtemp(prefix='dk-sem-adapters-'));docs=work/'docs';docs.mkdir()
for name,text in {'Dates.csv':'Date,Amount (USD)\n2025-06-14,123.40\n','MassA.csv':'Month,Mass (kg)\nJune,1\n','MassB.csv':'Month,Mass (g)\nJune,500\n'}.items():(docs/name).write_text(text)
env={k:v for k,v in os.environ.items() if not k.startswith('DOCKET_')}
env.update(DOCKET_DATA_DIR=str(work/'library'),DOCKET_EMBED_TOKENIZER='heuristic',DOCKET_PARSE_WORKERS='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',OLLAMA_HOST='http://127.0.0.1:11434')
for args in [['sources','add',str(docs)],['ingest','--all']]:
 p=subprocess.run([str(repo/'backend/.venv/bin/docket'),*args],env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
 with open(R/'results/adapter-ingestion.log','a') as f:f.write(p.stdout)
 if p.returncode:raise RuntimeError(p.stdout)
(R/'results/adapter-work.json').write_text(json.dumps({'work':str(work)},indent=2));print(work)
