#!/usr/bin/env python3
"""Source-independent host-library isolation. Explicitly NOT a clean-machine test."""
import argparse,os,subprocess
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);p.add_argument('--bundle',type=Path,required=True);p.add_argument('--x11',action='store_true');p.add_argument('command',nargs=argparse.REMAINDER);a=p.parse_args()
root=a.root.resolve()
for n in ('home','scratch','run','tools'):(root/n).mkdir(mode=0o700,exist_ok=True)
cmd=['bwrap','--die-with-parent','--unshare-user','--unshare-pid','--unshare-net','--unshare-ipc','--unshare-uts','--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64','--symlink','usr/bin','/bin','--symlink','usr/sbin','/sbin','--proc','/proc','--dev','/dev','--tmpfs','/tmp','--tmpfs','/run','--dir','/etc','--ro-bind','/etc/ld.so.cache','/etc/ld.so.cache','--ro-bind','/etc/fonts','/etc/fonts','--ro-bind','/etc/os-release','/etc/os-release','--bind',str(root),'/acceptance','--ro-bind',str(a.bundle.resolve()),'/acceptance/bundle','--clearenv']
env={'PATH':'/usr/bin:/bin','HOME':'/acceptance/home','TMPDIR':'/acceptance/scratch','XDG_RUNTIME_DIR':'/acceptance/run','LANG':'C.UTF-8','HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','OMP_NUM_THREADS':'2','DOCKET_GEN_MODEL':'qwen3:8b','DOCKET_ANSWER_THINK':'false','DOCKET_NUM_PREDICT':'256','DOCKET_NUM_CTX':'4096'}
if a.x11:
    cmd+=['--ro-bind','/tmp/.X11-unix','/tmp/.X11-unix']
    env.update(DISPLAY=':105',XDG_SESSION_TYPE='x11',LIBGL_ALWAYS_SOFTWARE='1')
for k,v in env.items():cmd+=['--setenv',k,v]
command=a.command[1:] if a.command[:1]==['--'] else a.command
raise SystemExit(subprocess.run(cmd+['--chdir','/acceptance','--']+command).returncode)
