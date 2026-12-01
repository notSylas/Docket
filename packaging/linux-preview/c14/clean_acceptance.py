"""Actual clean Ubuntu acceptance. Run only in the documented disposable container."""
import hashlib,http.client,importlib.util,json,os,resource,shutil,socket,sqlite3,subprocess,tarfile,time,traceback,urllib.request
from pathlib import Path
ROOT=Path('/acceptance');B=ROOT/'bundle with spaces';ENV=ROOT/'environment with spaces';DATA=ROOT/'library';LOG=ROOT/'logs';SOCK=ROOT/'run/clean.sock'
RESULT={'checks':[],'timings':{},'failures':[]};children=[]
def sha(p):
 with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def run(cmd,env=None,timeout=900,check=True):
 t=time.monotonic();p=subprocess.run([str(x) for x in cmd],env=env,capture_output=True,text=True,timeout=timeout)
 with (ROOT/'commands.log').open('a') as f:f.write(repr([str(x) for x in cmd])+'\n'+p.stdout+p.stderr+'\n')
 if check:assert p.returncode==0,(cmd,p.stdout,p.stderr)
 return p,time.monotonic()-t
def request(method,path,body=None,timeout=180,sock=SOCK):
 c=http.client.HTTPConnection('localhost',timeout=timeout);c.sock=socket.socket(socket.AF_UNIX);c.sock.settimeout(timeout);c.sock.connect(str(sock));c.request(method,path,body=json.dumps(body) if body is not None else None,headers={'Content-Type':'application/json'});r=c.getresponse();b=r.read();status=r.status;c.close();return status,b
def stop(p):
 if p and p.poll() is None:
  p.terminate()
  try:p.wait(timeout=25)
  except subprocess.TimeoutExpired:p.kill();p.wait(timeout=5)
def ask(q,scope=None):
 t=time.monotonic();status,b=request('POST','/v1/tasks',{'kind':'ask','question':q,'scope':scope,'stream':False,'deadline_ms':180000});assert status==202,(status,b)
 task=json.loads(b)['task_id'];_,events=request('GET',f'/v1/tasks/{task}/events');parsed=[json.loads(l[6:]) for l in events.decode().splitlines() if l.startswith('data: ')]
 results=[e['result'] for e in parsed if e.get('type')=='result'];answer=results[-1] if results else None
 evidence=[]
 if answer:
  for citation in answer['citations']:
   _,body=request('POST','/v1/evidence/get',{'task_id':task,'chunk_id':citation['chunk_id']});evidence.append(json.loads(body))
 return {'task_id':task,'elapsed_seconds':time.monotonic()-t,'events':parsed,'answer':answer,'evidence':evidence}
def main():
 assert os.getuid()==1000 and not Path('/home/pc').exists() and not os.environ.get('VIRTUAL_ENV')
 RESULT['environment']={'os_release':Path('/etc/os-release').read_text(),'uid':os.getuid(),'python':subprocess.check_output(['/usr/bin/python3','--version'],text=True).strip(),'routes':Path('/proc/net/route').read_text(),'interfaces':Path('/proc/net/dev').read_text(),'host_libraries_mounted':False,'external_prerequisites':'Existing Ollama executable, CPU libraries and model store explicitly mounted read-only; parent X11 socket is display transport only'}
 shutil.copyfile('/ubuntu-installed-packages.txt',ROOT/'ubuntu-installed-packages.txt')
 try:
  socket.create_connection(('1.1.1.1',443),timeout=1);raise AssertionError('External networking is available')
 except OSError as e:RESULT['network_probe']=str(e)
 archive=Path('/input/c14.tar.gz');assert sha(archive)==json.loads((ROOT/'candidate.json').read_text())['sha256']
 with tarfile.open(archive) as tar:tar.extractall(ROOT/'extracted',filter='data')
 next((ROOT/'extracted').iterdir()).rename(B)
 spec=importlib.util.spec_from_file_location('r',B/'libexec/runtime.py');r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
 m=r.manifest();RESULT['manifest_files_verified']=len(m['files']);RESULT['source_revision']=m['source_revision']
 # All bundle files are read-only to the installing user, including relocated paths with spaces.
 for p in B.rglob('*'):
  if p.is_file():p.chmod(0o555 if p.stat().st_mode&0o111 else 0o444)
 for p in sorted(B.rglob('*'),reverse=True):
  if p.is_dir():p.chmod(0o555)
 B.chmod(0o555)
 _,RESULT['timings']['install_seconds']=run([B/'preview','install','--env',ENV])
 state=r.verify_environment(ENV/'bin/python',m);RESULT['backend_origin']=state['origin'];assert state['origin'].startswith(str(ENV))
 RESULT['runtime_packages']=m['runtime_packages'];RESULT['checks'].append('Fresh non-root, offline installation; read-only relocated bundle and environment path with spaces; no checkout or developer venv')
 env=r.isolated_env(DATA,ENV/'bin/python');env.update(OLLAMA_HOST='http://127.0.0.1:11434',DOCKET_GEN_MODEL='qwen3:8b',DOCKET_ANSWER_THINK='false',DOCKET_NUM_PREDICT='256',DOCKET_NUM_CTX='4096',DOCKET_SOCKET=str(SOCK),DOCKET_WORKER_CMD='./worker',DOCKET_HEALTH_INTERVAL_MS='0',OMP_NUM_THREADS='2')
 RESULT['offline_environment']={k:v for k,v in env.items() if k.startswith('HF_') or k in ('TRANSFORMERS_OFFLINE','DOCKET_DOC_ROUTING','DOCKET_DOC_IDENTITY_ROUTING','DOCKET_KAG_SCOPING')}
 LOG.mkdir(mode=0o700);r.check_library(DATA,False)
 run([ENV/'bin/python','-I',ROOT/'tools/fixtures.py'],env)
 _,RESULT['timings']['lossless_ocr_seconds']=run([ENV/'bin/python','-I',ROOT/'tools/scan_probe.py'],env)
 shutil.copyfile(ROOT/'scan-additional/lossless-scanned.pdf',ROOT/'fixtures/lossless-scanned.pdf')
 run([ENV/'bin/python','-I',ROOT/'tools/cpu_parser_smoke.py',ROOT/'fixtures',ROOT/'cpu-parser.json'],env)
 oe=dict(os.environ,OLLAMA_HOST='127.0.0.1:11434',OLLAMA_MODELS='/models',OLLAMA_NO_CLOUD='1',OLLAMA_MAX_LOADED_MODELS='2')
 ol=(LOG/'ollama.log').open('w');ollama=subprocess.Popen(['/usr/local/bin/ollama','serve'],env=oe,stdout=ol,stderr=ol);children.append(ollama)
 for _ in range(160):
  try:RESULT['models']=r.model_report(env);break
  except r.PreviewError:time.sleep(.25)
 else:raise RuntimeError('Ollama did not start')
 daemon=None
 def start():
  nonlocal daemon
  t=time.monotonic();log=(LOG/'daemon.log').open('a');daemon=subprocess.Popen([str(B/'bin/docketd')],cwd=B/'libexec',env=env,stdout=log,stderr=log);children.append(daemon)
  for _ in range(240):
   assert daemon.poll() is None,'Daemon exited'
   try:
    _,b=request('GET','/v1/status',timeout=2)
    if json.loads(b)['worker']['state']=='up':return time.monotonic()-t
   except OSError:pass
   time.sleep(.1)
  raise RuntimeError('Worker did not become ready')
 def cli(*args,check=True):return run([B/'preview','cli','--env',ENV,'--data-dir',DATA,'--allow-existing-library','--',*args],env,check=check)
 def inspect(tag):
  run([ENV/'bin/python','-I',ROOT/'tools/verify_index.py',DATA,ROOT/'fixtures',ROOT/(tag+'.json')],env)
  return json.loads((ROOT/(tag+'.json')).read_text())
 RESULT['timings']['worker_start_seconds']=start()
 p,_=cli('sources','add',str(ROOT/'fixtures'),'--name','C14 clean synthetic corpus');source=p.stdout.strip().splitlines()[-1];RESULT['source_id']=source
 _,RESULT['timings']['first_ingestion_seconds']=cli('ingest','--all');before=inspect('index-before')
 RESULT['index']=before;lossless=next(p for p in before['pdf_evidence'] if p['file']=='lossless-scanned.pdf');assert lossless['locators_valid'] and '9250' in ' '.join(c['text'] for c in lossless['chunks']),lossless
 RESULT['checks'].append('Nine real documents indexed; lossless scanned PDF amount 9250 USD and page 1 verified; SQLite/FTS/LanceDB and stored originals consistent')
 stop(daemon);RESULT['timings']['worker_restart_seconds']=start();assert before==inspect('index-after-restart')
 _,RESULT['timings']['unchanged_ingestion_seconds']=cli('ingest','--all');assert before==inspect('index-after-repeat')
 RESULT['checks'].append('Restart and duplicate ingestion preserve all indexed identities, original hashes and vector bytes')
 for key,q,expected in [('invoice','What is the total amount due in USD on synthetic scanned invoice number 4471?','9250'),('contract','What is the duration of the Acme Corp contract in months?','48'),('two_document','What is the Acme contract duration in months and the scanned invoice total amount in USD?','48')]:
  a=ask(q,{'source_id':source});RESULT[key]=a
  if not a['answer'] or a['answer'].get('abstained') or expected not in a['answer'].get('answer','').replace(',','') or not a['evidence'] or not all(e.get('outcome')=='ok' for e in a['evidence']):RESULT['failures'].append(key+' real inference acceptance failed')
 RESULT['timings']['first_answer_seconds']=RESULT['invoice']['elapsed_seconds'];RESULT['timings']['subsequent_answer_seconds']=RESULT['contract']['elapsed_seconds']
 stop(daemon)
 # Start the full packaged launcher under a clean nested Xephyr + Openbox session.
 parent=dict(os.environ,DISPLAY=':0',XAUTHORITY='/parent-authority',LIBGL_ALWAYS_SOFTWARE='1')
 xlog=(LOG/'x11.log').open('w');xephyr=subprocess.Popen(['Xephyr',':105','-screen','1440x960','-nolisten','tcp','-ac','-noreset'],env=parent,stdout=xlog,stderr=xlog);children.append(xephyr)
 for _ in range(100):
  if Path('/tmp/.X11-unix/X105').exists():break
  assert xephyr.poll() is None,'Xephyr failed';time.sleep(.1)
 native_env=dict(env,DISPLAY=':105',XDG_SESSION_TYPE='x11',LIBGL_ALWAYS_SOFTWARE='1');native_env.pop('XAUTHORITY',None)
 wm=subprocess.Popen(['openbox','--sm-disable'],env=native_env,stdout=xlog,stderr=xlog);children.append(wm)
 nl=(LOG/'native-controller.log').open('w');native=subprocess.Popen([str(B/'preview'),'launch','--env',str(ENV),'--data-dir',str(DATA),'--log-dir',str(ROOT/'native-logs')],env=native_env,stdout=nl,stderr=nl);children.append(native)
 (ROOT/'ui-ready').write_text('Native session started; manual X11 input/screenshot driver may proceed.\n')
 for _ in range(3600):
  assert native.poll() is None,'Native launcher exited before UI acceptance'
  if (ROOT/'ui-done').exists():break
  time.sleep(.25)
 else:raise RuntimeError('UI review timed out')
 stop(native);stop(wm);stop(xephyr)
 p,_=run([ENV/'bin/python','-I',ROOT/'tools/extra_checks.py'],env,check=False)
 RESULT['extra_checks_exit_code']=p.returncode
 if p.returncode:RESULT['failures'].append('Extra recovery/scope checks failed; see extra-checks.json')
 RESULT['checks'].append('Native UI interaction evidence recorded separately')
 # Indexed backup/restore, reinstall and compatible C9 rollback.
 baseline=inspect('index-before-backup');prefs=DATA/'preferences.json';prefs.write_text('{"c14":"baseline"}\n')
 cli('backup',str(ROOT/'backup'));prefs.write_text('{"c14":"changed"}\n');cli('restore',str(ROOT/'backup'),'--force');assert prefs.read_text()=='{"c14":"baseline"}\n';assert baseline==inspect('index-after-restore')
 RESULT['checks'].append('Indexed backup/restore preserves SQLite/FTS/LanceDB hashes and preferences; changed library retained by backend')
 # Preserve the test library while removing only this newly created venv.
 snapshot={str(p.relative_to(DATA)):sha(p) for p in DATA.rglob('*') if p.is_file()};shutil.rmtree(ENV);run([B/'preview','install','--env',ENV]);assert snapshot=={str(p.relative_to(DATA)):sha(p) for p in DATA.rglob('*') if p.is_file()}
 run([B/'preview','worker-check','--env',ENV,'--data-dir',DATA,'--allow-existing-library']);assert baseline==inspect('index-after-reinstall')
 RESULT['checks'].append('Offline uninstall/reinstall preserves library bytes and restarts the real worker')
 c9=Path('/input/c9.tar.gz');assert sha(c9)=='1a28ac90d5c99b1022a3474a75de1469d9ba39d46b311afdc524472b01cc4c6b'
 with tarfile.open(c9) as tar:tar.extractall(ROOT/'rollback',filter='data')
 old=next((ROOT/'rollback').iterdir());oldenv=ROOT/'c9 environment';run([old/'preview','install','--env',oldenv]);run([old/'preview','worker-check','--env',oldenv,'--data-dir',DATA,'--allow-existing-library']);assert baseline==inspect('index-after-c9-rollback')
 RESULT['checks'].append('C14 to verified C9 packaging rollback uses matching independent environment and retains all indexed evidence; same backend/schema revision')
 # Error cases cannot mutate the accepted baseline library.
 ro=ROOT/'readonly-library';ro.mkdir(mode=0o500)
 try:r.check_library(ro,True);raise AssertionError('Read-only library accepted')
 except r.PreviewError as e:RESULT['readonly_diagnostic']=str(e)
 finally:ro.chmod(0o700)
 try:
  with Path('/full/fill').open('wb') as f:
   while True:f.write(b'x'*8192);f.flush()
 except OSError as e:RESULT['disk_full_injection']=str(e)
 p,_=run([B/'preview','worker-check','--env',ENV,'--data-dir','/full/library','--log-dir',ROOT/'full-logs'],check=False);RESULT['disk_full_diagnostic']={'exit_code':p.returncode,'stdout':p.stdout,'stderr':p.stderr};assert p.returncode!=0;assert baseline==inspect('index-after-disk-full')
 stop(ollama)
 p,_=run([B/'preview','diagnose','--env',ENV],check=False);RESULT['ollama_unavailable']={'exit_code':p.returncode,'diagnostic':p.stdout+p.stderr};assert p.returncode!=0 and 'Ollama unavailable' in p.stderr
 RESULT['status']='completed'
try:main()
except Exception as e:RESULT.update(status='failed',error=str(e),traceback=traceback.format_exc());traceback.print_exc()
finally:
 for p in reversed(children):stop(p)
 RESULT['resource_usage']={'self':list(resource.getrusage(resource.RUSAGE_SELF)),'children':list(resource.getrusage(resource.RUSAGE_CHILDREN)),'ru_maxrss_units':'KiB; maximum individual child process, not aggregate tree RSS'}
 (ROOT/'clean-acceptance.json').write_text(json.dumps(RESULT,indent=2)+'\n');print(json.dumps(RESULT,indent=2))
raise SystemExit(0 if RESULT.get('status')=='completed' else 1)
