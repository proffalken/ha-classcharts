"""The release workflow must do nothing when there is no new version to tag."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest
import yaml

WORKFLOW = Path(__file__).parent.parent / ".github" / "workflows" / "release.yml"
GATE = "steps.release_tag.outputs.new_tag"


@pytest.fixture
def tag_job() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["tag"]


def run_gate(tag_job: dict, tmp_path: Path, computed_tag: str, released: bool):
    """Run the gate step in a repo tagged v1.2.5, with a stand-in for gh."""
    step = next((s for s in tag_job["steps"] if s.get("id") == "release_tag"), None)
    assert step is not None, "release.yml has no release_tag step"

    fake_gh = tmp_path / "bin" / "gh"
    fake_gh.parent.mkdir()
    fake_gh.write_text(
        f'#!/bin/sh\n[ "$*" = "release view v1.2.5" ] && exit {0 if released else 1}\nexit 2\n'
    )
    fake_gh.chmod(0o755)

    expressions = {
        "${{ steps.compute_tag.outputs.new_tag }}": computed_tag,
        "${{ secrets.GITHUB_TOKEN }}": "token",
    }
    output = tmp_path / "output"
    env = {
        **os.environ,
        "PATH": f"{fake_gh.parent}{os.pathsep}{os.environ['PATH']}",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GITHUB_OUTPUT": str(output),
        **{name: expressions[value] for name, value in step["env"].items()},
    }

    for args in (
        ["init", "-q"],
        [
            "-c", "user.name=test", "-c", "user.email=test@example.com",
            "commit", "-q", "--allow-empty", "-m", "initial",
        ],
        ["tag", "v1.2.5"],
    ):
        subprocess.run(["git", *args], cwd=tmp_path, env=env, check=True, capture_output=True)

    result = subprocess.run(
        ["bash", "-e", "-c", step["run"]], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    return result, output.read_text() if output.exists() else ""


@pytest.mark.parametrize(
    ("computed_tag", "expected_output"),
    [
        ("v1.2.6", "new_tag=v1.2.6\n"),
        # github-tag-action returns the existing tag for "#none"
        ("v1.2.5", "new_tag=\n"),
        ("", "new_tag=\n"),
    ],
)
def test_only_an_unused_tag_is_released(tag_job, tmp_path, computed_tag, expected_output):
    result, output = run_gate(tag_job, tmp_path, computed_tag, released=True)
    assert result.returncode == 0, result.stderr
    assert output == expected_output


def test_a_tag_without_a_release_fails_the_run(tag_job, tmp_path):
    result, output = run_gate(tag_job, tmp_path, "v1.2.5", released=False)
    assert result.returncode != 0
    assert "::error::" in result.stdout
    assert output == ""


def test_release_steps_depend_on_the_gate(tag_job):
    assert tag_job["outputs"]["new_tag"] == f"${{{{ {GATE} }}}}"

    names = [s.get("name") for s in tag_job["steps"]]
    for name in (
        "Sync manifest.json and pyproject.toml version",
        "Commit version bump",
        "Create and push tag",
    ):
        assert tag_job["steps"][names.index(name)]["if"] == f"{GATE} != ''"
