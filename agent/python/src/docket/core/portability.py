"""Where the running Python environment reaches outside this checkout.

Read only. A checkout is portable when its Python environment is its own: the interpreter's prefix is inside it (or is a plain
directory the project controls), the `docket` package it runs is its own source, and no start-up hook imports code from another
checkout. Each way this is not so is reported as a finding with the evidence and the fix. Nothing is changed.
"""
from __future__ import annotations

import re
import site
import sys
from pathlib import Path
from typing import Any, Iterable

_APPEND = re.compile(r"sys\.path\.(?:append|insert)\(\s*(?:\d+\s*,\s*)?['\"]([^'\"]+)['\"]")


def repo_root() -> Path | None:
    """The checkout this source file belongs to (the folder holding `tooling/alpha/ledger.py`), or None for an installed copy."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "tooling" / "alpha" / "ledger.py").is_file():
            return parent
    return None


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _site_dirs() -> list[Path]:
    found: list[str] = []
    try:
        found += site.getsitepackages()
    except Exception:  # noqa: BLE001
        pass
    found += [p for p in sys.path if p.endswith("site-packages")]
    return [Path(p) for p in dict.fromkeys(found) if Path(p).is_dir()]


def couplings(root: Path | None = None, *, prefix: str | Path | None = None, package_file: str | Path | None = None,
              site_dirs: Iterable[Path] | None = None) -> list[dict[str, Any]]:
    """Findings: `{code, level, message, evidence, fix}`. Empty when the environment is self-contained or this is not a checkout."""
    root = root if root is not None else repo_root()
    if root is None:
        return []
    root = Path(root)
    out: list[dict[str, Any]] = []
    prefix = Path(prefix if prefix is not None else sys.prefix)
    try:
        resolved = prefix.resolve()
    except OSError:
        resolved = prefix
    if prefix.is_symlink() and not _inside(resolved, root):
        out.append({"code": "venv_symlink_outside_checkout", "level": "warning",
                    "message": "The Python environment is a link to a folder outside this checkout.",
                    "evidence": f"{prefix} -> {resolved}",
                    "fix": "Create the project's own environment: tooling/launch/make-venv.sh"})
    elif resolved != Path(sys.base_prefix).resolve() and not _inside(resolved, root):
        out.append({"code": "venv_outside_checkout", "level": "info",
                    "message": "The Python environment lives outside this checkout.", "evidence": str(resolved),
                    "fix": "Acceptable for an installed copy; for a checkout use tooling/launch/make-venv.sh"})
    # the docket package itself
    import docket

    package = Path(package_file if package_file is not None else docket.__file__).resolve()
    if not _inside(package, root):
        out.append({"code": "editable_install_outside_checkout", "level": "warning",
                    "message": "The docket package that runs is not this checkout's source (an editable install of another checkout).",
                    "evidence": f"{package} is outside {root}",
                    "fix": "Reinstall from this checkout (pip install -e services/document-worker in the project's own environment) "
                           "or put services/document-worker/src first on PYTHONPATH (the launchers do)"})
    # start-up hooks that import code from elsewhere
    for directory in (site_dirs if site_dirs is not None else _site_dirs()):
        for pth in sorted(Path(directory).glob("*.pth")):
            try:
                text = pth.read_text(errors="replace")
            except OSError:
                continue
            for target in _APPEND.findall(text):
                if target and not _inside(Path(target), root) and "ledger" in text:
                    out.append({"code": "ledger_hook_outside_checkout", "level": "warning",
                                "message": "A start-up hook imports the generation ledger from another checkout.",
                                "evidence": f"{pth}: appends {target} to sys.path and imports ledger",
                                "fix": "Launchers put tooling/alpha first on PYTHONPATH so this checkout's ledger wins; remove the .pth "
                                       "from the environment or build a new one with tooling/launch/make-venv.sh"})
            for line in text.splitlines():
                stripped = line.strip()
                if stripped and not stripped.startswith(("import ", "#")) and Path(stripped).is_absolute() and not _inside(Path(stripped), root):
                    if pth.name.startswith("_editable_impl") or "docket" in pth.name:
                        out.append({"code": "editable_path_outside_checkout", "level": "warning",
                                    "message": "An editable-install file points at source outside this checkout.",
                                    "evidence": f"{pth}: {stripped}",
                                    "fix": "Reinstall from this checkout in the project's own environment"})
    return out


def summary(findings: list[dict[str, Any]]) -> str:
    return "; ".join(f["code"] for f in findings) if findings else "self-contained"
