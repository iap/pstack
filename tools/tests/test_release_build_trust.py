"""Structural guard for the release build-action tool boundary.

The release zip excludes ``tools/`` and ``.github/``, so the build action must
not consume the tagged tree's copies of ``tools/validate.py``,
``tools/scanner_gate.py`` or ``tools/check_dual_lock.py``. The release workflow
must restore the trusted action and its gate tools from ``origin/master`` before
the build step, while leaving the tagged package payload untouched. The model
panel is the one baseline restored from the verified tag instead: validate.py
Stage-D compares it against the tagged ``config/models.json``, so the pair must
stay on the same revision.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
RELEASE = ROOT / ".github" / "workflows" / "release.yml"
BUILD_ACTION = ROOT / ".github" / "actions" / "build-package" / "action.yml"
BUILD_STEP = "Build package"
PAYLOAD_PATHS = ("plugin.json", "README.md", "LICENSE", "skills", "config", "assets")


def _steps():
    data = yaml.safe_load(RELEASE.read_text(encoding="utf-8"))
    job = next(iter(data["jobs"].values()))
    return job["steps"]


def _restore_script(steps, build_idx):
    restores = [
        step["run"]
        for step in steps[:build_idx]
        if "git checkout origin/master" in step.get("run", "")
        and "tools" in step["run"]
    ]
    assert restores, (
        "release.yml must restore the build action's tools/ from origin/master "
        "before the build step"
    )
    return restores[-1]


def test_release_source_rejects_symlinks():
    steps = _steps()
    script = next(
        step["run"]
        for step in steps
        if step.get("name") == "Reject symlinks in the packaged surface"
    )
    assert "find plugin.json skills config README.md LICENSE NOTICE.md -type l" in script
    assert "::error::release source contains symlinks" in script
    assert "exit 1" in script


def test_release_build_action_and_tools_come_from_master():
    action = BUILD_ACTION.read_text(encoding="utf-8")
    tool_paths = sorted(set(re.findall(r"\btools/[\w./-]+", action)))
    assert {
        "tools/validate.py",
        "tools/scanner_gate.py",
        "tools/check_dual_lock.py",
    } <= set(tool_paths), f"unexpected build-action tool references: {tool_paths}"

    steps = _steps()
    build_idx = next(
        i
        for i, step in enumerate(steps)
        if step.get("uses") == "./.github/actions/build-package"
    )
    assert steps[build_idx].get("name") == BUILD_STEP

    restore = _restore_script(steps, build_idx)
    lines = restore.splitlines()
    master_idx = next(
        i for i, line in enumerate(lines) if "git checkout origin/master" in line
    )
    master_paths = lines[master_idx].split("--", 1)[1].split()
    assert set(master_paths) == {".github/actions/build-package", "tools"}, (
        "the master-side restore must name exactly the build action and tools/; "
        "an added path such as '.' would overwrite the tagged payload"
    )
    assert not any(path in master_paths for path in PAYLOAD_PATHS), (
        "the master-side restore must not overwrite the tagged package payload"
    )
    panel_idx = next(
        (
            i
            for i, line in enumerate(lines)
            if "PEELED_SHA" in line and "tools/assets/model-panel.json" in line
        ),
        None,
    )
    assert panel_idx is not None and panel_idx > master_idx, (
        "the model panel baseline must be restored from the verified tag after "
        "the master-side restore"
    )