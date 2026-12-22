"""The Sheet's email script, run in Node with stand-ins for Google's services. Skipped when Node is not installed."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")
def test_apps_script_rules():
    r = subprocess.run(["node", str(Path(__file__).with_name("apps_script_test.js"))], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
