"""Write the DQC-1 candidate manifest: commit, candidate hash, effective inference settings, model digests, dependency versions
and hardware. Reads only; nothing is written to any library.   PY -I manifest.py OUT.json"""
import json, os, platform, subprocess, sys, urllib.request
from importlib import metadata
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import candidate

candidate.apply_env()
eff = candidate.effective()
def sh(*a):
    return subprocess.run(a, capture_output=True, text=True, check=False).stdout.strip()
tags = json.load(urllib.request.urlopen("http://localhost:11434/api/tags"))["models"]
used = {eff["gen_model"], eff["embed_model"], eff.get("vision_model")}
models = {m["name"]: {"digest": m["digest"], "size": m["size"], "details": m["details"]} for m in tags if m["name"] in used}
pkgs = ["pydantic", "sqlalchemy", "openpyxl", "pypdf", "pdfplumber", "pymupdf", "lancedb", "ollama", "httpx", "jsonschema", "pytest"]
versions = {}
for p in pkgs:
    try:
        versions[p] = metadata.version(p)
    except metadata.PackageNotFoundError:
        pass
keys = ["gen_model", "embed_model", "vision_model", "answer_think", "answer_temperature", "num_ctx", "default_top_k", "retrieval_pool_k",
        "table_query_model", "table_query_num_predict", "table_query_max_tables", "table_query_enabled", "unified_engine_enabled",
        "spreadsheet_recovery_enabled", "adaptive_thinking_enabled", "structured_evidence", "coverage_guard_enabled",
        "claim_verification_shadow", "claim_verification_semantic"]
out = {
    "name": "DQC-1", "git": candidate.run_record(), "candidate_json_sha256": candidate.candidate_hash(),
    "candidate_flags": candidate.CANDIDATE["settings"], "inference_settings": {k: eff.get(k) for k in keys},
    "ollama": {"version": sh("ollama", "--version"), "models": models},
    "python": sys.version, "packages": versions, "platform": platform.platform(),
    "hardware": {"cpu": sh("bash", "-c", "lscpu | grep 'Model name' | head -1"), "mem_total": sh("bash", "-c", "grep MemTotal /proc/meminfo"),
                 "gpu": sh("bash", "-c", "rocm-smi --showproductname --showmeminfo vram 2>/dev/null | grep -E 'Card Series|VRAM Total Memory' | head -3")},
    "rust_daemon": {"docketd_binary": str(Path("../../app/target/debug/docketd").resolve()), "built": sh("bash", "-c", "stat -c %y ../../app/target/debug/docketd")},
}
Path(sys.argv[1]).write_text(json.dumps(out, indent=1, default=str))
print("manifest written", sys.argv[1])
