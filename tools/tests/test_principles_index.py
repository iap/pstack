"""Regression tests for the principles index drift check.

The block is generated from PRINCIPLE_GROUPS, so checking its own slugs
against it can never report; drift must be judged in the other direction - a
principle leaf on disk that no group lists.
"""

import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "principles_index", Path(__file__).resolve().parents[1] / "principles_index.py"
)
assert SPEC and SPEC.loader
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

LEAF = "---\ndescription: Apply when something happens.\n---\n# A principle\n"


def _seed(skills_dir: Path) -> None:
    for _group, slugs in mod.PRINCIPLE_GROUPS:
        for slug in slugs:
            leaf = skills_dir / slug
            leaf.mkdir()
            (leaf / "SKILL.md").write_text(LEAF, encoding="utf-8")


def test_unlisted_leaf_is_reported(tmp_path):
    _seed(tmp_path)
    extra = tmp_path / "principle-zzz-unlisted"
    extra.mkdir()
    (extra / "SKILL.md").write_text(LEAF, encoding="utf-8")
    _block, drift = mod.build_principles_index(tmp_path)
    assert "unlisted principle leaf: principle-zzz-unlisted" in drift


def test_fully_listed_tree_has_no_drift(tmp_path):
    _seed(tmp_path)
    _block, drift = mod.build_principles_index(tmp_path)
    assert drift == []
