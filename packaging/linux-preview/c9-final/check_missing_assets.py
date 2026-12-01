import hashlib
import json
import os
from pathlib import Path
import subprocess

root=Path('/acceptance');env=root/'environment with spaces';data=root/'diagnostic-library'
data.mkdir();(data/'preserve.txt').write_text('C9 preservation sentinel\n')
results=[]
def snapshot():return {str(p.relative_to(data)):hashlib.sha256(p.read_bytes()).hexdigest() for p in data.rglob('*') if p.is_file()}
before=snapshot()
for copy in ['bad-heron','bad-tokenizer','bad-ocr']:
 p=subprocess.run([str(root/copy/'preview'),'cli','--env',str(env),'--data-dir',str(data),'--','ingest','--all'],capture_output=True,text=True,timeout=60)
 text=p.stdout+p.stderr
 assert p.returncode!=0 and 'no download attempted' in text.lower(),text
 assert snapshot()==before
 results.append({'case':copy,'exit_code':p.returncode,'diagnostic':text,'library_preserved':True})
ocr=env/'lib/python3.12/site-packages/rapidocr/models/PP-OCRv6_det_small.pth'
saved=ocr.with_suffix('.pth.saved')
os.replace(ocr,saved)
try:
 p=subprocess.run([str(root/'bundle/preview'),'cli','--env',str(env),'--data-dir',str(data),'--','ingest','--all'],capture_output=True,text=True,timeout=60)
 text=p.stdout+p.stderr
 assert p.returncode!=0 and 'Missing/corrupt offline OCR asset' in text and 'No download attempted' in text,text
 assert snapshot()==before
 results.append({'case':'installed OCR removed','exit_code':p.returncode,'diagnostic':text,'library_preserved':True})
finally:os.replace(saved,ocr)
(root/'missing-assets.json').write_text(json.dumps(results,indent=2)+'\n')
print(json.dumps(results,indent=2))
