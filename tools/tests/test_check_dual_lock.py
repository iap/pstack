import json

import check_dual_lock  # noqa: E402

check = check_dual_lock.check


def _write(root, bun_cmd, scoped):
    scripts = root / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    (scripts / "package.json").write_text(
        json.dumps(
            {
                "dependencies": {"commander": "15.0.0"},
                "devDependencies": {"typescript": "latest"},
            }
            if not scoped
            else {"dependencies": {"@scope/pkg": "1.2.3"}},
            indent=2,
        ),
        encoding="utf-8",
    )
    (scripts / "bun.lock").write_text(
        f'"commander": ["commander@{bun_cmd}", "", "typescript": ["typescript@latest", ""],'
        if not scoped
        else '"@scope/pkg": ["@scope/pkg@1.2.3", ""],',
        encoding="utf-8",
    )


def test_discover_roots_finds_every_skill_tree(tmp_path):
    for skill in ("poteto-mode", "statechart"):
        _write(tmp_path / "skills" / skill, "15.0.0", scoped=False)
    (tmp_path / "skills" / "no-lock" / "scripts").mkdir(parents=True)
    (tmp_path / "skills" / "no-lock" / "scripts" / "package.json").write_text("{}", encoding="utf-8")
    roots = check_dual_lock.discover_roots(tmp_path)
    # A missing lockfile must stay visible (and fail in check()), not vanish.
    assert [r.name for r in roots] == ["no-lock", "poteto-mode", "statechart"]
    assert check(tmp_path / "skills" / "no-lock")[0] == 2


def test_bun_lock_matches_package_json(tmp_path):
    # package.json declares a direct dep; bun.lock records it.
    _write(tmp_path, "15.0.0", scoped=False)
    code, problems = check(tmp_path)
    assert code == 0
    assert problems == []


def test_bun_lock_version_mismatch(tmp_path):
    _write(tmp_path, "15.0.0", scoped=False)
    # Force a version mismatch by rewriting bun.lock.
    (tmp_path / "scripts" / "bun.lock").write_text(
        '"commander": ["commander@14.0.0", ""],"typescript": ["typescript@latest", ""],',
        encoding="utf-8",
    )
    code, problems = check(tmp_path)
    assert code == 1
    assert any("commander" in line for line in problems)


def test_dual_lock_scoped_package(tmp_path):
    _write(tmp_path, "1.2.3", scoped=True)
    code, problems = check(tmp_path)
    assert code == 0
    assert problems == []


def test_malformed_package_json_is_unreadable_input(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "package.json").write_text("[]", encoding="utf-8")
    (scripts / "bun.lock").write_text("", encoding="utf-8")

    code, problems = check(tmp_path)

    assert code == 2
    assert any("unreadable input" in line for line in problems)


def test_malformed_dependency_section_is_unreadable_input(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "package.json").write_text(
        json.dumps({"dependencies": ["not", "a", "mapping"]}), encoding="utf-8"
    )
    (scripts / "bun.lock").write_text("", encoding="utf-8")

    code, problems = check(tmp_path)

    assert code == 2
    assert any("dependencies must be a JSON object" in line for line in problems)


def test_non_string_dependency_version_is_unreadable_input(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "package.json").write_text(
        json.dumps({"dependencies": {"commander": 15}}), encoding="utf-8"
    )
    (scripts / "bun.lock").write_text("", encoding="utf-8")

    code, problems = check(tmp_path)

    assert code == 2
    assert any("string versions" in line for line in problems)
