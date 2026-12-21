# Source this. Points every Docket process at a throwaway library under voice-rd/data, never at your own.
_VR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"
# Everything inherited is dropped, except the three experimental table settings (off unless you set them).
for _v in $(env | grep -o '^DOCKET_[A-Z0-9_]*' | grep -vxE 'DOCKET_(TABLE_PERIOD_BINDING|PLANNER_TYPED_SCHEMA|TABLE_COMBINE)'); do unset "$_v"; done
export DOCKET_DATA_DIR="$_VR/data/scratch-library"
export DOCKET_SOCKET="$_VR/data/docketd.sock"
export DOCKET_NO_HISTORY=1
export HF_HUB_OFFLINE=1
export PYTHONPATH="$_VR/../document-worker/src"
export DOCKET_WORKER_CMD="$_VR/../document-worker/.venv/bin/docket worker"
DOCKET_BIN="$_VR/../document-worker/.venv/bin/docket"
