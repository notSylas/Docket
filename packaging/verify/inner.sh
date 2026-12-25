# Runs INSIDE the sandbox (see isolated-install-check.sh). Prints PASS/FAIL/INFO/SKIPPED lines.
set -u
W=/mnt/work; export OLLAMA_HOST=http://127.0.0.1:18434 DOCKET_DATA_DIR=$W/data STUB_LOG=$W/stub.log DOCKET_SKIP_DOCTOR=1
export LIBGL_ALWAYS_SOFTWARE=1 NO_AT_BRIDGE=1 WEBKIT_DISABLE_COMPOSITING_MODE=1
SOCK=$W/run/docket/docketd.sock; C="curl -sS --unix-socket $SOCK"; DISP=:99
pass() { echo "PASS $1"; }; fail() { echo "FAIL $1${2:+: $2}"; }; info() { echo "INFO $1"; }
check() { local n="$1"; shift; if "$@" >/dev/null 2>&1; then pass "$n"; else fail "$n"; fi; }
now() { date +%s.%N; }; since() { awk -v a="$(now)" -v b="$1" 'BEGIN{printf "%.1f", a-b}'; }
leftover() { ps -eo pid,args | grep -E '(^| |/)(docketd|docket-kivon|docket-app|docket-daemon|docket-desktop)( |$)|docket worker|-m docket|docket import' | grep -v -E 'grep|inner.sh' ; }
wait_gone() { for _ in $(seq "${1:-100}"); do kill -0 "$2" 2>/dev/null || return 0; sleep 0.1; done; return 1; }
wait_status() { for _ in $(seq 600); do $C http://localhost/v1/status 2>/dev/null | grep -q '"state":"up"' && return 0; sleep 0.1; done; return 1; }
wait_kernel() { for _ in $(seq 600); do $C http://localhost/v1/kernel/about 2>/dev/null | grep -q . && $C -f http://localhost/v1/kernel/about >/dev/null 2>&1 && return 0; sleep 0.1; done; return 1; }
shot() { [ -n "${HAVE_X:-}" ] && DISPLAY=$DISP ffmpeg -loglevel error -y -f x11grab -video_size 1440x900 -i $DISP -frames:v 1 /mnt/shots/$1.png && info "screenshot $1.png"; }
win() { DISPLAY=$DISP python3 $W/xdrive.py windows 2>/dev/null | grep -c Docket; }
wait_window() { for _ in $(seq "${1:-300}"); do [ "$(win)" -ge 1 ] && return 0; sleep 0.2; done; return 1; }
sig_launcher() { kill -TERM "$1"; }
python3 $W/stub_ollama.py & STUB=$!; sleep 0.6
check "stand-in model server reachable on loopback inside the isolated network" curl -fsS http://127.0.0.1:18434/api/tags
check "no route to the host network (isolated)" bash -c '! curl -sS -m 2 http://1.1.1.1/ >/dev/null 2>&1'

# ---- 1. install --------------------------------------------------------------------------------------------------------
mkdir -p $W/ext && tar -xf /mnt/pkg/pkg.tar -C $W/ext && cd $W/ext/docket-*/
mkdir -p "$W/spaced dir"; I="$W/spaced dir/docket install"
t=$(now); ./install.sh "$I" --menu > $W/install.log 2>&1; rc=$?
info "install: rc=$rc in $(since $t) s, installed size $(du -sh "$I" | cut -f1) (venv $(du -sh "$I/venv" | cut -f1))"
[ $rc = 0 ] && pass "install into a path with a space" || { fail "install" "$(tail -3 $W/install.log)"; exit 1; }
check "menu entry written under XDG_DATA_HOME" grep -q "X-Docket-Prefix=$I" $W/xdg/d/applications/docket.desktop
for f in docketd docket-kivon docket-app docket-voice-rd; do check "binary present: $f" test -x "$I/bin/$f"; done
check "no build-machine path in launchers, lib, share, docs" bash -c "! grep -rIl -e '/home/pc' -e 'Rajdeep_Dev' -e 'Local_Agent' '$I/bin' '$I/lib' '$I/share' '$I/docs' 2>/dev/null | grep -q ."
check "no install-folder path in venv scripts or pyvenv.cfg" bash -c "! grep -lI -e '$I' '$I'/venv/bin/* '$I'/venv/pyvenv.cfg 2>/dev/null | grep -q ."
check "bundled launchers/docs/licences present" bash -c "test -f '$I/licenses/THIRD_PARTY_LICENSES.md' && test -f '$I/docs/INFERENCE-CONFIG.md' && test -f '$I/docs/SIGNING-UPDATE-ARCHITECTURE.md' && test -x '$I/bin/docket-uninstall'"

# ---- 2. relocation: the installed folder can be moved or renamed ------------------------------------------------------------
mv "$I" "$W/relocated"; I=$W/relocated
check "docket config after moving the folder" bash -c "'$I/bin/docket' config | grep -q provider"
check "console script (venv shebang) works after moving" bash -c "'$I/venv/bin/docket' --help >/dev/null"

# ---- 3. doctor -------------------------------------------------------------------------------------------------------------
$I/bin/docket doctor --brief > $W/doctor.txt 2>&1; rc=$?
info "doctor (stand-in model server) rc=$rc: $(grep -c '^WARN' $W/doctor.txt) WARN, $(grep -c '^BLOCK' $W/doctor.txt) BLOCK"; sed 's/^/INFO   /' $W/doctor.txt | head -14
[ $rc = 0 ] && ! grep -q '^BLOCK' $W/doctor.txt && pass "doctor reports no blocker with the model server up" || fail "doctor with model server up"
OLLAMA_HOST=http://127.0.0.1:18999 $I/bin/docket doctor --brief > $W/doctor-down.txt 2>&1; rc=$?
[ $rc = 1 ] && grep -q '^BLOCK · Ollama' $W/doctor-down.txt && grep -q 'Fix: Check http://127.0.0.1:18999' $W/doctor-down.txt && pass "doctor names the unreachable endpoint and the fix (exit 1)" || fail "doctor with model server down" "$(head -3 $W/doctor-down.txt)"
OLLAMA_HOST=http://192.0.2.5:11434 $I/bin/docket doctor --brief > $W/doctor-remote.txt 2>&1
grep -q 'DOCKET_ALLOW_REMOTE_INFERENCE' $W/doctor-remote.txt && pass "a remote host is refused unless explicitly allowed" || fail "remote host handling"
check "voice runtime found by doctor, models reported missing" grep -q "speech models are not in" $W/doctor.txt
check "document-model absence reported with a fix" grep -q "PDF layout and table structure models" $W/doctor.txt

# ---- 4. headless service: import, ask, SIGTERM -------------------------------------------------------------------------
t=$(now); setsid $I/bin/docket-daemon > $W/daemon.log 2>&1 & DP=$!
wait_status && info "daemon+worker up in $(since $t) s (first start, warm host cache)" || fail "daemon start" "$(tail -3 $W/daemon.log)"
$C http://localhost/v1/status | head -c 160; echo
echo '{"paths":["/mnt/work/docs/agreement.txt"]}' > $W/m.json
$I/bin/docket import-run --manifest $W/m.json 2>/dev/null | tail -1 | grep -q . && pass "real import through the installed worker" || fail "import"
TID=$($C -X POST -H 'content-type: application/json' -d '{"kind":"ask","question":"What is the notice period?"}' http://localhost/v1/tasks | python3 -c 'import sys,json;print(json.load(sys.stdin)["task_id"])')
timeout 90 $C -N http://localhost/v1/tasks/$TID/events | grep -E '"state":"(succeeded|failed)"' | head -1 | cut -c1-120
kill -TERM $DP; t=$(now); wait_gone 100 $DP && pass "docket-daemon exits on SIGTERM ($(since $t) s)" || fail "daemon did not exit"
sleep 0.5; [ -z "$(leftover)" ] && pass "SIGTERM of the headless service leaves 0 processes" || fail "leftover processes" "$(leftover)"
[ ! -S $SOCK ] && pass "socket removed" || fail "socket still present"
# the daemon killed hard: does the worker follow?
setsid $I/bin/docket-daemon > $W/daemon2.log 2>&1 & DP=$!; wait_status
kill -KILL $DP; sleep 6
if [ -n "$(leftover)" ]; then info "after SIGKILL of the service the worker was still running after 6 s: $(leftover | cut -c1-80)"; pkill -KILL -f 'docket worker'; else pass "after SIGKILL of the service the worker also ended (pipe closed) within 6 s"; fi
rm -f $SOCK

# ---- 5. Renaissance window ---------------------------------------------------------------------------------------------------
if [ -x /mnt/xvfb/Xvfb ]; then
  /mnt/xvfb/Xvfb $DISP -screen 0 1440x900x24 -nolisten tcp > $W/xvfb.log 2>&1 & XP=$!; sleep 2; HAVE_X=1; info "private display $DISP (Xvfb pid $XP), nothing on the host display"
  export DISPLAY=$DISP
  info "windows on the display before launch: $(win)"
  t=$(now); setsid $I/bin/docket-desktop > $W/desktop.log 2>&1 & LP=$!
  if wait_window 450; then pass "Renaissance window appeared ($(since $t) s from launch: service answering and window visible; the worker starts on demand)"; else fail "window did not appear" "$(tail -5 $W/desktop.log)"; fi
  info "launcher age $(ps -o etimes= -p $LP | tr -d ' ') s, window process age $(ps -eo etimes=,args= | awk '/[d]ocket-kivon/ {print $1; exit}') s, window list: $(DISPLAY=$DISP python3 $W/xdrive.py windows | cut -c1-60 | tr '\n' ';')"
  sleep 3; shot 01-renaissance-window-start
  grep -q "docket-kivon" <(ps -eo args) && pass "window process is the installed docket-kivon" || fail "docket-kivon not running"
  python3 $W/xdrive.py click 700 772; python3 $W/xdrive.py type "What is the notice period?"; python3 $W/xdrive.py key Return
  for _ in $(seq 120); do grep -q "POST /api/chat" $W/stub.log 2>/dev/null && break; sleep 0.5; done
  sleep 4; shot 02-renaissance-question-through-window
  grep -q "POST /api/chat model=qwen3.5:9b-q4_K_M" $W/stub.log && pass "a question typed in the window reached the daemon and the (stand-in) model" || fail "typed question did not reach the model"
  t=$(now); kill -TERM $LP; wait_gone 150 $LP; rc=$?; sleep 0.5
  [ $rc = 0 ] && pass "SIGTERM to docket-desktop: launcher exited in $(since $t) s" || fail "launcher still running after SIGTERM"
  [ -z "$(leftover)" ] && pass "SIGTERM to the desktop leaves 0 processes (service, worker, window all gone)" || fail "leftover after desktop SIGTERM" "$(leftover)"
  [ ! -S $SOCK ] && pass "socket removed after desktop SIGTERM" || fail "socket remains"
  [ "$(win)" = 0 ] && pass "no window left on the display" || fail "window still on display"

  # shared session: the service outlives the window launcher; docket-stop ends it
  DOCKET_SHARED_DAEMON=1 setsid $I/bin/docket-desktop > $W/desktop-shared.log 2>&1 & LP=$!
  wait_window 450 && info "shared session window up"; sleep 2
  kill -TERM $LP; wait_gone 100 $LP; sleep 1
  $C -f http://localhost/v1/status >/dev/null 2>&1 && pass "shared session: the service keeps running after the launcher is told to stop" || fail "shared service died"
  [ "$(win)" = 0 ] && pass "shared session: this launcher's own window was closed" || fail "shared session: window left open"
  $I/bin/docket-stop; sleep 1; [ -z "$(leftover)" ] && pass "docket-stop ends the shared service; 0 processes left" || fail "leftover after docket-stop" "$(leftover)"

  # a service that was already running is not stopped by the window launcher
  setsid $I/bin/docket-daemon > $W/daemon3.log 2>&1 & DP=$!; wait_kernel
  setsid $I/bin/docket-desktop > $W/desktop-pre.log 2>&1 & LP=$!
  wait_window 300 && info "window attached to the pre-existing service"; sleep 2
  kill -TERM $LP; wait_gone 100 $LP; sleep 1
  $C -f http://localhost/v1/status >/dev/null 2>&1 && kill -0 $DP 2>/dev/null && pass "a pre-existing service is left running by the launcher" || fail "pre-existing service was stopped"
  [ "$(win)" = 0 ] && pass "its window was closed" || fail "window left open"
  kill -TERM $DP; wait_gone 100 $DP; sleep 0.5; [ -z "$(leftover)" ] && pass "cleanup of the pre-existing service leaves 0" || fail "leftover" "$(leftover)"

  # egui fallback: the app itself owns the service it starts
  setsid $I/bin/docket-desktop-egui > $W/egui.log 2>&1 & AP=$!
  if wait_window 300; then pass "egui fallback window appeared"; sleep 3; shot 03-egui-fallback-window; else fail "egui window did not appear" "$(tail -3 $W/egui.log)"; fi
  ps -eo args | grep -q "[d]ocketd" && pass "egui app started its own service" || fail "egui app did not start a service"
  t=$(now); kill -TERM $AP; wait_gone 100 $AP; rc=$?
  [ $rc = 0 ] && pass "SIGTERM to docket-app: exited in $(since $t) s" || fail "docket-app ignored SIGTERM"
  sleep 0.5; [ -z "$(leftover)" ] && pass "SIGTERM to the egui app leaves 0 processes (daemon and worker stopped)" || fail "egui leftover" "$(leftover)"
  kill $XP
else
  echo "SKIPPED window phases: no Xvfb was provided (--xvfb PATH)"
fi

# ---- 6. uninstall -----------------------------------------------------------------------------------------------------------
mkdir -p $W/data/keepme && echo x > $W/data/keepme/file
$I/bin/docket-uninstall --dry-run | sed 's/^/INFO   /' | head -4
$I/bin/docket-uninstall --remove-data > $W/un1.log 2>&1; rc=$?
[ $rc = 2 ] && [ -d "$I" ] && [ -d $W/data ] && pass "--remove-data without the confirm flag removes nothing (exit 2)" || fail "remove-data guard" "rc=$rc"
# recognises only Docket installations
mkdir -p $W/notdocket && ( cd $W/notdocket && cp "$I/bin/docket-uninstall" ./u.sh && ./u.sh --prefix $W/notdocket >/dev/null 2>&1 ); [ -d $W/notdocket ] && pass "refuses a folder that is not a Docket installation" || fail "removed a foreign folder"
# data removal path on a decoy installation (so the real one is not rebuilt): marker files only
D=$W/decoy; mkdir -p $D/bin $D/venv $D/xdg; touch $D/MANIFEST.json $D/venv/pyvenv.cfg; printf '#!/bin/sh\n' > $D/bin/docketd; chmod +x $D/bin/docketd; cp "$I/bin/docket-uninstall" $D/bin/
mkdir -p $W/data2/lib $W/state2; echo x > $W/data2/lib/f; echo x > $W/state2/log
DOCKET_DATA_DIR=$W/data2 XDG_STATE_HOME=$W/state2x $D/bin/docket-uninstall --remove-data --confirm-delete-my-data > $W/un2.log 2>&1
[ ! -d $D ] && [ ! -d $W/data2 ] && pass "--remove-data --confirm-delete-my-data deletes the installation and the data folder" || fail "confirmed data removal" "$(cat $W/un2.log | tail -3)"
$I/bin/docket-uninstall > $W/un3.log 2>&1; rc=$?
[ $rc = 0 ] && [ ! -d "$I" ] && pass "uninstall removed the installation" || fail "uninstall" "$(tail -3 $W/un3.log)"
[ -f $W/data/keepme/file ] && pass "default uninstall kept the data folder" || fail "data was removed by default"
[ ! -f $W/xdg/d/applications/docket.desktop ] && pass "menu entry removed (even after the folder was moved)" || fail "menu entry left behind"
kill $STUB 2>/dev/null
echo "done"
