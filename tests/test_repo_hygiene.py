"""Public-repo hygiene (planner 013): workflow permissions, local CI gate files, synthetic fixtures."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


def test_workflows_are_read_only_and_never_use_pull_request_target():
    assert WORKFLOWS
    for path in WORKFLOWS:
        text = path.read_text(encoding="utf-8")
        assert "pull_request_target" not in text, path.name
        data = yaml.safe_load(text)
        # 049: pages.yml is the one workflow allowed to deploy GitHub Pages (static demo page only).
        top = ({"contents": "read", "pages": "write", "id-token": "write"}
               if path.name == "pages.yml" else {"contents": "read"})
        assert data.get("permissions") == top, path.name
        for name, job in data["jobs"].items():
            # 031 Part D: the one exception, the release-PR job, may open or edit a PR and nothing more.
            allowed = ({"contents": "read", "pull-requests": "write"}
                       if (path.name, name) == ("release-pr.yml", "release-pr") else top)
            assert job.get("permissions", top) == allowed, path.name


def test_release_pr_workflow_is_manual_and_never_merges_or_tags():
    text = (ROOT / ".github" / "workflows" / "release-pr.yml").read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    on = data.get("on", data.get(True))  # YAML 1.1 reads the key `on` as True
    assert list(on) == ["workflow_dispatch"] and on["workflow_dispatch"]["inputs"]["version"]["required"] is True
    script = data["jobs"]["release-pr"]["steps"][1]["run"]
    commands = [line.strip() for line in script.splitlines()]
    assert not any(c.startswith(("gh pr merge", "git tag", "git push")) for c in commands)  # only echoed as advice
    assert "${{ inputs.version }}" not in script  # the input reaches the shell only through an env var
    assert "--base main --head develop" in script and "grep -Eq '^v[0-9]+" in script


def test_local_ci_gate_files_exist():
    for name in ("ci-local.sh", "ci-local.ps1", "pre-push", "install-hooks.ps1"):
        assert (ROOT / "scripts" / name).is_file(), name
    assert "makemigrations --check --dry-run" in (ROOT / "scripts" / "ci-local.sh").read_text(encoding="utf-8")


def test_fixtures_use_synthetic_body_values():
    text = (ROOT / "tests" / "fixtures" / "sample_snapshots.yaml").read_text(encoding="utf-8")
    assert "weight_kg: 70.0" in text and "body_fat_pct: 15.0" in text
