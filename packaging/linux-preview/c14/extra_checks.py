"""Real packaged error/recovery checks, restricted to disposable copies."""
import hashlib,http.client,importlib.util,json,os,shutil,signal,socket,sqlite3,subprocess,time,traceback
from pathlib import Path
ROOT=Path('/acceptance');B=ROOT/'bundle with spaces';ENV=ROOT/'environment with spaces';BASE=ROOT/'library';OUT={}
spec=importlib.util.spec_from_file_location('r',B/'libexec/runtime.py');r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
def run(args,data,check=True,extra=None):
 env=r.isolated_env(data,ENV/'bin/python');env.update(extra or {})
 p=subprocess.run([str(B/'preview'),'cli','--env',str(ENV),'--data-dir',str(data),'--allow-existing-library','--',*map(str,args)],env=env,capture_output=True,text=True,timeout=240)
 if check:assert p.returncode==0,p.stdout+p.stderr
 return p
try:
 # Single-document cold/warm ingestion on a disposable library. A PDF comment
 # changes the source hash while preserving its rendered page, forcing reparse.
 perf=ROOT/'performance-library';pf=ROOT/'performance-fixtures';pf.mkdir();pdf=pf/'invoice.pdf';shutil.copyfile(ROOT/'fixtures/lossless-scanned.pdf',pdf)
 run(['sources','add',pf],perf);t=time.monotonic();cold=run(['ingest','--all'],perf);cold_time=time.monotonic()-t
 with pdf.open('ab') as f:f.write(b'\n% C14 warm ingestion benchmark\n')
 t=time.monotonic();warm=run(['ingest','--all'],perf);warm_time=time.monotonic()-t
 con=sqlite3.connect(perf/'docket.sqlite3');versions=con.execute('select status,count(*) from evidence_versions group by status').fetchall();assert con.execute('pragma integrity_check').fetchone()[0]=='ok';con.close()
 OUT['single_document_performance']={'first_pdf_ingestion_seconds':cold_time,'warm_modified_pdf_ingestion_seconds':warm_time,'cold_stdout':cold.stdout,'warm_stdout':warm.stdout,'version_statuses':versions,'warm_definition':'Same rendered scan with changed PDF comment/hash; OS/model caches warm, CLI process newly started'}
 parent=ROOT/'readonly-environment-parent';parent.mkdir(mode=0o500)
 p2=subprocess.run([str(B/'preview'),'install','--env',str(parent/'new environment')],capture_output=True,text=True,timeout=30)
 assert p2.returncode and 'not writable' in p2.stderr and not (parent/'new environment').exists();parent.chmod(0o700)
 OUT['readonly_environment']={'exit_code':p2.returncode,'diagnostic':p2.stderr,'environment_created':False}
 # Isolated failed and unsupported legacy files alongside a valid file.
 fixtures=ROOT/'error-fixtures';fixtures.mkdir();(fixtures/'broken.pdf').write_bytes(b'not a PDF');(fixtures/'legacy.doc').write_bytes(bytes.fromhex('d0cf11e0a1b11ae1')+b'synthetic invalid legacy file');(fixtures/'good.txt').write_text('Recovery control document: the correct recovery code is GREEN-19.\n')
 data=ROOT/'error-library';run(['sources','add',fixtures],data);p=run(['ingest','--all'],data,check=False)
 con=sqlite3.connect(data/'docket.sqlite3');con.row_factory=sqlite3.Row
 versions=[dict(v) for v in con.execute('select file_path,status,failure_reason from evidence_versions')];files=[dict(v) for v in con.execute('select path,outcome,failure_reason from ingestion_file_results')]
 assert any(v['file_path'].endswith('good.txt') and v['status']=='READY' for v in versions);assert con.execute('pragma integrity_check').fetchone()[0]=='ok';con.close()
 OUT['failed_and_legacy_ingestion']={'exit_code':p.returncode,'stdout':p.stdout,'stderr':p.stderr,'versions':versions,'file_results':files,'valid_file_indexed':True}
 # Actual mid-ingest process-group interruption, followed by a retry.
 interrupted=ROOT/'interrupted-library';shutil.copytree(BASE,interrupted);new=ROOT/'interrupted-fixtures';new.mkdir();shutil.copyfile(ROOT/'fixtures/lossless-scanned.pdf',new/'interrupted-scan.pdf');source=run(['sources','add',new],interrupted).stdout.strip().splitlines()[-1]
 env=r.isolated_env(interrupted,ENV/'bin/python');log=(ROOT/'interrupted-command.log').open('w');cmd=[str(B/'preview'),'cli','--env',str(ENV),'--data-dir',str(interrupted),'--allow-existing-library','--','ingest',source]
 p=subprocess.Popen(cmd,env=env,stdout=log,stderr=log,start_new_session=True);observed=False
 for _ in range(200):
  con=sqlite3.connect(interrupted/'docket.sqlite3');jobs=con.execute('select id,status from ingestion_jobs where source_id=?',(source,)).fetchall();con.close()
  if any(status.upper()=='RUNNING' for _,status in jobs):observed=True;break
  if p.poll() is not None:break
  time.sleep(.025)
 assert observed,'No running ingestion observed before interruption'
 os.killpg(p.pid,signal.SIGTERM);p.wait(timeout=15);log.close();retry=run(['ingest',source],interrupted)
 con=sqlite3.connect(interrupted/'docket.sqlite3');con.row_factory=sqlite3.Row;recovered=[dict(v) for v in con.execute('select file_path,status from evidence_versions where source_id=?',(source,))];jobs=[dict(v) for v in con.execute('select id,status,error from ingestion_jobs where source_id=?',(source,))];assert con.execute('pragma integrity_check').fetchone()[0]=='ok';assert recovered and all(v['status']=='READY' for v in recovered);con.close()
 OUT['interrupted_ingestion']={'observed_running':observed,'signal_exit_code':p.returncode,'retry_exit_code':retry.returncode,'retry_stdout':retry.stdout,'recovered':recovered,'jobs':jobs}
 # A real missing model is refused by the controller's GET /api/tags preflight.
 p=subprocess.run([str(B/'preview'),'diagnose','--env',str(ENV)],env={**os.environ,'DOCKET_GEN_MODEL':'C14-intentionally-uninstalled:latest'},capture_output=True,text=True,timeout=30)
 assert p.returncode and 'Required model not installed' in p.stderr
 OUT['missing_model']={'exit_code':p.returncode,'diagnostic':p.stdout+p.stderr}
 # A copied accepted index is queried and then revoked through the installed SourceManager.
 data=ROOT/'revoked-library';shutil.copytree(BASE,data);sock=ROOT/'run/revoked.sock';env=r.isolated_env(data,ENV/'bin/python');env.update(DOCKET_SOCKET=str(sock),DOCKET_WORKER_CMD='./worker',DOCKET_HEALTH_INTERVAL_MS='0')
 log=(ROOT/'revocation-daemon.log').open('w');daemon=subprocess.Popen([str(B/'bin/docketd')],cwd=B/'libexec',env=env,stdout=log,stderr=log)
 def req(method,path,body=None):
  c=http.client.HTTPConnection('localhost',timeout=180);c.sock=socket.socket(socket.AF_UNIX);c.sock.settimeout(180);c.sock.connect(str(sock));c.request(method,path,body=json.dumps(body) if body is not None else None,headers={'Content-Type':'application/json'});response=c.getresponse();b=json.loads(response.read()) if not path.endswith('/events') else response.read().decode();c.close();return b
 def ask(q,scope):
  task=req('POST','/v1/tasks',{'kind':'ask','question':q,'scope':scope,'stream':False,'deadline_ms':180000})['task_id'];sse=req('GET',f'/v1/tasks/{task}/events');events=[json.loads(l[6:]) for l in sse.splitlines() if l.startswith('data: ')];a=next(e['result'] for e in events if e['type']=='result');return task,a
 try:
  for _ in range(200):
   try:
    if req('GET','/v1/status')['worker']['state']=='up':break
   except OSError:pass
   time.sleep(.1)
  task,answer=ask('What is the total amount due in USD?',{'folder':'/acceptance/fixtures/lossless-scanned.pdf'})
  assert not answer['abstained'] and '9250' in answer['answer'].replace(',','') and answer['citations'];assert all(c['source_display_name']=='lossless-scanned.pdf' for c in answer['citations'])
  denied_task,denied=ask('What is the total invoice amount in USD?',{'folder':'/acceptance/fixtures/textlayer.pdf'})
  assert denied['abstained'] and not denied['citations'],denied
  OUT['single_file_scope']={'allowed_answer':answer,'other_file_answer':denied,'isolated':True}
  citation=answer['citations'][0];evidence=req('POST','/v1/evidence/get',{'task_id':task,'chunk_id':citation['chunk_id']});assert evidence['outcome']=='ok'
  code='from docket.interfaces.cli.context import build_context; build_context().source_manager.deactivate_source('+repr(citation['source_id'])+',reason="access_revoked")'
  subprocess.run([str(ENV/'bin/python'),'-I','-c',code],env=env,check=True,capture_output=True,text=True,timeout=30)
  revoked=req('POST','/v1/evidence/get',{'task_id':task,'chunk_id':citation['chunk_id']});assert revoked.get('outcome')=='source_unavailable',revoked
  _,answer=ask('What is the invoice amount?',{'source_id':citation['source_id']});assert answer['abstained'] and not answer['citations']
  OUT['revocation']={'previous_evidence':evidence,'after_revocation':revoked,'query_after_revocation':answer,'library_preserved':True}
 finally:
  daemon.terminate();daemon.wait(timeout=25);log.close()
 OUT['status']='passed'
except Exception as e:OUT.update(status='failed',error=str(e),traceback=traceback.format_exc());traceback.print_exc()
(ROOT/'extra-checks.json').write_text(json.dumps(OUT,indent=2)+'\n');print(json.dumps(OUT,indent=2));raise SystemExit(0 if OUT.get('status')=='passed' else 1)
