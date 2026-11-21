"""Launch/stop only C6 scratch processes. No real libraries or default socket."""
from pathlib import Path
import os,subprocess,json,signal,time,sys
S=Path('/tmp/docket-c6-native');O=Path(__file__).resolve().parent
base=dict(os.environ,DOCKET_SOCKET=str(S/'s'),DOCKET_DATA_DIR=str(S/'data'),DOCKET_HEALTH_INTERVAL_MS='2000',LIBGL_ALWAYS_SOFTWARE='1',GALLIUM_DRIVER='llvmpipe')
def launch(role,mode='ready'):
 env=base.copy()
 if role=='daemon':
  env['DOCKET_WORKER_CMD']=f'/usr/bin/python3 {S}/worker.py --health --evidence --grants --pidfile {S}/worker.pid'
  if mode=='old-worker':env['DOCKET_WORKER_CMD']=f'/usr/bin/python3 {S}/worker.py --pidfile {S}/worker.pid'
  if mode=='missing-worker':env['DOCKET_WORKER_CMD']='/tmp/docket-c6-native/nonexistent-worker'
  if mode=='legacy':env['DOCKET_WORKER_CMD']=f'/usr/bin/python3 {S}/worker.py --pidfile {S}/worker.pid'
  cmd=['/tmp/docket-c6-target/debug/docketd']
 else:
  env['DOCKETD_BIN']=str(S/'nonexistent-daemon')
  if mode=='autolaunch':
   env['DOCKETD_BIN']='/tmp/docket-c6-target/debug/docketd'
   env['DOCKET_WORKER_CMD']=f'/usr/bin/python3 {S}/worker.py --health --evidence --grants --pidfile {S}/worker.pid'
  if mode=='auto':
   env['DOCKETD_BIN']='/tmp/docket-c6-target/debug/docketd'
   env['DOCKET_WORKER_CMD']=f'/usr/bin/python3 {S}/worker.py --health --evidence --grants --pidfile {S}/worker.pid'
  cmd=['/tmp/docket-c6-target/debug/docket-app']
 p=subprocess.Popen(cmd,env=env,stdout=(O/(role+'-'+mode+'.log')).open('a'),stderr=subprocess.STDOUT,start_new_session=True)
 (S/(role+'.pid')).write_text(str(p.pid)); print(role,p.pid)
def stop(role):
 p=S/(role+'.pid')
 if p.exists():
  pid=int(p.read_text())
  try:os.kill(pid,signal.SIGTERM)
  except ProcessLookupError:pass
  time.sleep(1);p.unlink()
if __name__=='__main__':
 if sys.argv[1]=='stop':stop(sys.argv[2])
 else:launch(*sys.argv[1:])
