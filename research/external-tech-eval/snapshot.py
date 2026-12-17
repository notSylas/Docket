import hashlib,json,subprocess
from pathlib import Path
r=Path(__file__).resolve().parents[2]; out=Path(__file__).resolve().parent/'results'
m=json.loads((r/'docs/research/upgrade/candidate-freeze-2026-12-17/manifest.json').read_text())
rows=[]
# Only inspect implementation/runtime paths; never open evaluator or answer artifacts.
for p,h in m['sha256'].items():
    if p.startswith(('backend/src/','app/','gateway/','kivon/')) and (r/p).is_file():
        now=hashlib.sha256((r/p).read_bytes()).hexdigest()
        rows.append(dict(path=p,freeze=h,current=now,matches=now==h))
(out/'freeze-comparison.json').write_text(json.dumps(rows,indent=2))
print(len(rows),'implementation/runtime hashes compared;',sum(not x['matches'] for x in rows),'changed')
paths=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','backend/src','backend/tests','app','voice-rd'],cwd=r,text=True).splitlines()
# voice-rd is preservation-only: hash bytes, never parse or execute its evaluation artifacts.
state={p:hashlib.sha256((r/p).read_bytes()).hexdigest() for p in paths if (r/p).is_file()}
(out/'preservation-start.json').write_text(json.dumps(state,indent=2))
