"""qual100 candidate freeze: apply the candidate settings through DOCKET_* environment overrides and verify them.

  candidate.py dump              # print the effective Settings (all fields) as JSON
  candidate.py verify            # exit 1 if the effective Settings deviate from candidate.json (or any other field
                                 # differs from the code default, which would indicate a stray override); prints the
                                 # candidate.json content hash, the git commit and the backend/src cleanliness
  candidate.py record            # print the run record (candidate hash, git commit, backend/src status) as JSON
  candidate.py run -- CMD ...    # run CMD with the candidate environment applied, after verifying it
Arms: 'adaptive' (the candidate: adaptive thinking policy ON) and 'think_on' (identical except adaptive_thinking_enabled
false; used only for the paired comparison). Production defaults in docket.core.config are not changed; nothing here
writes to any library.
"""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

CANDIDATE_FILE = Path(__file__).resolve().parent / "candidate.json"
CANDIDATE = json.loads(CANDIDATE_FILE.read_text())
REPO = Path(__file__).resolve().parent.parent.parent
IGNORE = {"data_dir"}  # scratch location differs per run


def candidate_hash():
    """sha256 of the canonical JSON content of candidate.json (key order and whitespace independent)."""
    return hashlib.sha256(json.dumps(CANDIDATE, sort_keys=True).encode()).hexdigest()


def apply_env(env=None):
    env = os.environ if env is None else env
    env.update(CANDIDATE["env"])
    return env


def effective():
    from docket.core.config import Settings
    return Settings().model_dump(mode="json")


def code_defaults():
    from docket.core.config import Settings
    out = {}
    for name, field in Settings.model_fields.items():
        if not field.is_required() and field.default_factory is None:
            out[name] = field.default
    return out


def verify(settings=None):
    """Return a list of deviation strings (empty list = candidate holds)."""
    settings = settings if settings is not None else effective()
    problems = []
    for key, want in CANDIDATE["settings"].items():
        if settings.get(key) != want:
            problems.append(f"{key}: effective {settings.get(key)!r} != candidate {want!r}")
    for key in ("coverage_guard_enabled", "claim_verification_shadow", "claim_verification_semantic"):
        if settings.get(key) is not False:
            problems.append(f"{key} must be OFF")
    for key, default in code_defaults().items():
        if key in CANDIDATE["settings"] or key in IGNORE:
            continue
        value = settings.get(key)
        if hasattr(default, "value"):
            default = default.value
        if isinstance(default, Path):
            default = str(default)
        if value != default:
            problems.append(f"{key}: effective {value!r} differs from code default {default!r} (stray override?)")
    return problems


def arm_overrides(arm):
    """Init-kwargs (applied over the environment) that define an arm."""
    return dict(CANDIDATE["arms"][arm])


def _git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=False).stdout.strip()


def run_record():
    """Provenance for a run record: candidate hash, git commit, and whether backend/src is clean."""
    dirty = _git("status", "--porcelain", "--", "backend/src")
    return {"candidate_sha256": candidate_hash(), "git_commit": _git("rev-parse", "HEAD"), "git_branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
            "backend_src_clean": not dirty, "backend_src_status": dirty.splitlines()}


def require_clean_backend():
    rec = run_record()
    if not rec["backend_src_clean"]:
        sys.exit("refusing to run: backend/src has uncommitted changes:\n  " + "\n  ".join(rec["backend_src_status"]))
    return rec


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "verify"
    if cmd == "run":
        env = apply_env(dict(os.environ))
        probe = subprocess.run([sys.executable, __file__, "verify"], env=env, check=False)
        if probe.returncode:
            sys.exit(probe.returncode)
        sys.exit(subprocess.run(sys.argv[sys.argv.index("--") + 1:], env=env, check=False).returncode)
    apply_env()
    if cmd == "dump":
        print(json.dumps(effective(), indent=1, default=str))
    elif cmd == "record":
        print(json.dumps(run_record(), indent=1))
    elif cmd == "verify":
        bad = verify()
        rec = run_record()
        print("candidate.json sha256", rec["candidate_sha256"], "| git", rec["git_commit"][:10], rec["git_branch"],
              "| backend/src", "clean" if rec["backend_src_clean"] else "DIRTY")
        print("candidate OK" if not bad else "\n".join(["DEVIATIONS:"] + bad))
        sys.exit(1 if bad else 0)
