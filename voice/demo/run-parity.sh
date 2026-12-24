#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; vr="$here/.."; . "$here/scratch-env.sh"
cd "$vr"; out=data/parity
backend=../document-worker/.venv/bin/python
"$backend" tools/docket_parity.py cases
HF_HOME="$PWD/models/hf" .venv-pocket/bin/python tools/docket_parity.py speak > /dev/null 2>&1
"$backend" - <<'PY' > $out/batch.in
import json
for c in json.load(open("data/parity/cases.json")):
    h = c.get("history") or []
    print(json.dumps({"id": c["id"], "text": c["question"], "history": h}))
    print(json.dumps({"id": c["id"], "wav": f"data/parity/questions/{c['id']}.wav", "history": h}))
PY
./build/docketd-target/release/docketd > data/docketd-parity.log 2>&1 &
daemon=$!; trap 'kill $daemon 2>/dev/null || true' EXIT
sleep 3
rm -rf $out/answers
./runtime/target/release/docket-voice-rd batch --audio-out $out/answers < $out/batch.in > $out/batch.jsonl 2> $out/batch.err
.venv/bin/python tools/docket_parity.py report
