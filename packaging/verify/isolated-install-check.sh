#!/usr/bin/env bash
# Installs a built preview package into a bubblewrap sandbox (read-only host, empty /home and /tmp, scrubbed environment, no
# access to this checkout or any existing venv) and runs: install, `docket config`, daemon start, status, a real
# import + ask through the daemon against a scripted stand-in for Ollama (no model, no generation), clean stop, leftover check.
#   packaging/verify/isolated-install-check.sh /path/to/docket-dev-preview-....tar
set -euo pipefail
TAR="$(realpath "${1:?path to the package .tar}")"; HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
command -v bwrap >/dev/null || { echo "bwrap not installed" >&2; exit 2; }
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
mkdir -p "$W/work/home" "$W/work/run" "$W/pkg" "$W/work/docs"; chmod 700 "$W/work/run"
ln "$TAR" "$W/pkg/pkg.tar" 2>/dev/null || cp "$TAR" "$W/pkg/pkg.tar"
cp "$HERE/stub_ollama.py" "$W/work/"
printf 'Supply Agreement\n\nThe notice period for termination is 45 days.\n' > "$W/work/docs/agreement.txt"
cat > "$W/work/inner.sh" <<'IN'
set -u; W=/mnt/work; SOCK=$W/run/d.sock; C="curl -sS --unix-socket $SOCK"
mkdir -p $W/ext && tar -xf /mnt/pkg/pkg.tar -C $W/ext && cd $W/ext/docket-dev-preview-*/
t=$(date +%s.%N); ./install.sh $W/inst > $W/install.log 2>&1; echo "install: rc=$? $(echo "$(date +%s.%N) - $t" | bc) s, $(du -sh $W/inst | cut -f1)"
I=$W/inst; export DOCKET_DATA_DIR=$W/data OLLAMA_HOST=http://127.0.0.1:18434; mkdir -p $DOCKET_DATA_DIR
python3 $W/stub_ollama.py & SP=$!; sleep 0.5
$I/bin/docket config 2>&1 | grep -E "provider|data_dir"
t=$(date +%s.%N); DOCKET_SOCKET=$SOCK setsid $I/bin/docket-daemon > $W/daemon.log 2>&1 & DP=$!
for _ in $(seq 1800); do $C http://localhost/v1/status 2>/dev/null | grep -q '"state":"up"' && break; sleep 0.1; done
echo "first start to worker up: $(echo "$(date +%s.%N) - $t" | bc) s"; $C http://localhost/v1/status | head -c 200; echo
$C http://localhost/v1/config | head -c 120; echo
echo '{"paths":["/mnt/work/docs/agreement.txt"]}' > $W/m.json; $I/bin/docket import-run --manifest $W/m.json 2>/dev/null | tail -1 | cut -c1-160
TID=$($C -X POST -H 'content-type: application/json' -d '{"kind":"ask","question":"What is the notice period?"}' http://localhost/v1/tasks | python3 -c 'import sys,json;print(json.load(sys.stdin)["task_id"])')
timeout 90 $C -N http://localhost/v1/tasks/$TID/events | grep -E '"state":"(succeeded|failed)"|answer_outcome' | cut -c1-200
kill $DP; for _ in $(seq 100); do kill -0 $DP 2>/dev/null || break; sleep 0.1; done; kill $SP; sleep 1
echo "leftover docket processes: $(ps -eo args | grep -E 'docket' | grep -vc -E 'grep|ps -eo')"
IN
exec bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /home --tmpfs /tmp --tmpfs /run --tmpfs /root --tmpfs /mnt \
  --bind "$W/work" /mnt/work --ro-bind "$W/pkg" /mnt/pkg --unshare-pid --unshare-ipc --die-with-parent \
  env -i PATH=/usr/bin:/bin HOME=/mnt/work/home XDG_RUNTIME_DIR=/mnt/work/run XDG_DATA_HOME=/mnt/work/xdg/d XDG_CONFIG_HOME=/mnt/work/xdg/c XDG_CACHE_HOME=/mnt/work/xdg/k LANG=C.UTF-8 \
  bash /mnt/work/inner.sh
