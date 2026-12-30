"""Mistakes in workflow files only show up when they run on GitHub, so check them here."""
import subprocess
from pathlib import Path

import pytest
import yaml

FILES = sorted((Path(__file__).parent.parent / ".github/workflows").glob("*.yml"))
FLOWS = {f.name: yaml.safe_load(f.read_text()) for f in FILES}
STEPS = [(name, s["run"]) for name, w in FLOWS.items() for j in w["jobs"].values() for s in j["steps"] if "run" in s]


@pytest.mark.parametrize("name,script", STEPS)
def test_every_script_is_complete_shell(name, script):
    """An unquoted ' #' in YAML starts a comment and silently cuts the command short."""
    r = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
    assert r.returncode == 0, f"{name}: {script!r}: {r.stderr}"


@pytest.mark.parametrize("name", [n for n, w in FLOWS.items() if "issues" in (w.get("on") or w.get(True))])
def test_issue_workflows_queue_only_when_the_job_runs(name):
    """GitHub keeps one waiting run per queue and cancels the rest. Queued at workflow level, a
    run that would only be skipped (one starts per label added) could cancel a real one."""
    w = FLOWS[name]
    assert "concurrency" not in w
    assert w["jobs"]["log"]["concurrency"] == {"group": "data-writes", "cancel-in-progress": False}
