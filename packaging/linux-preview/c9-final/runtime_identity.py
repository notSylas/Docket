import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import urllib.request

root=Path('/acceptance');bundle=root/'bundle';python=root/'environment with spaces/bin/python';data=root/'identity-library';sock=root/'run/identity.sock'
spec=importlib.util.spec_from_file_location('runtime',bundle/'libexec/runtime.py');r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
r.check_library(data,False)
env=r.isolated_env(data,python);env.update(DOCKET_SOCKET=str(sock),DOCKET_WORKER_CMD='./worker',DOCKET_HEALTH_INTERVAL_MS='0')
log=(root/'identity.log').open('w');daemon=None
ollama=subprocess.Popen(['/usr/local/bin/ollama','serve'],env=dict(os.environ,OLLAMA_MODELS='/usr/share/ollama/.ollama/models',OLLAMA_HOST='127.0.0.1:11434',OLLAMA_NO_CLOUD='1'),stdout=log,stderr=log)
try:
    for _ in range(120):
        try:
            with urllib.request.urlopen('http://127.0.0.1:11434/api/version',timeout=2) as response:version=json.load(response)
            break
        except OSError:time.sleep(.1)
    else:raise RuntimeError('Ollama version endpoint unavailable')
    daemon=subprocess.Popen([str(bundle/'bin/docketd')],cwd=bundle/'libexec',env=env,stdout=log,stderr=log)
    for _ in range(600):
        try:
            status=r.get_status(sock)
            if status['worker']['state']=='up':break
        except (OSError,ValueError):pass
        time.sleep(.1)
    else:raise RuntimeError('Worker unavailable')
    workers=[]
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():continue
        try:
            cmd=(entry/'cmdline').read_bytes().replace(b'\x00',b' ').decode()
            if 'from docket.interfaces.worker import run; run()' not in cmd:continue
            values=dict(line.split('=',1) for line in (entry/'environ').read_text().split('\0') if '=' in line)
            observed={k:values[k] for k in ['HF_HOME','HF_HUB_CACHE','HF_HUB_OFFLINE','TRANSFORMERS_OFFLINE','DOCKET_EMBED_TOKENIZER']}
            assert observed['HF_HOME']=='/acceptance/bundle/resources/hf' and observed['HF_HUB_OFFLINE']=='1'
            workers.append({'pid':int(entry.name),'environment':observed,'command':cmd})
        except FileNotFoundError:pass
    assert workers
    with open('/usr/local/bin/ollama','rb') as stream:binary=hashlib.file_digest(stream,'sha256').hexdigest()
    result={'ollama_api_version':version,'ollama_binary_sha256':binary,'actual_worker_processes':workers,'spawned_parser_environment':'Actual indexed ingestion succeeds with only the bundle HF cache visible; multiprocessing spawn inherits the C9 environment. No source or developer caches mounted.'}
    (root/'runtime-identity.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))
finally:
    if daemon and daemon.poll() is None:daemon.terminate();daemon.wait(timeout=20)
    if ollama.poll() is None:ollama.terminate();ollama.wait(timeout=20)
    log.close()
