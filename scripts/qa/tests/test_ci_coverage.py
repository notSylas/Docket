"""The mandatory workflow runs every shipped component's tests, or says in so many words that it does not."""
import pathlib, re, subprocess, unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
CI = (ROOT / ".github/workflows/ci.yml").read_text()
ROOT_MEMBERS = ("agent/protocol", "agent/daemon", "agent/intelligence/core", "agent/intelligence/knowledge",
                "desktop/legacy")  # covered by --workspace
# Test entry points that are not found from a manifest, with the text that runs each.
COMMANDS = {
    "root Rust workspace": "cargo test --workspace --locked",
    "worker unit tests": "python -m pytest tests/unit",
    "web window tests": "npm --prefix frontend test",
    "generation ledger": "pytest -q scripts/alpha/test_ledger.py",
    "inference gate": "agent/inference/test_gate.py",
    "wheelhouse check": "packaging/test_wheelhouse.py",
    "QA gates, core profile, release settings": "unittest discover -s scripts/qa/tests",
    "release lane refuses to skip": 'DOCKET_QA_REQUIRE: "1"',
}
NOT_COVERED = ("packaging/build-dev-preview.sh", "browser/test_adapter.py",
               "computer-control/visual/test_desk.py", "voice/tools/run_tests.py", "microphones", "real-model")


def separate_workspaces():
    tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files", "*Cargo.toml"], capture_output=True, text=True).stdout.split()
    return [p for p in tracked if p != "Cargo.toml" and not p.startswith(("archive/", "research/"))
            and str(pathlib.Path(p).parent) not in ROOT_MEMBERS]


def uncovered(workflow):
    """What the workflow neither runs nor declares as not covered. Commented-out commands do not count as run."""
    lines = workflow.splitlines()
    run = "\n".join(l for l in lines if not l.lstrip().startswith("#"))
    declared = "\n".join(l for l in lines if "NOT COVERED:" in l)
    missing = [name for name, text in COMMANDS.items() if text not in run]
    missing += [m for m in separate_workspaces()
                if not re.search(rf"cargo test[^\n]*--manifest-path {re.escape(m)}", run)]
    return missing + [n for n in NOT_COVERED if n not in declared]


class Coverage(unittest.TestCase):
    def test_every_component_is_run_or_declared(self):
        self.assertTrue(separate_workspaces())
        self.assertEqual(uncovered(CI), [])

    def test_a_removed_or_commented_out_lane_is_detected(self):
        for text in [*COMMANDS.values(), "--manifest-path voice/runtime/Cargo.toml",
                     "--manifest-path desktop/tauri/Cargo.toml",
                     "--manifest-path computer-control/Cargo.toml"]:
            self.assertTrue(uncovered(CI.replace(text, "true")), text)
        self.assertTrue(uncovered(re.sub(r"(?m)^(\s*)(run: cargo test --locked --manifest-path)", r"\1# \2", CI)))

    def test_a_dropped_declaration_is_detected(self):
        self.assertEqual(uncovered(CI.replace("NOT COVERED: voice", "voice")),
                         ["voice/tools/run_tests.py"])


if __name__ == "__main__":
    unittest.main()
