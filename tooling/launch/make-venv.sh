#!/usr/bin/env bash
# Creates an ISOLATED Python environment for this checkout from the pinned lock file. It never touches an existing environment.
#
#   tooling/launch/make-venv.sh --wheelhouse DIR [--cpu] [--dest DIR] [--dry-run]
#   tooling/launch/make-venv.sh --allow-network [--cpu]            # explicit opt-in: pip may download from the package index
#
#   --dest DIR         where to create it (default: <checkout>/.venv-docket). Must not exist, must not be a link, must not be
#                      inside the historical resource folder (DOCKET_RESOURCE_ROOT, checked only when set), and must not be, or
#                      contain, a folder the checkout's .venv / .venv-worker links point at.
#   --lock FILE        pinned requirements (default packaging/requirements-lock.txt; --cpu selects requirements-lock-cpu.txt)
#   --wheelhouse DIR   install only from wheels in DIR (pip --no-index). Required unless --allow-network.
#   --python PY        Python 3.12 interpreter (default python3.12, then python3)
#   --no-ledger-hook   do not install the start-up hook that counts model generations with THIS checkout's tooling/alpha/ledger.py
#   --dry-run          run every check and print the plan; create nothing
#
# The environment is created without system site packages. The docket package is made importable through a .pth file naming
# THIS checkout's services/document-worker/src (no build step, no network). The ledger hook names THIS checkout's tooling/alpha,
# never another checkout's. After it is built, point the launchers at it:  export DOCKET_WORKER_PYTHON=<dest>/bin/python
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
die() { echo "make-venv: $*" >&2; exit 2; }

dest="" lock="" wheelhouse="" py="" cpu=0 net=0 hook=1 dry=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dest) [ $# -ge 2 ] || die "--dest needs a folder"; dest="$2"; shift 2 ;;
    --lock) [ $# -ge 2 ] || die "--lock needs a file"; lock="$2"; shift 2 ;;
    --wheelhouse) [ $# -ge 2 ] || die "--wheelhouse needs a folder"; wheelhouse="$2"; shift 2 ;;
    --python) [ $# -ge 2 ] || die "--python needs an interpreter"; py="$2"; shift 2 ;;
    --cpu) cpu=1; shift ;;
    --allow-network) net=1; shift ;;
    --no-ledger-hook) hook=0; shift ;;
    --dry-run) dry=1; shift ;;
    -h|--help) sed -n '2,19p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument: $1 (try --help)" ;;
  esac
done

[ -n "$dest" ] || dest="$repo/.venv-docket"
[ -n "$lock" ] || { [ "$cpu" = 1 ] && lock="$repo/packaging/requirements-lock-cpu.txt" || lock="$repo/packaging/requirements-lock.txt"; }
[ -f "$lock" ] || die "lock file not found: $lock"
if [ -z "$py" ]; then
  if command -v python3.12 >/dev/null 2>&1; then py=python3.12; else py=python3; fi
fi
command -v "$py" >/dev/null 2>&1 || die "interpreter not found: $py"
"$py" -c 'import sys, venv; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)' 2>/dev/null \
  || die "$py is not Python 3.12 with the venv module"

# An interpreter that is itself inside a virtual environment is replaced by that environment's base interpreter, so the new
# environment is never derived from another one.
py="$("$py" -c 'import sys; print(sys._base_executable)')"

# --- where it may not go -----------------------------------------------------------------------------------------------------
[ ! -L "$dest" ] || die "refusing: $dest is a link"
[ ! -e "$dest" ] || die "refusing: $dest already exists (this script only creates new environments)"
want="$(realpath -m "$dest")"
if [ -n "${DOCKET_RESOURCE_ROOT:-}" ]; then
  root="$(realpath -m "$DOCKET_RESOURCE_ROOT")"
  case "$want/" in "$root"/*) die "refusing: $want is inside the historical resource folder $root" ;; esac
fi
for link in services/document-worker/.venv services/document-worker/.venv-worker services/voice/.venv services/voice/.venv-kivon; do
  if [ -e "$repo/$link" ]; then
    target="$(realpath "$repo/$link")"
    case "$want/" in "$target"/*) die "refusing: $want is inside $target (the target of $link)" ;; esac
    case "$target/" in "$want"/*) die "refusing: $want contains $target (the target of $link)" ;; esac
  fi
done
[ -d "$(dirname "$want")" ] || die "parent folder does not exist: $(dirname "$want")"
case "$dest" in *[[:space:]]*) die "refusing: a path with spaces breaks the launchers: $dest" ;; esac

# --- where the packages come from --------------------------------------------------------------------------------------------
if [ -n "$wheelhouse" ]; then
  [ -d "$wheelhouse" ] || die "wheelhouse not found: $wheelhouse"
  wheelhouse="$(cd "$wheelhouse" && pwd)"
elif [ "$net" != 1 ]; then
  die "no wheelhouse given. Pass --wheelhouse DIR (offline, recommended) or --allow-network to let pip download from the package index."
fi

# Which pins the wheelhouse can supply (read only).
coverage="$("$py" - "$lock" "${wheelhouse:-}" <<'PY'
import re, sys
from pathlib import Path
lock, wh = sys.argv[1], sys.argv[2]
canon = lambda n: re.sub(r"[-_.]+", "-", n).lower()
pins = {}
for line in Path(lock).read_text().splitlines():
    line = line.strip()
    if line and not line.startswith("#"):
        m = re.fullmatch(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+!-]+)", line)
        if not m:
            print(f"BAD {line}"); sys.exit(0)
        pins[canon(m.group(1))] = m.group(2)
have = set()
if wh:
    for w in Path(wh).glob("*.whl"):
        parts = w.name.split("-")
        if len(parts) >= 2:
            have.add((canon(parts[0]), parts[1].replace("_", "-")))
ok = sum(1 for n, v in pins.items() if (n, v.replace("_", "-")) in have)
print(f"OK {len(pins)} {ok}")
PY
)"
case "$coverage" in BAD*) die "the lock file has a line that is not an exact pin: ${coverage#BAD }" ;; esac
read -r _ total covered <<<"$coverage"
if [ -n "$wheelhouse" ] && [ "$covered" != "$total" ]; then
  msg="the wheelhouse $wheelhouse holds $covered of $total pinned wheels"
  [ "$dry" = 1 ] && echo "WARNING: $msg (a real run would fail; --no-index installs nothing else)" || die "$msg; build a complete one with: pip wheel -r $lock -w DIR"
fi

echo "plan:"
echo "  checkout     $repo"
echo "  environment  $dest   ($("$py" --version 2>&1), no system site packages)"
echo "  lock         $lock ($total pins)"
if [ -n "$wheelhouse" ]; then echo "  packages     wheelhouse $wheelhouse ($covered of $total pins present), no index"
else echo "  packages     package index (network allowed by --allow-network)"; fi
echo "  docket       .pth -> $repo/services/document-worker/src"
echo "  ledger hook  $([ "$hook" = 1 ] && echo "$repo/tooling/alpha (this checkout)" || echo "none")"
[ "$dry" = 1 ] && { echo "dry run: nothing created"; exit 0; }

# --- build -------------------------------------------------------------------------------------------------------------------
ok=0
cleanup() { [ "$ok" = 1 ] || { echo "make-venv: failed; removing the partial environment $dest" >&2; rm -rf -- "$dest"; }; }
trap cleanup EXIT
"$py" -m venv "$dest"
pipargs=(--disable-pip-version-check --quiet)
if [ -n "$wheelhouse" ]; then pipargs+=(--no-index --only-binary=:all: --find-links "$wheelhouse"); fi
"$dest/bin/python" -m pip install "${pipargs[@]}" -r "$lock"
site="$("$dest/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
printf '%s\n' "$repo/services/document-worker/src" > "$site/docket_checkout.pth"
if [ "$hook" = 1 ]; then
  printf "import sys; sys.path.insert(0, '%s'); import ledger; ledger.install()\n" "$repo/tooling/alpha" > "$site/docket_inference_ledger.pth"
fi
"$dest/bin/python" -c 'import sys; assert sys.prefix != sys.base_prefix; import docket; print("docket from", docket.__file__)'
ok=1
echo "created $dest"
echo "use it:  export DOCKET_WORKER_PYTHON=$dest/bin/python"
