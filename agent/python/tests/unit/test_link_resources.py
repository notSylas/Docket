import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[4]


def test_link_resources_has_no_default_location(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "DOCKET_RESOURCE_ROOT"}
    done = subprocess.run([str(ROOT / "scripts" / "link-resources.sh")], capture_output=True, text=True, env=env)
    assert done.returncode == 2 and "DOCKET_RESOURCE_ROOT" in done.stderr


def test_no_script_names_another_checkout_as_a_default():
    for path in (ROOT / "scripts" / "link-resources.sh", ROOT / "scripts" / "launch" / "make-venv.sh"):
        text = path.read_text()
        assert "/Local_Agent" not in text.replace("DOCKET_RESOURCE_ROOT", ""), path
