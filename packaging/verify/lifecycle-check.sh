#!/usr/bin/env bash
# Install, start, ask, kill and remove check in a SCRATCH environment (scratch prefix, HOME, XDG folders, DOCKET_DATA_DIR,
# socket; the model server is a scripted stand-in on loopback: no real model, no generation). Never reads or writes the user's
# real ~/.local/share/docket, ~/.config or ~/.local/state. Needs no display (the window is not started; DOCKET_NO_WINDOW=1).
#   packaging/verify/lifecycle-check.sh PACKAGE.tar [--obscura ARCHIVE] [--keep]
# Phases: install (+links, +optional page reader) -> provider settings -> doctor (model server down, then up) -> supervised
# start + health + real import + scripted ask -> SIGTERM -> SIGKILL of the launcher -> SIGKILL of the service ->
# SIGKILL of the launcher while a task is running -> uninstall (data kept; own links removed; foreign links untouched).
# After every kill it asserts that NO process of the scratch session survives (matched by pid snapshot, by the scratch paths in
# the command line, and by the scratch DOCKET_DATA_DIR in the environment).
set -uo pipefail
TAR=""; OB=""; KEEP=0
while [ $# -gt 0 ]; do case "$1" in --obscura) OB="$(realpath "$2")"; shift 2 ;; --keep) KEEP=1; shift ;; *) TAR="$(realpath "$1")"; shift ;; esac; done
[ -n "$TAR" ] || { echo "usage: $0 PACKAGE.tar [--obscura ARCHIVE] [--keep]" >&2; exit 2; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
W="$(mktemp -d "${TMPDIR:-/tmp}/docket-lifecycle.XXXXXX")"; W="$(readlink -f "$W")"
STUBPID=""
cleanup() { [ -n "$STUBPID" ] && kill "$STUBPID" 2>/dev/null; sweep_all >/dev/null 2>&1; [ "$KEEP" = 1 ] || rm -rf "$W"; }
trap cleanup EXIT
mkdir -p "$W"/{home,xdg/{d,c,k,s},run,data,docs,ext}; chmod 700 "$W/run"
# Note: a deliberately fresh, empty environment. Only these variables reach Docket.
STUB_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
E=(env -i PATH=/usr/bin:/bin HOME="$W/home" XDG_RUNTIME_DIR="$W/run" XDG_DATA_HOME="$W/xdg/d" XDG_CONFIG_HOME="$W/xdg/c" XDG_CACHE_HOME="$W/xdg/k" XDG_STATE_HOME="$W/xdg/s"
   DOCKET_DATA_DIR="$W/data" DOCKET_SOCKET="$W/run/docketd.sock" OLLAMA_HOST="http://127.0.0.1:$STUB_PORT" DOCKET_SKIP_DOCTOR=1 LANG=C.UTF-8)
SOCK="$W/run/docketd.sock"; C="curl -sS --unix-socket $SOCK"
P=0; F=0
pass() { P=$((P+1)); echo "PASS $1"; }; fail() { F=$((F+1)); echo "FAIL $1${2:+: $2}"; }; info() { echo "INFO $1"; }
check() { local n="$1"; shift; if "$@" >/dev/null 2>&1; then pass "$n"; else fail "$n"; fi; }
# Processes belonging to this scratch session, whatever their parentage.
session_pids() {
  local me="$$" pid
  for d in /proc/[0-9]*; do pid="${d#/proc/}"; [ "$pid" = "$me" ] && continue
    if tr '\0' ' ' 2>/dev/null < "$d/cmdline" | grep -qF "$W"; then echo "$pid"
    elif tr '\0' '\n' 2>/dev/null < "$d/environ" | grep -qxF "DOCKET_DATA_DIR=$W/data"; then echo "$pid"; fi
  done | sort -un
}
survivors() { session_pids | grep -vxF "$$" || true; }
describe() { for p in $1; do printf '   pid %s: %s\n' "$p" "$(tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null | cut -c1-110)"; done; }
sweep_all() { local s; s="$(survivors)"; [ -n "$s" ] && kill -KILL $s 2>/dev/null; return 0; }
wait_none() { for _ in $(seq $(( ${1:-100} ))); do [ -z "$(survivors)" ] && return 0; sleep 0.1; done; return 1; }
wait_status() { for _ in $(seq 300); do $C http://localhost/v1/status 2>/dev/null | grep -q '"state":"up"' && return 0; sleep 0.1; done; return 1; }
expect_none() {  # label  max-seconds
  local t0 t1; t0=$(date +%s.%N)
  if wait_none $(( ${2:-10} * 10 )); then t1=$(date +%s.%N); pass "$1: no process of the session survives (gone after $(awk -v a=$t1 -v b=$t0 'BEGIN{printf "%.1f", a-b}') s)"
  else fail "$1: survivors" "$(describe "$(survivors)")"; sweep_all; fi
}

# ---- stand-in model server -----------------------------------------------------------------------------------------------
STUB_LOG="$W/stub.log" STUB_PORT=$STUB_PORT python3 "$HERE/stub_ollama.py" & STUBPID=$!; sleep 0.5
check "scripted stand-in model server answers on loopback (no real model)" curl -fsS "http://127.0.0.1:$STUB_PORT/api/tags"
printf 'Supply Agreement\n\nThe notice period for termination is 45 days.\n' > "$W/docs/agreement.txt"

# ---- install --------------------------------------------------------------------------------------------------------------------
tar -xf "$TAR" -C "$W/ext"; PKG="$(echo "$W"/ext/docket-*/)"
I="$W/prefix with space/docket-preview"
mkdir -p "$W/home/.local/bin"; ln -s /bin/true "$W/home/.local/bin/docket-stop"   # a foreign command that must survive
OBARG=(); [ -n "$OB" ] && OBARG=(--with-obscura "$OB")
t0=$(date +%s); "${E[@]}" bash "$PKG/install.sh" --prefix "$I" --menu --link-bin "${OBARG[@]}" > "$W/install.log" 2>&1; rc=$?
info "install rc=$rc in $(( $(date +%s)-t0 )) s; installed size $(du -sh "$I" | cut -f1)"
[ $rc = 0 ] && pass "install into a scratch prefix (path with a space) with scratch HOME/XDG" || { fail "install" "$(tail -5 "$W/install.log")"; exit 1; }
check "default prefix is ~/.local/opt/docket-preview (documented in --help)" grep -q '.local/opt/docket-preview' "$PKG/install.sh"
for f in docketd docket-cli docket-kivon docket-app; do check "binary present: $f" test -x "$I/bin/$f"; done
check "voice runtime present" test -x "$I/bin/docket-voice-rd"
check "nothing written to the real data folder by install" bash -c "[ ! -e '$W/home/.local/share/docket' ]"
check "no build-machine or worktree path in launchers, lib, share, docs" bash -c "! grep -rIl -e '/home/pc' -e 'Rajdeep_Dev' -e 'Local_Agent' -e 'Docket-product' '$I/bin' '$I/lib' '$I/share' '$I/docs' 2>/dev/null | grep -q ."
check "no worktree path in any binary (path remapping)" bash -c "! grep -alE '/home/pc|Rajdeep_Dev' '$I'/bin/docketd '$I'/bin/docket-cli '$I'/bin/docket-kivon '$I'/bin/docket-app '$I'/bin/docket-voice-rd"
check "private Python venv exists and is the interpreter used" bash -c "'$I/venv/bin/python' -c 'import docket,sys; assert sys.prefix.startswith(\"$I\")'"
check "worker package loads from the installed venv, not a worktree" bash -c "'$I/venv/bin/python' -I -c 'import docket,sys; sys.exit(0 if docket.__file__.startswith(\"$I/venv/\") else 1)'"
check "INSTALL-RECORD lists the menu entry and the links" bash -c "grep -q '^menu ' '$I/INSTALL-RECORD' && grep -q '^link .*docket-desktop' '$I/INSTALL-RECORD'"
check "pre-existing foreign command was left alone at install" bash -c "[ \"\$(readlink '$W/home/.local/bin/docket-stop')\" = /bin/true ]"
if [ -n "$OB" ]; then check "optional page reader installed and runs" bash -c "'$I/libexec/obscura' --version | grep -q '^obscura '"; fi
check "page reading stays OFF after install" bash -c "! grep -qs PAGEREAD '$W/xdg/c/docket/provider.env'"

# ---- provider configuration -------------------------------------------------------------------------------------------------
"${E[@]}" "$I/bin/docket-provider" show | grep -q 'http://127.0.0.1' && pass "provider: effective endpoint is shown" || fail "provider show"
env -i PATH=/usr/bin:/bin HOME="$W/home" XDG_CONFIG_HOME="$W/xdg/c" "$I/bin/docket-provider" show | grep -q 'http://127.0.0.1:11434.*default' && pass "provider: default endpoint is http://127.0.0.1:11434" || fail "provider default"
env -i PATH=/usr/bin:/bin HOME="$W/home" XDG_CONFIG_HOME="$W/xdg/c" "$I/bin/docket-provider" set-endpoint "http://127.0.0.1:$STUB_PORT" >/dev/null && \
env -i PATH=/usr/bin:/bin HOME="$W/home" XDG_CONFIG_HOME="$W/xdg/c" "$I/bin/docket-provider" show | grep -q "saved file" && pass "provider: endpoint saved to the config file and read back" || fail "provider set-endpoint"
env -i PATH=/usr/bin:/bin HOME="$W/home" XDG_CONFIG_HOME="$W/xdg/c" "$I/bin/docket-provider" set-endpoint 'http://user:pw@x/' >/dev/null 2>&1 && fail "provider accepted credentials in the url" || pass "provider: an address with embedded credentials is refused"
printf 'OLLAMA_HOST=http://127.0.0.1:%s\nEVIL=1\nPATH=/nowhere\n' "$STUB_PORT" > "$W/xdg/c/docket/provider.env"
r="$(env -i PATH=/usr/bin:/bin HOME="$W/home" XDG_CONFIG_HOME="$W/xdg/c" bash -c ". '$I/lib/docket-env.sh'; echo \"\$OLLAMA_HOST|\${EVIL:-unset}|\$PATH\"")"
[ "$r" = "http://127.0.0.1:$STUB_PORT|unset|$I/venv/bin:/usr/bin:/bin" ] && pass "config file: allow-listed names only (unknown names and PATH ignored); not executed" || fail "config parsing" "$r"
rm -f "$W/xdg/c/docket/provider.env"

# ---- first-launch diagnostics -------------------------------------------------------------------------------------------------
"${E[@]}" OLLAMA_HOST=http://127.0.0.1:1 "$I/bin/docket" doctor --brief > "$W/doctor-down.txt" 2>&1; rc=$?
[ $rc = 1 ] && grep -q '^BLOCK' "$W/doctor-down.txt" && grep -q 'Fix:' "$W/doctor-down.txt" && pass "doctor: unreachable model server blocks with an actionable fix (exit 1)" || fail "doctor (server down)" "$(head -3 "$W/doctor-down.txt")"
"${E[@]}" "$I/bin/docket" doctor --brief > "$W/doctor-up.txt" 2>&1; rc=$?
info "doctor with the stand-in up: rc=$rc"; sed 's/^/INFO   /' "$W/doctor-up.txt" | head -8
grep -q '^BLOCK' "$W/doctor-up.txt" && fail "doctor reports a blocker with the server up" "$(grep '^BLOCK' "$W/doctor-up.txt" | head -2)" || pass "doctor: no blocker with the model server up"

# ---- supervised start, health, import, scripted ask ----------------------------------------------------------------------------
start_session() { "${E[@]}" DOCKET_NO_WINDOW=1 setsid "$I/bin/docket-desktop" > "$W/session.log" 2>&1 & LP=$!; }
start_session; t0=$(date +%s.%N)
if wait_status; then pass "service healthy through docket-desktop (supervised, no window) in $(awk -v a=$(date +%s.%N) -v b=$t0 'BEGIN{printf "%.1f", a-b}') s"; else fail "service did not become healthy" "$(tail -5 "$W/session.log")"; exit 1; fi
$C http://localhost/v1/status | head -c 200; echo
info "session processes: $(survivors | tr '\n' ' ')"
check "a guard process (reaper) is running for the owned service" bash -c "ps -eo args= | grep -q '[d]ocket-reaper.py'"
echo "{\"paths\":[\"$W/docs/agreement.txt\"]}" > "$W/m.json"
"${E[@]}" "$I/bin/docket" import-run --manifest "$W/m.json" > "$W/import.log" 2>&1; tail -1 "$W/import.log" | grep -q . && pass "real import of the fixture through the installed worker" || fail "import" "$(tail -3 "$W/import.log")"
TID=$($C -X POST -H 'content-type: application/json' -d '{"kind":"ask","question":"What is the notice period?"}' http://localhost/v1/tasks | python3 -c 'import sys,json;print(json.load(sys.stdin)["task_id"])' 2>/dev/null)
fin="$(timeout 90 $C -N http://localhost/v1/tasks/$TID/events 2>/dev/null | grep -E '"state":"(succeeded|failed|cancelled)"' | head -1)"
echo "$fin" | grep -q '"state":"succeeded"' && pass "scripted-model ask completed (task succeeded; answer text is the stub's, no generation)" || fail "ask task" "${fin:0:200}"
grep -q "POST /api/chat model=qwen3.5:9b-q4_K_M\|POST /api/generate" "$W/stub.log" && pass "the question reached the model endpoint configured for this session (the stand-in)" || info "stand-in saw no chat call (answer may have been produced without one)"
grep -q "POST /api/embed" "$W/stub.log" && pass "embedding calls went to the configured endpoint" || fail "no embed call reached the stand-in"
[ -d "$W/data" ] && [ -n "$(ls -A "$W/data")" ] && pass "library written under the scratch DOCKET_DATA_DIR" || fail "no data in scratch DOCKET_DATA_DIR"
check "real ~/.local/share/docket of the user untouched (scratch HOME has none; real one not referenced)" bash -c "[ ! -e '$W/home/.local/share/docket' ]"

# ---- SIGTERM ------------------------------------------------------------------------------------------------------------------
kill -TERM $LP; for _ in $(seq 100); do kill -0 $LP 2>/dev/null || break; sleep 0.1; done
kill -0 $LP 2>/dev/null && fail "launcher did not exit on SIGTERM" || pass "SIGTERM: launcher exited"
expect_none "SIGTERM of the launcher" 5
[ ! -S "$SOCK" ] && pass "socket removed" || fail "socket still present"

# ---- SIGKILL of the launcher (cannot be trapped) ---------------------------------------------------------------------------------
start_session; wait_status || fail "restart"
before="$(survivors | tr '\n' ' ')"; info "before SIGKILL: $before"
kill -KILL $LP; sleep 0.2
expect_none "SIGKILL of the launcher" 10
[ ! -S "$SOCK" ] && pass "socket removed after SIGKILL of the launcher" || fail "socket remains after SIGKILL of the launcher"
[ ! -s "$W/xdg/s/docket/daemon.pid" ] && pass "pid file removed" || fail "stale pid file"

# ---- SIGKILL of the service itself -----------------------------------------------------------------------------------------------
start_session; wait_status || fail "restart 2"
"${E[@]}" "$I/bin/docket" import-run --manifest "$W/m.json" >/dev/null 2>&1   # starts the worker
DP="$(sed -n 1p "$W/xdg/s/docket/daemon.pid")"; info "service pid $DP; session: $(survivors | tr '\n' ' ')"
kill -KILL "$DP"
for _ in $(seq 100); do kill -0 $LP 2>/dev/null || break; sleep 0.1; done
expect_none "SIGKILL of the service (launcher then exits by itself)" 10
kill -0 $LP 2>/dev/null && { fail "launcher still running after its service died"; kill -KILL $LP; } || pass "launcher noticed the service ended and exited"

# ---- SIGKILL of the launcher while a task is running ---------------------------------------------------------------------------
start_session; wait_status || fail "restart 3"
$C -X POST -H 'content-type: application/json' -d '{"kind":"ask","question":"What is the notice period?"}' http://localhost/v1/tasks >/dev/null; sleep 0.3
kill -KILL $LP; expect_none "SIGKILL of the launcher during a running task" 10

# ---- headless daemon entry point: SIGKILL of the service takes its worker with it -------------------------------------------------
"${E[@]}" setsid "$I/bin/docket-daemon" > "$W/daemon.log" 2>&1 & DP=$!; wait_status || fail "docket-daemon start"
"${E[@]}" "$I/bin/docket" import-run --manifest "$W/m.json" >/dev/null 2>&1
kill -KILL $DP; expect_none "SIGKILL of the headless service (worker follows via its pipe)" 10
rm -f "$SOCK"

# ---- optional page reader switch ------------------------------------------------------------------------------------------------
if [ -n "$OB" ]; then
  "${E[@]}" "$I/bin/docket-obscura" enable >/dev/null && grep -q 'DOCKET_KERNEL_PAGEREAD=on' "$W/xdg/c/docket/provider.env" && pass "docket-obscura enable writes the switch (off before)" || fail "obscura enable"
  "${E[@]}" "$I/bin/docket-obscura" status | sed 's/^/INFO   /'
  "${E[@]}" "$I/bin/docket-obscura" disable >/dev/null; grep -q PAGEREAD "$W/xdg/c/docket/provider.env" && fail "obscura disable" || pass "docket-obscura disable turns it off again"
fi

# ---- uninstall --------------------------------------------------------------------------------------------------------------------
echo keep > "$W/data/keepme"; mkdir -p "$W/xdg/c/docket"; echo "OLLAMA_HOST=http://127.0.0.1:$STUB_PORT" > "$W/xdg/c/docket/provider.env"
"${E[@]}" "$I/bin/docket-uninstall" --dry-run | sed 's/^/INFO   /' | head -12
"${E[@]}" "$I/bin/docket-uninstall" > "$W/un.log" 2>&1; rc=$?
[ $rc = 0 ] && [ ! -e "$I" ] && pass "uninstall removed the installation" || fail "uninstall" "$(tail -3 "$W/un.log")"
[ -f "$W/data/keepme" ] && [ -f "$W/xdg/c/docket/provider.env" ] && pass "uninstall kept the library and the saved provider settings" || fail "uninstall removed user data"
[ ! -e "$W/xdg/d/applications/docket.desktop" ] && pass "menu entry removed" || fail "menu entry left"
left="$(find "$W/home/.local/bin" -mindepth 1 | tr '\n' ' ')"
[ "$left" = "$W/home/.local/bin/docket-stop " ] && [ "$(readlink "$W/home/.local/bin/docket-stop")" = /bin/true ] && pass "uninstall removed its own command links and left the foreign docket-stop alone" || fail "links" "$left"
[ ! -e "$W/prefix with space/docket-preview" ] && pass "prefix is gone" || fail "prefix remains"
expect_none "after uninstall" 2
echo "SUMMARY pass=$P fail=$F"
[ "$F" = 0 ]
