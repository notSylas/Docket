"""Run only in the disposable C9 /acceptance namespace, with real local Ollama."""
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import traceback
import urllib.request

ROOT=Path('/acceptance'); BUNDLE=ROOT/'bundle'; ENV=ROOT/'environment with spaces'; DATA=ROOT/'indexed-library-final'; SOCK=ROOT/'run/c9-ingestion.sock'
RESULT={'network':'OS unshare-net namespace; checkout and host home/caches absent','real_models':{},'checks':[]}

def request(method,path,payload=None,timeout=5):
    conn=http.client.HTTPConnection('localhost',timeout=timeout)
    conn.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);conn.sock.settimeout(timeout);conn.sock.connect(str(SOCK))
    conn.request(method,path,body=json.dumps(payload) if payload is not None else None,headers={'Content-Type':'application/json'})
    response=conn.getresponse();body=response.read();status=response.status;conn.close()
    assert status<400,(status,body.decode())
    return body


def wait_ollama():
    for _ in range(240):
        try:
            with urllib.request.urlopen('http://127.0.0.1:11434/api/tags',timeout=2) as r:
                tags=json.load(r)
            names={x['name'] for x in tags['models']}
            assert {'qwen3:8b','qwen3-embedding:0.6b'}<=names
            return {m['name']:m['digest'] for m in tags['models'] if m['name'] in ('qwen3:8b','qwen3-embedding:0.6b')}
        except OSError:time.sleep(.25)
    raise RuntimeError('Local isolated Ollama did not start')


def main():
    assert not Path('/home/pc').exists() and not Path('/opt').exists()
    spec=importlib.util.spec_from_file_location('runtime',BUNDLE/'libexec/runtime.py');runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
    m=runtime.manifest();state=runtime.verify_environment(ENV/'bin/python',m)
    assert state['origin'].startswith(str(ENV))
    runtime.check_library(DATA,False)
    runtime.private_dir(ROOT/'ingestion-logs')
    env=runtime.isolated_env(DATA,ENV/'bin/python')
    env.update(OLLAMA_HOST='http://127.0.0.1:11434',DOCKET_GEN_MODEL='qwen3:8b',DOCKET_ANSWER_THINK='false',DOCKET_NUM_PREDICT='256',DOCKET_NUM_CTX='4096',DOCKET_SOCKET=str(SOCK),DOCKET_WORKER_CMD='./worker',DOCKET_HEALTH_INTERVAL_MS='0')
    assert env['HF_HOME']=='/acceptance/bundle/resources/hf' and env['HF_HUB_OFFLINE']=='1'
    RESULT['parser_environment']={k:env[k] for k in ['HF_HOME','HF_HUB_CACHE','HF_HUB_OFFLINE','DOCKET_EMBED_TOKENIZER','DOCKET_FORMULA_TRANSCRIPTION_ENABLED']}
    ollama_env=dict(os.environ,OLLAMA_HOST='127.0.0.1:11434',OLLAMA_MODELS='/usr/share/ollama/.ollama/models',OLLAMA_NO_CLOUD='1',OLLAMA_KEEP_ALIVE='10m',OLLAMA_MAX_LOADED_MODELS='2')
    ollama_log=(ROOT/'ingestion-logs/ollama.log').open('w')
    ollama=subprocess.Popen(['/usr/local/bin/ollama','serve'],env=ollama_env,stdout=ollama_log,stderr=ollama_log)
    daemon=None;daemon_log=None
    def start():
        nonlocal daemon,daemon_log
        daemon_log=(ROOT/'ingestion-logs/daemon.log').open('a')
        daemon=subprocess.Popen([str(BUNDLE/'bin/docketd')],cwd=BUNDLE/'libexec',env=env,stdout=daemon_log,stderr=daemon_log)
        for _ in range(480):
            assert daemon.poll() is None, 'Daemon exited'
            try:
                status=json.loads(request('GET','/v1/status'))
                if status.get('worker',{}).get('state')=='up':return status
            except (OSError,AssertionError):pass
            time.sleep(.25)
        raise RuntimeError('Real packaged worker did not become ready')
    def stop():
        nonlocal daemon
        if daemon:
            daemon.terminate();daemon.wait(timeout=20);daemon_log.close();daemon=None
    def cli(*args):
        cmd=[str(BUNDLE/'preview'),'cli','--env',str(ENV),'--data-dir',str(DATA),'--log-dir',str(ROOT/'ingestion-logs'),'--',*args]
        result=subprocess.run(cmd,env=env,capture_output=True,text=True,timeout=900)
        with (ROOT/'ingestion-logs/cli.log').open('a') as log:log.write('$ '+repr(cmd)+'\n'+result.stdout+result.stderr+'\n')
        assert result.returncode==0,(args,result.stdout,result.stderr)
        return result.stdout
    def inspect(tag):
        path=ROOT/(tag+'.json')
        result=subprocess.run([str(ENV/'bin/python'),'-I',str(ROOT/'c9-tools/verify_index.py'),str(DATA),str(ROOT/'fixtures'),str(path)],env=env,capture_output=True,text=True,timeout=60)
        assert result.returncode==0,result.stdout+result.stderr
        return json.loads(path.read_text())
    try:
        RESULT['real_models']={'version':subprocess.check_output(['/usr/local/bin/ollama','--version'],text=True).strip(),'digests':wait_ollama(),'models_external_to_bundle':True}
        start();RESULT['checks'].append('Actual packaged daemon and worker ready before ingestion')
        source=cli('sources','add',str(ROOT/'fixtures'),'--name','C9 synthetic corpus').strip().splitlines()[-1]
        RESULT['source_id']=source
        cli('ingest','--all')
        before=inspect('index-before-restart');RESULT['index']=before
        RESULT['checks'].append('Seven real files ingested with original hashes and matching SQLite/FTS/LanceDB identities')
        stop();start()
        after=inspect('index-after-restart')
        assert before==after
        RESULT['checks'].append('Logical index, versions, original bytes and vector hashes unchanged after daemon/worker restart')
        cli('ingest','--all')
        repeated=inspect('index-after-repeat')
        assert before==repeated
        RESULT['checks'].append('Repeated ingestion keeps identical versions/chunks/vectors without duplicates')
        # Real generation through actual task API; no fake inference service.
        created=json.loads(request('POST','/v1/tasks',{'kind':'ask','question':'What is the total amount due on Scanned Invoice 4471? Give the amount and currency.','scope':{'source_id':source},'stream':False,'deadline_ms':300000}))
        task=created['task_id'];sse=request('GET',f'/v1/tasks/{task}/events',timeout=330).decode()
        (ROOT/'real-ask-events.sse').write_text(sse)
        events=[json.loads(l[6:]) for l in sse.splitlines() if l.startswith('data: ')]
        RESULT['ask_events']=events
        results=[e.get('result',e) for e in events if e.get('type')=='result']
        assert results,events
        answer=results[-1]
        RESULT['real_ask']=answer
        assert not answer.get('abstained') and ('9,250' in answer.get('answer','') or '9250' in answer.get('answer','')) and 'USD' in answer.get('answer','')
        assert answer.get('citations'),answer
        for citation in answer['citations']:
            evidence=json.loads(request('POST','/v1/evidence/get',{'task_id':task,'chunk_id':citation['chunk_id']}))
            assert evidence['outcome']=='ok',evidence
            RESULT.setdefault('authorized_evidence',[]).append(evidence)
        RESULT['checks'].append('Actual Qwen generation answered invoice total with task-authorized citations/passages')
        RESULT['status']='passed'
    finally:
        stop()
        if ollama.poll() is None:ollama.terminate();ollama.wait(timeout=30)
        ollama_log.close()


if __name__=='__main__':
    try:main()
    except Exception as e:
        RESULT.update(status='failed',error=str(e),traceback=traceback.format_exc());traceback.print_exc()
    (ROOT/'ingestion-acceptance.json').write_text(json.dumps(RESULT,indent=2)+'\n')
    print(json.dumps(RESULT,indent=2),flush=True)
    raise SystemExit(0 if RESULT.get('status')=='passed' else 1)
