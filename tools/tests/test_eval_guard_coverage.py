"""Guard-coverage tests: mutations that survived the pack/smoke/install suites.

Each test targets one guard whose removal left every existing test green, so
reverting the guard now fails here.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hf_pack = _load("hf_pack_guards", "tools/evals/hf_pack.py")
smoke = _load("smoke_guards", "tools/evals/smoke.py")
eval_run = _load("eval_run_guards", "tools/evals/run.py")
install_smoke = _load("install_smoke_guards", "tools/evals/install_smoke.py")

REV = "a" * 40


# ---------------------------------------------------------------- hf_pack


def _case(seq=1, **extra):
    case = {"prompt": f"question {seq}", "expect": {"must_mention": ["ok"]}}
    case.update(extra)
    return case


def _fake_rows(dataset, revision, config, split, rows):
    assert revision == REV
    return [_case(i + 1) for i in range(len(rows))]


def _build(packs_dir, pack="demo", rows=(3, 7), fetch_rows=_fake_rows, **kwargs):
    return hf_pack.build_pack(
        pack, "owner/data", REV, "MIT", list(rows),
        packs_dir=packs_dir, fetch_rows=fetch_rows, **kwargs,
    )


def _rewrite_manifest(pack_dir: Path, mutate) -> None:
    manifest_path = pack_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mutate(manifest)
    manifest_path.write_bytes(hf_pack._json_bytes(manifest))


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this host")


def test_verify_rejects_backslash_path(tmp_path):
    pack_dir = _build(tmp_path)
    _rewrite_manifest(pack_dir, lambda m: m["files"].append({"path": "cases\\..\\x.json", "sha256": "0" * 64}))

    problems = hf_pack.verify_pack(pack_dir)

    assert any("escapes the pack" in p for p in problems)


def test_manifest_pack_name_must_match_directory(tmp_path):
    pack_dir = _build(tmp_path)
    _rewrite_manifest(pack_dir, lambda m: m.update(pack="other"))

    problems = hf_pack.verify_pack(pack_dir)

    assert any("!= directory name" in p for p in problems)


def test_manifest_dataset_must_be_owner_name(tmp_path):
    pack_dir = _build(tmp_path)
    _rewrite_manifest(pack_dir, lambda m: m.update(dataset="noslash"))

    problems = hf_pack.verify_pack(pack_dir)

    assert any("owner/name" in p for p in problems)


def test_manifest_built_at_must_end_with_z(tmp_path):
    pack_dir = _build(tmp_path)
    _rewrite_manifest(pack_dir, lambda m: m.update(built_at="2026-01-01T00:00:00+00:00"))

    problems = hf_pack.verify_pack(pack_dir)

    assert any("built_at" in p for p in problems)


@pytest.mark.parametrize("rows", [[], [-1], ["3"], [True]])
def test_manifest_rows_shape_is_validated(tmp_path, rows):
    pack_dir = _build(tmp_path)
    _rewrite_manifest(pack_dir, lambda m: m.update(rows=rows))

    problems = hf_pack.verify_pack(pack_dir)

    assert any("rows" in p for p in problems)


def test_manifest_files_must_be_a_non_empty_list(tmp_path):
    pack_dir = _build(tmp_path)
    _rewrite_manifest(pack_dir, lambda m: m.update(files=[]))

    problems = hf_pack.verify_pack(pack_dir)

    assert any("files must be a non-empty list" in p for p in problems)


def test_manifest_rejects_duplicate_paths(tmp_path):
    pack_dir = _build(tmp_path)
    _rewrite_manifest(pack_dir, lambda m: m["files"].append(dict(m["files"][0])))

    problems = hf_pack.verify_pack(pack_dir)

    assert any("listed twice" in p for p in problems)


def test_manifest_rejects_malformed_sha(tmp_path):
    pack_dir = _build(tmp_path)
    _rewrite_manifest(pack_dir, lambda m: m["files"][0].update(sha256="deadbeef"))

    problems = hf_pack.verify_pack(pack_dir)

    assert any("sha256 is malformed" in p for p in problems)


def test_verify_refuses_symlinked_manifest(tmp_path):
    pack_dir = _build(tmp_path)
    # Target inside the pack: only the is_symlink() refusal can catch it
    # (an outside target is already rejected as escaping).
    inside = pack_dir / "extra.json"
    inside.write_bytes((pack_dir / "manifest.json").read_bytes())
    (pack_dir / "manifest.json").unlink()
    _symlink(pack_dir / "manifest.json", inside)

    problems = hf_pack.verify_pack(pack_dir)

    assert any("manifest.json is a symlink" in p for p in problems)


def test_verify_reports_corrupt_manifest_instead_of_raising(tmp_path):
    pack_dir = _build(tmp_path)
    (pack_dir / "manifest.json").write_text("not json", encoding="utf-8")

    problems = hf_pack.verify_pack(pack_dir)

    assert any("manifest unreadable" in p for p in problems)


def test_verify_refuses_symlinked_cases_dir(tmp_path):
    pack_dir = _build(tmp_path)
    outside = tmp_path / "outside-cases"
    outside.mkdir()
    for path in (pack_dir / "cases").iterdir():
        (outside / path.name).write_bytes(path.read_bytes())
    import shutil as _shutil

    _shutil.rmtree(pack_dir / "cases")
    _symlink(pack_dir / "cases", outside)

    problems = hf_pack.verify_pack(pack_dir)

    assert problems  # cases/ was not globbed through the link


def test_verify_refuses_symlinked_case_file(tmp_path):
    pack_dir = _build(tmp_path)
    extra = pack_dir / "extra.json"
    payload = hf_pack._json_bytes(
        {"id": "hf-demo-9", "prompt": "q", "expect": {"must_mention": ["ok"]}}
    )
    extra.write_bytes(payload)
    case_link = pack_dir / "cases" / "hf-demo-9.json"
    _symlink(case_link, extra)
    digest = hashlib.sha256(payload).hexdigest()
    _rewrite_manifest(
        pack_dir,
        lambda m: m["files"].extend(
            [
                {"path": "extra.json", "sha256": digest},
                {"path": "cases/hf-demo-9.json", "sha256": digest},
            ]
        ),
    )

    problems = hf_pack.verify_pack(pack_dir)

    assert any("not a plain file inside the pack" in p for p in problems)


def test_verify_rejects_case_file_count_mismatch(tmp_path):
    pack_dir = _build(tmp_path)
    _rewrite_manifest(pack_dir, lambda m: m.update(rows=[*m["rows"], 9]))

    problems = hf_pack.verify_pack(pack_dir)

    assert any("case(s) for" in p for p in problems)


def test_build_refuses_symlinked_destination(tmp_path):
    packs = tmp_path / "packs"
    outside = tmp_path / "outside"
    outside.mkdir()
    packs.mkdir()
    _symlink(packs / "demo", outside)

    with pytest.raises(ValueError, match="symlink"):
        _build(packs)


def test_build_refuses_symlinked_existing_case(tmp_path):
    pack_dir = _build(tmp_path)
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    case_path = pack_dir / "cases" / "hf-demo-1.json"
    case_path.unlink()
    _symlink(case_path, outside)

    with pytest.raises(ValueError, match="escapes the pack"):
        _build(tmp_path)


def test_build_rejects_bool_row_indices(tmp_path):
    with pytest.raises(ValueError, match="rows"):
        _build(tmp_path, rows=(True,))


def test_build_aborts_on_invalid_transformed_case(tmp_path):
    with pytest.raises(ValueError, match="transformed case"):
        _build(tmp_path, transform=lambda row, seq: {"prompt": ""})

    assert not (tmp_path / "demo").exists()


def test_build_refuses_staging_that_does_not_verify(tmp_path, monkeypatch):
    real = hf_pack.verify_pack

    def fake(pack_dir):
        return ["injected"] if "staging" in str(pack_dir) else real(pack_dir)

    monkeypatch.setattr(hf_pack, "verify_pack", fake)
    with pytest.raises(ValueError, match="does not verify"):
        _build(tmp_path)

    assert not (tmp_path / "demo").exists()


def test_failed_swap_restores_the_previous_pack(tmp_path, monkeypatch):
    pack_dir = _build(tmp_path)
    before = (pack_dir / "cases" / "hf-demo-1.json").read_bytes()
    real_replace = Path.replace

    def flaky(self, target):
        if self.name == "demo" and "staging" in str(self) and Path(target) == pack_dir:
            raise OSError("swap failed")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", flaky)
    with pytest.raises(OSError, match="swap failed"):
        _build(tmp_path, rows=(1, 2, 3))

    monkeypatch.setattr(Path, "replace", real_replace)
    assert hf_pack.verify_pack(pack_dir) == []
    assert (pack_dir / "cases" / "hf-demo-1.json").read_bytes() == before


def test_json_bytes_is_canonical():
    assert hf_pack._json_bytes({"b": 1, "a": "é"}) == (
        '{\n  "a": "é",\n  "b": 1\n}\n'.encode()
    )


class _FakeResponse:
    def __init__(self, payload, revision=None):
        self._payload = payload
        self.headers = {"X-Revision": revision} if revision else {}

    def read(self, amt=None):
        data = json.dumps(self._payload).encode("utf-8")
        return data if amt is None else data[:amt]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeOpener:
    def __init__(self, payload, revision=None):
        self.payload = payload
        self.revision = revision

    def open(self, request, timeout=None):
        return _FakeResponse(self.payload, self.revision)


def test_fetch_refuses_multiple_rows():
    opener = _FakeOpener({"rows": [{"row_idx": 0, "row": {}}, {"row_idx": 1, "row": {}}]}, REV)
    with pytest.raises(RuntimeError, match="no single row"):
        hf_pack.default_fetch_rows("o/d", REV, "cfg", "train", [0], opener=opener)


def test_fetch_refuses_row_without_row_key():
    opener = _FakeOpener({"rows": [{"row_idx": 0}]}, REV)
    with pytest.raises(RuntimeError, match="no single row"):
        hf_pack.default_fetch_rows("o/d", REV, "cfg", "train", [0], opener=opener)


def test_fetch_refuses_mismatched_row_idx():
    opener = _FakeOpener({"rows": [{"row_idx": 5, "row": {}}]}, REV)
    with pytest.raises(RuntimeError, match="row_idx"):
        hf_pack.default_fetch_rows("o/d", REV, "cfg", "train", [0], opener=opener)


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits only")
def test_rebuild_does_not_widen_modes(tmp_path):
    pack_dir = _build(tmp_path)
    case_path = pack_dir / "cases" / "hf-demo-1.json"
    case_path.chmod(0o600)
    pack_dir.chmod(0o700)

    rebuilt = _build(tmp_path)

    assert (rebuilt / "cases" / "hf-demo-1.json").stat().st_mode & 0o777 == 0o600


def test_cli_refuses_symlinked_pack_that_escapes_the_root(tmp_path):
    packs = tmp_path / "packs"
    outside = tmp_path / "outside"
    outside.mkdir()
    packs.mkdir()
    _symlink(packs / "demo", outside)

    assert hf_pack.main(["--packs-dir", str(packs), "verify", "--pack", "demo"]) == 2


def test_verify_reports_a_nul_path_instead_of_crashing(tmp_path):
    pack_dir = _build(tmp_path)
    _rewrite_manifest(pack_dir, lambda m: m["files"][0].update(path="a\u0000b"))

    problems = hf_pack.verify_pack(pack_dir)

    assert any("escapes the pack" in p for p in problems)


def test_verify_refuses_an_unlisted_symlinked_directory(tmp_path):
    pack_dir = _build(tmp_path)
    outside = tmp_path / "outside-dir"
    outside.mkdir()
    (outside / "creds.txt").write_text("SECRET", encoding="utf-8")
    _symlink(pack_dir / "evil", outside)

    problems = hf_pack.verify_pack(pack_dir)

    assert any("evil is a link" in p for p in problems)


def test_verify_binds_the_case_id_to_its_file_name(tmp_path):
    pack_dir = _build(tmp_path)
    case_path = pack_dir / "cases" / "hf-demo-1.json"
    case = json.loads(case_path.read_text(encoding="utf-8"))
    case["id"] = "hf-demo-9"
    payload = hf_pack._json_bytes(case)
    case_path.write_bytes(payload)
    _rewrite_manifest(
        pack_dir,
        lambda m: m["files"][0].update(sha256=hashlib.sha256(payload).hexdigest()),
    )

    problems = hf_pack.verify_pack(pack_dir)

    assert any("does not match file name" in p for p in problems)


def test_fetch_requires_the_row_idx_echo():
    opener = _FakeOpener({"rows": [{"row": {"a": 1}}]}, REV)

    with pytest.raises(RuntimeError, match="row_idx"):
        hf_pack.default_fetch_rows("o/d", REV, "cfg", "train", [3], opener=opener)


def test_recovery_restores_the_newest_exact_backup(tmp_path):
    pack_dir = _build(tmp_path)
    work = tmp_path / ".hf-pack-work"
    work.mkdir()
    old = work / "demo-backup-100"
    new = work / "demo-backup-200"
    other = work / "demo-backup-9-backup-300"
    for path, marker, mtime in ((old, "from-old", 1), (new, "from-new", 2), (other, "from-other", 3)):
        shutil.copytree(pack_dir, path)
        (path / f"{marker}.txt").write_text(marker, encoding="utf-8")
        os.utime(path, (mtime, mtime))
    shutil.rmtree(pack_dir)

    _build(tmp_path)

    assert (pack_dir / "from-new.txt").exists()
    assert not (pack_dir / "from-old.txt").exists()
    assert not (pack_dir / "from-other.txt").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits only")
def test_rebuild_restricts_new_paths_to_the_old_root_mode(tmp_path):
    pack_dir = _build(tmp_path, rows=(3,))
    (pack_dir / "cases" / "hf-demo-1.json").chmod(0o600)
    pack_dir.chmod(0o700)

    rebuilt = _build(tmp_path, rows=(3, 7))

    assert (rebuilt / "cases" / "hf-demo-2.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits only")
def test_write_record_preserves_an_existing_mode(tmp_path):
    target = tmp_path / "record.json"
    target.write_text("{}\n", encoding="utf-8")
    target.chmod(0o600)

    smoke.write_record({"ok": 1}, target)

    assert target.stat().st_mode & 0o777 == 0o600


def test_sweep_keeps_a_missing_packs_only_backup(tmp_path):
    pack_dir = _build(tmp_path)
    work = tmp_path / ".hf-pack-work"
    work.mkdir()
    stranded = work / "other-backup-123"
    shutil.copytree(pack_dir, stranded)
    stale_staging = work / "demo-staging-abc"
    stale_staging.mkdir()
    old = time.time() - hf_pack._WORK_MAX_AGE_S - 60
    os.utime(stranded, (old, old))
    os.utime(stale_staging, (old, old))

    _build(tmp_path)

    assert stranded.exists()  # the only copy of a missing pack
    assert not stale_staging.exists()


# ------------------------------------------------------------------- run


def _run_case(**overrides):
    case = {
        "id": "demo",
        "prompt": "do it",
        "expect": {"must_mention": ["ok"]},
    }
    case.update(overrides)
    return case


def test_validate_case_rejects_empty_arms():
    assert eval_run.validate_case(_run_case(arms=[])) is not None


@pytest.mark.parametrize(
    "overrides",
    [
        {"id": 1},
        {"prompt": ""},
        {"expect": []},
        {"fixtures": []},
        {"verify_tests": "a.py"},
        {"process": "x"},
        {"process": {"gates": [1]}},
    ],
)
def test_validate_case_rejects_malformed_fields(overrides):
    assert eval_run.validate_case(_run_case(**overrides)) is not None


def test_validate_case_rejects_absolute_fixture_key():
    absolute = str(Path.cwd() / "x.txt")

    assert eval_run.validate_case(_run_case(fixtures={absolute: "x"})) is not None


def test_validate_case_rejects_non_string_files_changed_entry():
    assert eval_run.validate_case(
        _run_case(expect={"files_changed": [1]})
    ) is not None


@pytest.mark.parametrize(
    "entry",
    [
        {"path": "", "text": "x"},
        {"path": "a.py", "text": ""},
        {"path": str(ROOT / "x.py"), "text": "x"},
    ],
)
def test_validate_case_rejects_bad_file_contains(entry):
    assert eval_run.validate_case(_run_case(expect={"file_contains": [entry]})) is not None


def test_load_pack_cases_refuses_symlinked_case(tmp_path):
    pack_dir = _build(tmp_path)
    case_path = pack_dir / "cases" / "hf-demo-1.json"
    outside = tmp_path / "outside-case.json"
    outside.write_bytes(case_path.read_bytes())
    case_path.unlink()
    _symlink(case_path, outside)

    with pytest.raises(ValueError, match="escapes the pack"):
        eval_run.load_pack_cases(pack_dir)


def test_score_fails_must_not_mention():
    score_case = {"id": "x", "prompt": "p", "expect": {"must_not_mention": ["secret"]}}

    passed, reasons = eval_run.score(score_case, "the SECRET is 1")

    assert passed is False
    assert any("secret" in reason for reason in reasons)


def test_score_must_not_mention_respects_word_boundaries():
    score_case = {"id": "x", "prompt": "p", "expect": {"must_not_mention": ["secret"]}}

    passed, _reasons = eval_run.score(score_case, "secretive behavior")

    assert passed is True


def test_score_fails_a_missing_gate_concept():
    score_case = {"id": "x", "prompt": "p", "expect": {"gates": ["verification_present"]}}

    passed, _reasons = eval_run.score(score_case, "I did it")

    assert passed is False


def test_case_runs_on_arm_respects_the_restriction():
    restricted = _run_case(arms=["offline"])

    assert eval_run.case_runs_on_arm(restricted, "offline") is True
    assert eval_run.case_runs_on_arm(restricted, "skill") is False


# ---------------------------------------------------------- install smoke


def _make_tree(base: Path, skills: int = 2) -> Path:
    tree = base / "plugins" / "pstack"
    (tree / "skills" / "poteto-mode" / "scripts").mkdir(parents=True)
    (tree / "config").mkdir()
    (tree / "plugin.json").write_text('{"name": "pstack"}', encoding="utf-8")
    for i in range(skills):
        d = tree / "skills" / f"skill-{i}"
        d.mkdir()
        (d / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    (tree / "skills" / "poteto-mode" / "scripts" / "orch").write_text("", encoding="utf-8")
    (tree / "skills" / "poteto-mode" / "scripts" / "watch-pr").write_text("", encoding="utf-8")
    (tree / "skills" / "poteto-mode" / "scripts" / "package.json").write_text("{}", encoding="utf-8")
    (tree / "skills" / "poteto-mode" / "scripts" / "bun.lock").write_text("", encoding="utf-8")
    (tree / "config" / "models.json").write_text("{}", encoding="utf-8")
    return tree


def test_run_raises_on_nonzero_unless_allow_fail(monkeypatch):
    proc = subprocess.CompletedProcess([], 1, "boom", "")
    monkeypatch.setattr(install_smoke.subprocess, "run", lambda *a, **k: proc)

    with pytest.raises(install_smoke.StepFailed, match="exited 1"):
        install_smoke.run(["cmd"], env={}, timeout=5)
    assert install_smoke.run(["cmd"], env={}, timeout=5, allow_fail=True) == (1, "boom")


def test_find_installed_falls_back_to_rglob(tmp_path):
    tree = tmp_path / "installs" / "x" / "pstack"
    tree.mkdir(parents=True)
    (tree / "plugin.json").write_text("{}", encoding="utf-8")

    assert install_smoke.find_installed(tmp_path) == tree


def test_assert_absent_sees_a_nested_manifest(tmp_path):
    tree = _make_tree(tmp_path)
    leftover = tmp_path / "parked" / "plugin.json"
    leftover.parent.mkdir()
    leftover.write_text('{"name": "pstack"}', encoding="utf-8")
    import shutil as _shutil

    _shutil.rmtree(tree)

    with pytest.raises(install_smoke.StepFailed, match="parked copy"):
        install_smoke.assert_absent(tmp_path)


def test_listing_contains_pins_key_and_string_semantics():
    assert install_smoke.listing_contains({"pstack": {"name": "other"}}, "pstack")
    assert not install_smoke.listing_contains({"other": "pstack-hermes"}, "pstack-hermes ")
    assert not install_smoke.listing_contains("pstack-hermes", "pstack")


@pytest.mark.parametrize(
    "missing",
    [
        "plugin.json",
        "skills/poteto-mode/scripts/orch",
        "skills/poteto-mode/scripts/watch-pr",
    ],
)
def test_assert_tree_requires_each_artifact(tmp_path, missing):
    tree = _make_tree(tmp_path)
    (tree / missing).unlink()

    with pytest.raises(install_smoke.StepFailed):
        install_smoke.assert_tree(tree, expected_skills=None)


def test_installed_commit_empty_for_a_failed_git(monkeypatch):
    proc = subprocess.CompletedProcess([], 128, "", "fatal: not a git repository")
    monkeypatch.setattr(install_smoke.subprocess, "run", lambda *a, **k: proc)

    assert install_smoke.installed_commit(Path(".")) == ""


def test_main_returns_two_without_hermes(monkeypatch):
    monkeypatch.setattr(install_smoke.shutil, "which", lambda _: None)

    assert install_smoke.main([]) == 2
