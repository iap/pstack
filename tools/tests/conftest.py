"""Make tools/ importable for the test suite (tools/ is not a package)."""

import os
import shlex
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Session scratch dirs older than this are pruned on the next run.
_SESSION_MAX_AGE_S = 7 * 24 * 3600


def _explicit_basetemp(config) -> bool:
    """True when the caller passed --basetemp (either form, args or env)."""
    tokens = [
        *(config.invocation_params.args or ()),
        *shlex.split(os.environ.get("PYTEST_ADDOPTS", "")),
    ]
    return any(token == "--basetemp" or token.startswith("--basetemp=") for token in tokens)


def _prune_stale_sessions(root: Path) -> None:
    now = time.time()
    for child in root.glob("session-*"):
        try:
            if child.is_dir() and now - child.stat().st_mtime > _SESSION_MAX_AGE_S:
                shutil.rmtree(child, ignore_errors=True)
        except OSError:
            continue


def pytest_configure(config):
    """Isolate concurrent sessions that share the repo's default basetemp.

    ``addopts`` pins ``--basetemp=.pytest-tmp`` for hermetic cleanup, but two
    pytest sessions in the same checkout then race on the same directory
    (FileExistsError at setup, or a test's tmp_path vanishing mid-run). The
    addopts default gets a per-process suffix; a ``--basetemp`` supplied by the
    caller (command line or PYTEST_ADDOPTS) is respected as given.
    """
    base = config.option.basetemp
    if base is None or _explicit_basetemp(config):
        return
    default = Path(base).resolve()
    if default.name != ".pytest-tmp":
        return
    # pytest creates the basetemp itself but not its parents (fresh checkout:
    # .pytest-tmp is gitignored and absent), so create the shared parent first.
    default.mkdir(parents=True, exist_ok=True)
    _prune_stale_sessions(default)
    config.option.basetemp = str(default / f"session-{os.getpid()}")


