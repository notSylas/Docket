"""E7 candidate freeze: apply the candidate settings through DOCKET_* environment overrides and verify them.

  candidate.py dump              # print the effective Settings (all fields) as JSON
  candidate.py verify            # exit 1 if the effective Settings deviate from candidate.json (or any other field
                                 # differs from the code default, which would indicate a stray override)
  candidate.py run -- CMD ...    # run CMD with the candidate environment applied, after verifying it
Production defaults in docket.core.config are not changed; nothing here writes to any library.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

# E7_CANDIDATE_FILE selects another frozen candidate (e.g. candidate_recovery.json); unset = the historical candidate.json.
CANDIDATE = json.loads((Path(os.environ.get("E7_CANDIDATE_FILE") or Path(__file__).parent / "candidate.json")).read_text())
IGNORE = {"data_dir"}  # scratch location differs per run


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
    elif cmd == "verify":
        bad = verify()
        print("candidate OK" if not bad else "\n".join(["DEVIATIONS:"] + bad))
        sys.exit(1 if bad else 0)
