"""Regression tests for pytest basetemp session isolation (tools/tests/conftest.py)."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]


def _load_conftest():
    spec = importlib.util.spec_from_file_location(
        "eval_conftest", ROOT / "tools" / "tests" / "conftest.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


conftest = _load_conftest()


def _config(basetemp: Path, args=()):
    return SimpleNamespace(
        option=SimpleNamespace(basetemp=str(basetemp)),
        invocation_params=SimpleNamespace(args=tuple(args)),
    )


def test_default_basetemp_gets_a_session_child_and_the_parent_is_created(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    # Fresh checkout: .pytest-tmp is gitignored and absent.
    default = tmp_path / ".pytest-tmp"
    config = _config(default)

    conftest.pytest_configure(config)

    assert Path(config.option.basetemp) == default / f"session-{os.getpid()}"
    assert default.is_dir()


def test_explicit_basetemp_is_respected(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    for args in (("--basetemp", str(tmp_path)), (f"--basetemp={tmp_path}",)):
        config = _config(tmp_path / ".pytest-tmp", args=args)
        conftest.pytest_configure(config)
        assert config.option.basetemp == str(tmp_path / ".pytest-tmp")

    monkeypatch.setenv("PYTEST_ADDOPTS", f"--basetemp={tmp_path}")
    config = _config(tmp_path / ".pytest-tmp")
    conftest.pytest_configure(config)
    assert config.option.basetemp == str(tmp_path / ".pytest-tmp")


def test_explicit_basetemp_from_an_argfile_is_respected(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    argfile = tmp_path / "args.txt"
    argfile.write_text(f"--basetemp={tmp_path}\n", encoding="utf-8")
    config = _config(tmp_path / ".pytest-tmp", args=(f"@{argfile}",))

    conftest.pytest_configure(config)

    assert config.option.basetemp == str(tmp_path / ".pytest-tmp")


def test_other_basetemps_are_left_alone(tmp_path):
    other = tmp_path / "custom"
    config = _config(other)

    conftest.pytest_configure(config)

    assert config.option.basetemp == str(other)


def test_stale_session_dirs_are_pruned_and_fresh_ones_kept(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    root = tmp_path / ".pytest-tmp"
    stale = root / "session-1"
    fresh = root / "session-2"
    stale.mkdir(parents=True)
    fresh.mkdir()
    old = conftest.time.time() - conftest._SESSION_MAX_AGE_S - 60
    os.utime(stale, (old, old))

    conftest.pytest_configure(_config(root))

    assert not stale.exists()
    assert fresh.exists()
