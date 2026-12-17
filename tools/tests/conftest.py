"""Make tools/ importable for the test suite (tools/ is not a package)."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def pytest_configure(config):
    """Isolate concurrent sessions that share the repo's default basetemp.

    ``addopts`` pins ``--basetemp=.pytest-tmp`` for hermetic cleanup, but two
    pytest sessions in the same checkout then race on the same directory
    (FileExistsError at setup, or a test's tmp_path vanishing mid-run). An
    explicit ``--basetemp`` from the caller is respected; the addopts default
    gets a per-process suffix.
    """
    base = config.option.basetemp
    if base is None:
        return
    default = ROOT / ".pytest-tmp"
    try:
        is_default = Path(base).resolve() == default.resolve()
    except OSError:
        is_default = False
    if is_default:
        config.option.basetemp = str(default / f"session-{os.getpid()}")

