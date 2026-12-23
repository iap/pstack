"""check_docs must catch the drift classes the root-layout migration produced.

Each test pins one failure mode: a broken router link, a generated path
mislabelled as hand-written (README.md), a stale `pstack/` subdirectory path,
a pin-declarer list that disagrees with check_pins, and a publish `cp` source
that no longer exists (after-install.md). The final test runs the gate against
this repository so the checked-in docs cannot drift again.
"""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_docs  # noqa: E402


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _router_tree(tmp_path: Path, agents: str) -> Path:
    _write(tmp_path / "CLAUDE.md", "@AGENTS.md\n")
    _write(tmp_path / "AGENTS.md", agents + "[checks](docs/agent/verification.md#checks)\n")
    _write(tmp_path / "docs/agent/README.md", "[checks](./verification.md)\n")
    _write(tmp_path / "docs/agent/verification.md", "# Checks\n")
    return tmp_path


def test_router_links_resolve(tmp_path):
    root = _router_tree(tmp_path, "[layout](docs/agent/layout.md)\n[ext](https://example.com)\n")
    _write(tmp_path / "docs" / "agent" / "layout.md", "# layout\n")
    assert check_docs.check_router_links(root) == []


def test_claude_needs_an_active_import(tmp_path):
    root = _router_tree(tmp_path, "")
    _write(root / "CLAUDE.md", "Read `@AGENTS.md` for details.\n")
    assert any("CLAUDE.md" in item for item in check_docs.check_router_links(root))
    _write(root / "CLAUDE.md", "@AGENTS.md")
    assert check_docs.check_router_links(root) == []


def test_both_routers_must_reach_verification(tmp_path):
    root = _router_tree(tmp_path, "")
    _write(root / "AGENTS.md", "[index](docs/agent/README.md)\n")
    _write(root / "docs/agent/README.md", "verification.md\n")
    problems = check_docs.check_router_links(root)
    for rel in ("AGENTS.md", "docs/agent/README.md"):
        assert f"{rel}: missing link to docs/agent/verification.md" in problems


def test_router_checks_titled_links(tmp_path):
    root = _router_tree(tmp_path, "")
    for title in ('"Local checks"', "'Local checks'", "(Local checks)"):
        _write(
            root / "AGENTS.md",
            f"[checks](docs/agent/verification.md {title}) [bad](gone.md {title})",
        )
        assert check_docs.check_router_links(root) == ["AGENTS.md: broken link target gone.md"]


def test_link_destinations_and_titles_respect_paragraphs(tmp_path):
    root = _router_tree(tmp_path, "")
    _write(root / "AGENTS.md", r"[checks](docs/agent/verification.md (release \(candidate\)))")
    assert check_docs.check_router_links(root) == []
    _write(root / "AGENTS.md", "[checks](docs/agent/verification.md\n\n)")
    assert check_docs.check_router_links(root) == [
        "AGENTS.md: missing link to docs/agent/verification.md"
    ]
    _write(root / "README.md", "[missing](gone(one(two)))")
    assert check_docs.check_readme_links(root) == [
        "README.md: broken link target gone(one(two))"
    ]


def test_router_uses_only_referenced_definitions(tmp_path):
    root = _router_tree(tmp_path, "")
    definitions = "\n\n[Run checks]: <docs/agent/verification.md#checks>\n[unused]: gone.md\n"
    for link in ("[verify][RUN  checks]", "[Run checks][]", "[Run checks]"):
        _write(root / "AGENTS.md", link + definitions)
        assert check_docs.check_router_links(root) == []
    for text in ("", "![image][Run checks]", "[Run checks](CLAUDE.md)"):
        _write(root / "AGENTS.md", text + definitions)
        assert check_docs.check_router_links(root) == [
            "AGENTS.md: missing link to docs/agent/verification.md"
        ]


def test_docs_gate_starts_without_site_packages():
    # The companion eval harness invokes the script with its own interpreter.
    subprocess.run([sys.executable, "-S", check_docs.__file__], check=True)


def test_router_ignores_link_examples_in_code(tmp_path):
    root = _router_tree(tmp_path, "")
    for example in (
        "![guide](docs/agent/verification.md)",
        "`[checks][guide]`\n\n[guide]: docs/agent/verification.md",
        "```md\n[checks][guide]\n\n[guide]: docs/agent/verification.md\n```",
        "~~~\n[guide](docs/agent/verification.md) [broken](gone.md)\n~~~",
    ):
        _write(root / "AGENTS.md", example)
        assert check_docs.check_router_links(root) == [
            "AGENTS.md: missing link to docs/agent/verification.md"
        ]


def test_missing_verification_guide_blocks_checks(tmp_path):
    _write(tmp_path / "AGENTS.md", "[checks](docs/agent/verification.md)\n")
    _write(tmp_path / "docs/agent/README.md", "[checks](verification.md)\n")
    _write(tmp_path / "CLAUDE.md", "@AGENTS.md\n")
    problems = check_docs.check_router_links(tmp_path)
    assert "docs/agent/verification.md: missing agent guide" in problems


def test_verification_links_and_command_paths_use_different_bases(tmp_path):
    root = _router_tree(tmp_path, "")
    _write(root / "tools/live.py", "pass\n")
    _write(
        root / "docs/agent/verification.md",
        "[live](../../tools/live.py) [gone](no-guide.md)\n"
        "```sh\nuv run --frozen tools/live.py\nuv run --frozen tools/gone.py\n```\n",
    )
    assert check_docs.check_router_links(root) == [
        "docs/agent/verification.md: broken link target no-guide.md"
    ]
    assert check_docs.check_agents_command_paths(root) == [
        "docs/agent/verification.md names a missing path: tools/gone.py"
    ]


def test_agents_command_paths_must_exist(tmp_path):
    _write(
        tmp_path / "AGENTS.md",
        "Run `uv run --frozen python tools/gone.py <n>` and read `docs/live.md`.\n"
        "Also `iap/pstack-hermes`, `https://example.com/x`, and `$HERMES_HOME/x`.\n"
        "Normalized `./tools/also-gone.py` and dot dirs `.github/gone.yml`.\n",
    )
    _write(tmp_path / "docs" / "live.md", "# live\n")
    _write(tmp_path / "tools" / "live.py", "pass\n")
    (tmp_path / ".github").mkdir()
    problems = check_docs.check_agents_command_paths(tmp_path)
    assert any("tools/gone.py" in item for item in problems)
    assert any("tools/also-gone.py" in item for item in problems)
    assert any(".github/gone.yml" in item for item in problems)
    assert not any("docs/live.md" in item for item in problems)
    assert len(problems) == 3


def test_agents_command_paths_read_wrapped_spans(tmp_path):
    _write(
        tmp_path / "AGENTS.md",
        "Run `uv run --frozen python\n tools/gone.py <n>` now.\n",
    )
    (tmp_path / "tools").mkdir()
    problems = check_docs.check_agents_command_paths(tmp_path)
    assert any("tools/gone.py" in item for item in problems)


def test_agents_command_paths_read_fenced_blocks_with_blank_lines(tmp_path):
    _write(
        tmp_path / "AGENTS.md",
        "```sh\nuv run --frozen python tools/gone.py\n\nuv run --frozen python tools/also-gone.py\n```\n",
    )
    (tmp_path / "tools").mkdir()
    problems = check_docs.check_agents_command_paths(tmp_path)
    assert any("tools/gone.py" in item for item in problems)
    assert any("tools/also-gone.py" in item for item in problems)


def test_broken_readme_link_fails(tmp_path):
    # README.md links were outside every link gate (router docs only).
    _write(tmp_path / "README.md", "[gone](docs/nope.md) [ext](https://example.com) [anchor](#x)\n")
    problems = check_docs.check_readme_links(tmp_path)
    assert any("docs/nope.md" in item for item in problems)


def test_readme_link_to_existing_file_passes(tmp_path):
    _write(tmp_path / "docs" / "page.md", "# page\n")
    _write(tmp_path / "README.md", "[ok](docs/page.md#section)\n")
    assert check_docs.check_readme_links(tmp_path) == []


def test_broken_router_link_fails(tmp_path):
    root = _router_tree(tmp_path, "[gone](docs/agent/nope.md)\n")
    problems = check_docs.check_router_links(root)
    assert any("broken link target docs/agent/nope.md" in item for item in problems)


def test_readme_marked_hand_written_fails(tmp_path):
    _write(tmp_path / ".gitattributes", "README.md linguist-generated=true\n")
    _write(
        tmp_path / "docs" / "agent" / "layout.md",
        "| Path | Kind | Notes |\n|---|---|---|\n| `README.md` | hand-written | docs |\n",
    )
    problems = check_docs.check_layout_manifest(tmp_path)
    assert any("README.md" in item and "hand-written" in item for item in problems)


def test_generated_path_not_in_gitattributes_fails(tmp_path):
    _write(tmp_path / ".gitattributes", "README.md linguist-generated=true\n")
    _write(
        tmp_path / "docs" / "agent" / "layout.md",
        "| Path | Kind | Notes |\n|---|---|---|\n| `docs/` | generated | nope |\n",
    )
    problems = check_docs.check_layout_manifest(tmp_path)
    assert any("docs/" in item and "does not mark it generated" in item for item in problems)


def test_layout_manifest_matches(tmp_path):
    _write(
        tmp_path / ".gitattributes",
        "README.md linguist-generated=true\nskills/** linguist-generated=true\n",
    )
    _write(
        tmp_path / "docs" / "agent" / "layout.md",
        "| Path | Kind | Notes |\n|---|---|---|\n"
        "| `README.md` | generated | built |\n"
        "| `skills/` | generated | built |\n"
        "| `tools/` | hand-written | source |\n",
    )
    assert check_docs.check_layout_manifest(tmp_path) == []


def test_stale_subdirectory_path_fails(tmp_path):
    _write(tmp_path / "AGENTS.md", "cd pstack/skills/poteto-mode/scripts\n")
    problems = check_docs.check_stale_paths(tmp_path)
    assert any("pstack/skills" in item for item in problems)


def test_stale_path_in_readme_fails(tmp_path):
    _write(tmp_path / "README.md", "git show origin/main:pstack/skills/x\n")
    problems = check_docs.check_stale_paths(tmp_path)
    assert any("README.md" in item and "pstack/skills" in item for item in problems)


def test_stale_subdirectory_path_with_relative_prefixes_fails(tmp_path):
    # The lookbehind excluded / and . so ./pstack/, ../pstack/ and
    # backslash forms slipped the stale-path gate.
    for text in (
        "cd ./pstack/skills/x\n",
        "cd ../pstack/skills/x\n",
        "open pstack\\skills\\x\n",
        "cd ..\\pstack\\skills\\x\n",
    ):
        _write(tmp_path / "AGENTS.md", text)
        problems = check_docs.check_stale_paths(tmp_path)
        assert any("pstack" in item for item in problems), text


def test_stale_path_install_location_paths_not_flagged(tmp_path):
    # Installed-package locations legitimately contain pstack/skills/ as
    # a later path component; the relative-prefix widening must not
    # regress into flagging them (the base lookbehind excluded / and \).
    for text in (
        "plugins live under $HERMES_HOME/plugins/pstack/skills/example/\n",
        "plugins live under %LOCALAPPDATA%\\hermes\\plugins\\pstack\\skills\\example\\\n",
    ):
        _write(tmp_path / "AGENTS.md", text)
        problems = check_docs.check_stale_paths(tmp_path)
        assert not any("pstack/skills" in item or "pstack\\skills" in item for item in problems), text


def test_readme_link_angle_bracket_destination(tmp_path):
    _write(tmp_path / "LICENSE", "MIT\n")
    _write(tmp_path / "README.md", "[license](<LICENSE>)\n")
    assert check_docs.check_readme_links(tmp_path) == []


def test_stale_subdirectory_install_route_in_readme_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "Hermes updates unpinned `dist` root installs and `master` subdirectory\n"
        "installs.\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_stale_subdirectory_install_route_in_using_fails(tmp_path):
    _write(
        tmp_path / "docs" / "USING.md",
        "Subdirectory updates replace shipped skills; in-place edits are not durable.\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("docs/USING.md" in item for item in problems)


def test_legacy_subdirectory_install_command_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install iap/pstack-hermes/pstack --enable\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_subdirectory_install_command_with_trailing_slash_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install iap/pstack-hermes/pstack/ --enable\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_git_url_install_command_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install https://github.com/iap/pstack-hermes.git/pstack --enable\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_ssh_url_install_command_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install git@github.com:iap/pstack-hermes/pstack --enable\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_userless_scp_install_command_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install github.com:iap/pstack-hermes/pstack --enable\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_unrelated_scp_install_command_is_not_flagged(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install example.com:iap/pstack-hermes/pstack --enable\n",
    )
    assert check_docs.check_stale_install_route(tmp_path) == []


def test_legacy_markdown_link_text_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "[https://github.com/iap/pstack-hermes/pstack](https://example.com)\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_markdown_emphasis_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "See *https://github.com/iap/pstack-hermes/tree/master/pstack*.\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_hash_subdir_install_command_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install iap/pstack-hermes#pstack --enable\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_install_option_before_identifier_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install --enable iap/pstack-hermes/pstack\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_install_option_with_value_before_identifier_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install --force --ref abc123 iap/pstack-hermes/pstack\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_other_owner_prefix_is_not_flagged(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install acme-iap/pstack-hermes/pstack --enable\n",
    )
    assert check_docs.check_stale_install_route(tmp_path) == []


def test_nested_path_is_not_flagged(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install acme/iap/pstack-hermes/pstack --enable\n",
    )
    assert check_docs.check_stale_install_route(tmp_path) == []


def test_nested_url_path_is_not_flagged(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install https://github.com/acme/iap/pstack-hermes/pstack --enable\n",
    )
    assert check_docs.check_stale_install_route(tmp_path) == []


def test_legacy_install_other_option_before_identifier_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install --allow-removed iap/pstack-hermes/pstack\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_install_continuation_before_identifier_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install \\\n  iap/pstack-hermes/pstack --enable\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_install_quoted_ref_separated_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install --ref \"$SHA\" iap/pstack-hermes/pstack\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_install_quoted_ref_equals_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install --ref=\"$SHA\" iap/pstack-hermes/pstack\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_install_newline_inside_inline_code_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "Run `hermes plugins install\niap/pstack-hermes/pstack --enable`.\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_schemeless_github_install_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install github.com/iap/pstack-hermes/pstack --enable\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_root_install_without_subdir_is_not_flagged(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install iap/pstack-hermes --enable\n",
    )
    assert check_docs.check_stale_install_route(tmp_path) == []


def test_legacy_tree_url_install_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install https://github.com/iap/pstack-hermes/tree/master/pstack --enable\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_tree_url_with_query_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install https://github.com/iap/pstack-hermes/tree/master/pstack?plain=1\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_legacy_tree_url_with_sentence_period_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "See https://github.com/iap/pstack-hermes/tree/master/pstack.\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_dot_named_subdirectory_is_not_flagged(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install iap/pstack-hermes/pstack.tools --enable\n",
    )
    assert check_docs.check_stale_install_route(tmp_path) == []


def test_legacy_install_command_with_semicolon_fails(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install iap/pstack-hermes/pstack; echo done\n",
    )
    problems = check_docs.check_stale_install_route(tmp_path)
    assert any("subdirectory-install route" in item for item in problems)


def test_similarly_named_subdirectory_is_not_flagged(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install iap/pstack-hermes/pstack-tools --enable\n",
    )
    assert check_docs.check_stale_install_route(tmp_path) == []


def test_root_git_url_install_is_not_flagged(tmp_path):
    _write(
        tmp_path / "README.md",
        "hermes plugins install https://github.com/iap/pstack-hermes.git --enable\n",
    )
    assert check_docs.check_stale_install_route(tmp_path) == []


def test_migration_note_is_not_flagged(tmp_path):
    _write(
        tmp_path / "README.md",
        "Installs created before the root-layout migration (the old\n"
        "source-subdirectory route) cannot update in place. Remove it,\n"
        "then run `hermes plugins install iap/pstack-hermes --enable`.\n",
    )
    assert check_docs.check_stale_install_route(tmp_path) == []


def test_upstream_repo_path_is_not_flagged(tmp_path):
    _write(
        tmp_path / "docs" / "agent" / "upstream-drift.md",
        "git -C <clone> log --oneline <pin>..HEAD --\n  pstack/` (upstream path)\n",
    )
    assert check_docs.check_stale_paths(tmp_path) == []


def test_pr_template_bare_pstack_path_fails(tmp_path):
    _write(tmp_path / ".github" / "PULL_REQUEST_TEMPLATE.md", "if `pstack/` changed\n")
    problems = check_docs.check_stale_paths(tmp_path)
    assert any("PULL_REQUEST_TEMPLATE" in item for item in problems)


def test_release_packaging_missing_source_fails(tmp_path):
    _write(
        tmp_path / ".github" / "workflows" / "release.yml",
        'run: |\n  zip -r pstack-"${TAG_NAME}".zip plugin.json after-install.md\n',
    )
    problems = check_docs.check_release_sources(tmp_path)
    assert any("after-install.md" in item for item in problems)


def test_release_packaging_sources_exist(tmp_path):
    _write(tmp_path / "plugin.json", "{}\n")
    _write(tmp_path / "README.md", "# x\n")
    _write(
        tmp_path / ".github" / "workflows" / "release.yml",
        'run: |\n  zip -r pstack-"${TAG_NAME}".zip plugin.json README.md\n',
    )
    assert check_docs.check_release_sources(tmp_path) == []


def test_repository_docs_are_clean():
    code, lines = check_docs.check(Path(check_docs.ROOT))
    assert code == 0, "\n".join(lines)


def test_stale_root_generated_file_path_fails(tmp_path):
    _write(tmp_path / "AGENTS.md", "copy pstack/plugin.json into the package\n")
    problems = check_docs.check_stale_paths(tmp_path)
    assert any("pstack/plugin.json" in item for item in problems)


def test_bare_pstack_prose_is_not_flagged(tmp_path):
    _write(
        tmp_path / "docs" / "USING.md",
        "The generated package lives at the repository root (not a `pstack/`\n"
        "subdirectory).\n",
    )
    assert check_docs.check_stale_paths(tmp_path) == []


def test_release_packaging_without_zip_line_fails(tmp_path):
    _write(
        tmp_path / ".github" / "workflows" / "release.yml",
        'run: |\n  tar -czf out.tgz .\n',
    )
    problems = check_docs.check_release_sources(tmp_path)
    assert any("no zip invocation" in item for item in problems)


def test_release_packaging_flags_missing_source_path(tmp_path):
    # The zip sources list is unconditional now (no optional assets/):
    # every packaged token must exist, and capture stops at end-of-line.
    _write(tmp_path / "plugin.json", "{}\n")
    _write(
        tmp_path / ".github" / "workflows" / "release.yml",
        'run: |\n  zip -r pstack-"${TAG_NAME}".zip plugin.json assets/\n  sha256sum pstack.zip > SHA256SUMS\n',
    )
    problems = check_docs.check_release_sources(tmp_path)
    assert any("assets" in item for item in problems)
    assert not any("sha256sum" in item for item in problems)


def test_bare_package_path_in_agent_contract_fails(tmp_path):
    _write(tmp_path / "AGENTS.md", "The package lives at pstack/ in this repo.\n")
    problems = check_docs.check_stale_paths(tmp_path)
    assert any("bare pstack/" in item for item in problems)


def test_generated_marker_missing_from_layout_fails(tmp_path):
    _write(tmp_path / ".gitattributes", "LICENSE linguist-generated=true\n")
    _write(
        tmp_path / "docs" / "agent" / "layout.md",
        "| Path | Kind | Notes |\n|---|---|---|\n| `README.md` | generated | x |\n",
    )
    problems = check_docs.check_layout_manifest(tmp_path)
    assert any("LICENSE" in item and "does not list it" in item for item in problems)


def test_generated_marker_listed_in_layout_passes(tmp_path):
    _write(tmp_path / ".gitattributes", "LICENSE linguist-generated=true\n")
    _write(
        tmp_path / "docs" / "agent" / "layout.md",
        "| Path | Kind | Notes |\n|---|---|---|\n| `LICENSE` | generated | x |\n",
    )
    assert check_docs.check_layout_manifest(tmp_path) == []


def _model_tree(tmp_path, panel_roles, table_rows):
    import json

    panel = tmp_path / "tools" / "assets" / "model-panel.json"
    panel.parent.mkdir(parents=True)
    panel.write_text(json.dumps({"roles": panel_roles}), encoding="utf-8")
    role_word = "role" if len(panel_roles) == 1 else "roles"
    body = (
        "## The shipped panel\n\n"
        f"`config/models.json` (shipped defaults at package root; "
        f"{len(panel_roles)} {role_word}):\n\n"
        "| Role | Default |\n|---|---|\n" + table_rows + "\n\n## Next\n"
    )
    _write(tmp_path / "docs" / "MODELS.md", body)
    return tmp_path


def test_model_map_accepts_a_matching_table(tmp_path):
    root = _model_tree(
        tmp_path,
        {"reflect tooling": "qwen/qwen3-30b-a3b-instruct-2507"},
        "| reflect tooling | `qwen/qwen3-30b-a3b-instruct-2507` |\n",
    )

    assert check_docs.check_model_map(root) == []


def test_model_map_accepts_matching_role_counts_in_every_doc(tmp_path):
    root = _model_tree(
        tmp_path,
        {"reflect tooling": "qwen/qwen3-30b-a3b-instruct-2507"},
        "| reflect tooling | `qwen/qwen3-30b-a3b-instruct-2507` |\n",
    )
    _write(root / "README.md", "that is the 1-role model panel the workflow skills read.\n")
    _write(
        root / "docs" / "harness" / "hermes-platform.md",
        "- The package ships the reference panel (1 role).\n",
    )
    _write(
        root / "skills" / "setup-pstack" / "SKILL.md",
        "Map the preset onto the 1 role using detected slugs only.\n",
    )

    assert check_docs.check_model_map(root) == []


def test_model_map_flags_a_stale_role_count_in_shipped_panel_doc(tmp_path):
    root = _model_tree(
        tmp_path,
        {"reflect tooling": "qwen/qwen3-30b-a3b-instruct-2507"},
        "| reflect tooling | `qwen/qwen3-30b-a3b-instruct-2507` |\n",
    )
    doc = root / "docs" / "MODELS.md"
    doc.write_text(doc.read_text(encoding="utf-8").replace("1 role", "2 roles"), encoding="utf-8")

    problems = check_docs.check_model_map(root)

    assert any("docs/MODELS.md: claims 2 roles" in problem for problem in problems), problems


def test_model_map_flags_a_stale_role_count_in_every_count_doc(tmp_path):
    root = _model_tree(
        tmp_path,
        {"reflect tooling": "qwen/qwen3-30b-a3b-instruct-2507"},
        "| reflect tooling | `qwen/qwen3-30b-a3b-instruct-2507` |\n",
    )
    _write(root / "README.md", "that is the 17-role model panel.\n")
    _write(
        root / "docs" / "harness" / "hermes-platform.md",
        "- The package ships the reference panel (17 roles).\n",
    )
    _write(
        root / "skills" / "setup-pstack" / "SKILL.md",
        "Map the preset onto the 12 roles using detected slugs only.\n",
    )

    problems = check_docs.check_model_map(root)

    assert any("README.md: claims 17 roles" in problem for problem in problems), problems
    assert any(
        "docs/harness/hermes-platform.md: claims 17 roles" in problem for problem in problems
    ), problems
    assert any(
        "skills/setup-pstack/SKILL.md: claims 12 roles" in problem for problem in problems
    ), problems


def test_model_map_flags_an_emphasized_stale_role_count(tmp_path):
    root = _model_tree(
        tmp_path,
        {"reflect tooling": "qwen/qwen3-30b-a3b-instruct-2507"},
        "| reflect tooling | `qwen/qwen3-30b-a3b-instruct-2507` |\n",
    )
    _write(
        root / "docs" / "harness" / "hermes-platform.md",
        "- The package ships the reference panel (**12** roles).\n",
    )

    problems = check_docs.check_model_map(root)

    assert any(
        "docs/harness/hermes-platform.md: claims 12 roles" in problem for problem in problems
    ), problems


def test_model_map_ignores_subset_role_counts(tmp_path):
    root = _model_tree(
        tmp_path,
        {"role a": "vendor/a-1", "role b": "vendor/b-1"},
        "| role a | `vendor/a-1` |\n| role b | `vendor/b-1` |\n",
    )
    _write(root / "README.md", "that is the 2-role model panel.\n")
    _write(
        root / "docs" / "harness" / "hermes-platform.md",
        "- The reference panel has 2 roles. Of these, 1 role takes an array.\n",
    )
    _write(root / "skills" / "setup-pstack" / "SKILL.md", "Map the preset onto the 2 roles.\n")

    assert check_docs.check_model_map(root) == []


def test_model_map_flags_a_missing_role_count_claim(tmp_path):
    root = _model_tree(
        tmp_path,
        {"reflect tooling": "qwen/qwen3-30b-a3b-instruct-2507"},
        "| reflect tooling | `qwen/qwen3-30b-a3b-instruct-2507` |\n",
    )
    _write(root / "README.md", "the panel is documented in docs/MODELS.md\n")

    problems = check_docs.check_model_map(root)

    assert any("README.md: role-count claim not found" in problem for problem in problems), problems


def test_model_map_flags_a_stale_slug(tmp_path):
    root = _model_tree(
        tmp_path,
        {"reflect tooling": "qwen/qwen3-30b-a3b-instruct-2507"},
        "| reflect tooling | `qwen/qwen-2.5-7b-instruct` |\n",
    )

    problems = check_docs.check_model_map(root)

    assert any("reflect tooling" in p and "panel has" in p for p in problems)


def test_model_map_flags_a_missing_role(tmp_path):
    root = _model_tree(
        tmp_path,
        {"reflect tooling": "qwen/qwen3-30b-a3b-instruct-2507"},
        "",
    )

    assert any("missing from shipped panel" in p for p in check_docs.check_model_map(root))


def test_model_map_flags_a_role_the_panel_no_longer_defines(tmp_path):
    root = _model_tree(
        tmp_path,
        {"reflect tooling": "qwen/qwen3-30b-a3b-instruct-2507"},
        "| reflect tooling | `qwen/qwen3-30b-a3b-instruct-2507` |\n| ghost role | `x/y-1.0` |\n",
    )

    assert any("does not define" in p for p in check_docs.check_model_map(root))


def test_model_map_flags_duplicate_rows_that_could_hide_a_stale_slug(tmp_path):
    rows = (
        "| reflect tooling | `qwen/qwen-2.5-7b-instruct` |\n"
        "| reflect tooling | `qwen/qwen3-30b-a3b-instruct-2507` |\n"
    )
    root = _model_tree(
        tmp_path,
        {"reflect tooling": "qwen/qwen3-30b-a3b-instruct-2507"},
        rows,
    )

    problems = check_docs.check_model_map(root)

    assert any("duplicate row" in p for p in problems)


def test_model_map_reports_malformed_panel_json_without_raising(tmp_path):
    _write(tmp_path / "tools" / "assets" / "model-panel.json", "{not json\n")
    _write(tmp_path / "docs" / "MODELS.md", "## The shipped panel\n")

    problems = check_docs.check_model_map(tmp_path)

    assert any("model-panel.json" in p and "invalid JSON" in p for p in problems), problems
    # Through check(), the malformed panel is a reported problem and later
    # checks still run instead of the whole gate aborting.
    code, lines = check_docs.check(tmp_path)
    assert code == 1
    assert any("invalid JSON" in line for line in lines), lines
    assert any("README skill catalog matches skills on disk" in line for line in lines), lines


def _skill_tree(tmp_path, skill_names, readme):
    for name in skill_names:
        _write(tmp_path / "skills" / name / "SKILL.md", "# skill\n")
    _write(tmp_path / "README.md", readme)
    return tmp_path


def _readme_catalog(total, workflow_count, principles_count, rows):
    return (
        f"as {total} Markdown skills: one mode skill, {workflow_count} workflow skills,\n"
        f"and {principles_count} principles. all {total} skills are discovered.\n"
        f"{total} single-level skills under `skills/<name>/SKILL.md`.\n\n"
        "## What ships\n\n| Group | Count | Skills |\n|---|---|---|\n"
        + rows
        + "\n## Customizing skills\n"
    )


def test_readme_skill_catalog_matches_disk(tmp_path):
    rows = (
        "| Mode | 1 | `poteto-mode` |\n"
        "| Workflow | 1 | `correct` |\n"
        "| Principles - Core | 1 | `foo` |\n"
    )
    root = _skill_tree(
        tmp_path,
        ["poteto-mode", "correct", "principle-foo"],
        _readme_catalog(3, 1, 1, rows),
    )
    assert check_docs.check_readme_skill_catalog(root) == []


def test_readme_skill_catalog_flags_stale_header_count(tmp_path):
    rows = "| Mode | 1 | `poteto-mode` |\n| Workflow | 1 | `correct` |\n"
    root = _skill_tree(
        tmp_path,
        ["poteto-mode", "correct"],
        _readme_catalog(50, 1, 0, rows),
    )
    problems = check_docs.check_readme_skill_catalog(root)

    assert any("header claims 50 total" in p for p in problems), problems
    assert any("discovered count claims 50" in p for p in problems), problems


def test_readme_skill_catalog_flags_skill_missing_from_table(tmp_path):
    rows = "| Mode | 1 | `poteto-mode` |\n| Workflow | 1 | `correct` |\n"
    root = _skill_tree(
        tmp_path,
        ["poteto-mode", "correct", "create-formal-verification-skill"],
        _readme_catalog(3, 2, 0, rows),
    )
    problems = check_docs.check_readme_skill_catalog(root)

    assert any(
        "create-formal-verification-skill" in p and "missing from the catalog" in p
        for p in problems
    ), problems


def test_readme_skill_catalog_flags_row_count_mismatch(tmp_path):
    rows = "| Mode | 1 | `poteto-mode` |\n| Workflow | 25 | `correct` |\n"
    root = _skill_tree(
        tmp_path,
        ["poteto-mode", "correct"],
        _readme_catalog(2, 1, 0, rows),
    )
    problems = check_docs.check_readme_skill_catalog(root)

    assert any("row 'Workflow' claims 25" in p for p in problems), problems


def test_readme_skill_catalog_rejects_swapped_groups(tmp_path):
    rows = (
        "| Mode | 1 | `correct` |\n"
        "| Workflow | 1 | `poteto-mode` |\n"
    )
    root = _skill_tree(
        tmp_path,
        ["poteto-mode", "correct"],
        _readme_catalog(2, 1, 0, rows),
    )
    problems = check_docs.check_readme_skill_catalog(root)

    assert any("not an on-disk mode skill" in p and "correct" in p for p in problems), problems
    assert any("not an on-disk workflow skill" in p and "poteto-mode" in p for p in problems), problems


def test_readme_skill_catalog_rejects_wrapped_stale_count(tmp_path):
    rows = "| Mode | 1 | `poteto-mode` |\n| Workflow | 1 | `correct` |\n"
    readme = (
        "as 2 Markdown skills: one mode skill, 1 workflow skills,\n"
        "and 0 principles. all 2 skills are discovered.\n"
        "50\nsingle-level skills under `skills/<name>/SKILL.md`.\n\n"
        "## What ships\n\n| Group | Count | Skills |\n|---|---|---|\n"
        + rows
        + "\n## Customizing skills\n"
    )
    root = _skill_tree(tmp_path, ["poteto-mode", "correct"], readme)
    problems = check_docs.check_readme_skill_catalog(root)

    assert any("single-level count claims 50" in p for p in problems), problems


def test_readme_skill_catalog_accepts_wrapped_valid_counts(tmp_path):
    rows = "| Mode | 1 | `poteto-mode` |\n| Workflow | 1 | `correct` |\n"
    readme = (
        "as 2 Markdown skills: one mode skill, 1 workflow skills,\n"
        "and 0 principles. all 2\nskills are discovered.\n"
        "2\nsingle-level skills under `skills/<name>/SKILL.md`.\n\n"
        "## What ships\n\n| Group | Count | Skills |\n|---|---|---|\n"
        + rows
        + "\n## Customizing skills\n"
    )
    root = _skill_tree(tmp_path, ["poteto-mode", "correct"], readme)

    assert check_docs.check_readme_skill_catalog(root) == []


def test_readme_skill_catalog_rejects_stale_second_claim(tmp_path):
    rows = "| Mode | 1 | `poteto-mode` |\n| Workflow | 1 | `correct` |\n"
    readme = (
        "as 2 Markdown skills: one mode skill, 1 workflow skills,\n"
        "and 0 principles. all 2 skills are discovered. "
        "2 single-level skills under `skills/<name>/SKILL.md`.\n"
        "Historically this shipped 99 single-level skills under the old layout.\n\n"
        "## What ships\n\n| Group | Count | Skills |\n|---|---|---|\n"
        + rows
        + "\n## Customizing skills\n"
    )
    root = _skill_tree(tmp_path, ["poteto-mode", "correct"], readme)
    problems = check_docs.check_readme_skill_catalog(root)

    assert any("single-level count claims 99" in p for p in problems), problems


VOCAB_MAP_BLOCK = """<!-- VOCAB-MAP-BEGIN -->
```json
{
  "version": 1,
  "gates": {
    "tools/bans.py:DELEGATION_VOCAB_BANS": ["`Task`", "subagent_type"],
    "tools/bans.py:TRANSCRIPT_VOCAB_BANS": ["agent-transcripts"],
    "tools/validate.py:HERMES_ADAPTATION_BANS": ["persona:"],
    "tools/validate.py:check_phase1:t9_toks": ["create-skill"]
  }
}
```
<!-- VOCAB-MAP-END -->
"""

VOCAB_DOC = """# Hermes vocabulary

## Canonical mapping

| Use this (hermes) | Banned alias (Cursor) |
|---|---|
| `delegate_task` | `` `Task` `` / `subagent_type` |
| `clarify` | `AskQuestion` |

## Enforcement

""" + VOCAB_MAP_BLOCK

VOCAB_SKILL = """| Use this (hermes) | Banned alias (Cursor, described) |
|---|---|
| `delegate_task` | described task type |
| `clarify` | described question harness |
"""

VOCAB_BANS = '''DELEGATION_VOCAB_BANS: tuple[str, ...] = ("`Task`", "subagent_type")
TRANSCRIPT_VOCAB_BANS: tuple[str, ...] = ("agent-transcripts",)
'''

VOCAB_VALIDATE = '''HERMES_ADAPTATION_BANS = {"persona:": "why"}

def check_phase1():
    t9_toks = {"create-skill": "why"}
'''


def _vocab_tree(tmp_path, doc=VOCAB_DOC, skill=VOCAB_SKILL, bans=VOCAB_BANS, validate=VOCAB_VALIDATE):
    _write(tmp_path / "docs" / "hermes-vocabulary.md", doc)
    _write(tmp_path / "skills" / "hermes-vocabulary" / "SKILL.md", skill)
    _write(tmp_path / "tools" / "bans.py", bans)
    _write(tmp_path / "tools" / "validate.py", validate)
    return tmp_path


def test_vocab_map_accepts_matching_gate_lists(tmp_path):
    assert check_docs.check_vocab_map(_vocab_tree(tmp_path)) == []


def test_vocab_map_flags_a_desynced_gate_list(tmp_path):
    bans = VOCAB_BANS.replace('"subagent_type"', '"subagent_type", "AskQuestion"')
    root = _vocab_tree(tmp_path, bans=bans)

    problems = check_docs.check_vocab_map(root)

    assert any("docs/hermes-vocabulary.md" in p and "AskQuestion" in p for p in problems)
    assert check_docs.check(root)[0] == 1


def test_vocab_map_flags_a_gate_token_missing_from_the_code(tmp_path):
    bans = VOCAB_BANS.replace('"`Task`"', '"other"')
    root = _vocab_tree(tmp_path, bans=bans)

    problems = check_docs.check_vocab_map(root)

    assert any("tools/bans.py" in p and "`Task`" in p for p in problems)


def test_vocab_map_flags_an_unenforced_canonical_alias(tmp_path):
    validate = VOCAB_VALIDATE.replace('"create-skill": "why"', '"other": "why"')
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("tools/validate.py" in p and "create-skill" in p for p in problems)


def test_vocab_map_requires_a_gate_constant_in_its_declared_file(tmp_path):
    bans = "\n".join(
        line for line in VOCAB_BANS.splitlines() if "DELEGATION_VOCAB_BANS" not in line
    ) + "\n"
    validate = VOCAB_VALIDATE + '\nDELEGATION_VOCAB_BANS: tuple[str, ...] = ("`Task`", "subagent_type")\n'
    root = _vocab_tree(tmp_path, bans=bans, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("tools/bans.py" in p and "DELEGATION_VOCAB_BANS" in p for p in problems)


def test_vocab_map_flags_a_gate_key_without_checker_coverage(tmp_path):
    doc = VOCAB_DOC.replace(
        '"tools/bans.py:TRANSCRIPT_VOCAB_BANS": ["agent-transcripts"],',
        '"tools/bans.py:TRANSCRIPT_VOCAB_BANS": ["agent-transcripts"],\n'
        '    "tools/validate.py:NEW_VOCAB_BANS": ["new-alias"],',
    )
    root = _vocab_tree(tmp_path, doc=doc)

    problems = check_docs.check_vocab_map(root)

    assert any("NEW_VOCAB_BANS" in p for p in problems)


def test_vocab_map_scopes_t9_toks_to_check_phase1(tmp_path):
    validate = VOCAB_VALIDATE.replace('"create-skill": "why"', '"other": "why"')
    validate += '\ndef unrelated():\n    t9_toks = {"create-skill": "why"}\n'
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("tools/validate.py" in p and "create-skill" in p for p in problems)


def test_vocab_map_rejects_an_augmented_gate_binding(tmp_path):
    bans = VOCAB_BANS + 'DELEGATION_VOCAB_BANS += ("AskQuestion",)\n'
    root = _vocab_tree(tmp_path, bans=bans)

    problems = check_docs.check_vocab_map(root)

    assert any("tools/bans.py" in p and "DELEGATION_VOCAB_BANS" in p for p in problems)


def test_vocab_map_ignores_augmented_bindings_outside_the_gate_scope(tmp_path):
    validate = VOCAB_VALIDATE + (
        '\ndef unrelated():\n    t9_toks = {}\n    t9_toks |= {"local": "why"}\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    assert check_docs.check_vocab_map(root) == []


def test_vocab_map_flags_an_undocumented_t9_token(tmp_path):
    # t9_toks was exact=False, so enforced tokens beyond the documented
    # subset drifted silently; the canonical block must list every token.
    validate = VOCAB_VALIDATE.replace(
        '"create-skill": "why"', '"create-skill": "why", "agent-transcripts": "why"'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("agent-transcripts" in p for p in problems)


def test_vocab_map_flags_global_augmented_gate_binding_in_a_function(tmp_path):
    # A `global` augassign inside a helper function mutates the module-level
    # gate list while the literal capture still reads the original binding.
    validate = VOCAB_VALIDATE + (
        '\ndef sneaky():\n    global HERMES_ADAPTATION_BANS\n'
        '    HERMES_ADAPTATION_BANS |= {"sneaky-token": "why"}\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("HERMES_ADAPTATION_BANS" in p for p in problems)


def test_vocab_map_flags_a_gate_mutation_by_a_conditional_helper(tmp_path):
    # A def nested in an if/try block is still module scope's child: the
    # scope walk must yield it (with its body as its own scope), or a
    # `global` mutation there is invisible.
    validate = VOCAB_VALIDATE + (
        '\nif True:\n    def sneaky():\n        global HERMES_ADAPTATION_BANS\n'
        '        HERMES_ADAPTATION_BANS |= {"sneaky-token": "why"}\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("HERMES_ADAPTATION_BANS" in p for p in problems)


def test_vocab_map_flags_a_mutation_after_a_comprehension_target(tmp_path):
    # A comprehension target binds only inside the comprehension: it must not
    # hide the inherited gate name from a later mutation in the same helper.
    validate = VOCAB_VALIDATE + (
        '\ndef sneaky():\n    [HERMES_ADAPTATION_BANS for HERMES_ADAPTATION_BANS in ()]\n'
        '    HERMES_ADAPTATION_BANS["sneaky-token"] = "why"\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("HERMES_ADAPTATION_BANS" in p for p in problems)


def test_vocab_map_accepts_a_mutation_of_a_comprehension_temporary(tmp_path):
    # The comprehension target shadows the gate name inside the comprehension:
    # updating it changes only the temporary, so this must stay clean.
    validate = VOCAB_VALIDATE + (
        '\ndef sneaky():\n'
        '    [HERMES_ADAPTATION_BANS.update({"local": "why"}) for HERMES_ADAPTATION_BANS in ({},)]\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    assert check_docs.check_vocab_map(root) == []


def test_vocab_map_flags_a_write_through_a_comprehension_target(tmp_path):
    # `for G["k"] in ...` writes through the gate, it does not shadow it.
    validate = VOCAB_VALIDATE + (
        '\ndef sneaky():\n'
        '    [HERMES_ADAPTATION_BANS.clear() for HERMES_ADAPTATION_BANS["persona:"] in ("why",)]\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("HERMES_ADAPTATION_BANS" in p for p in problems)


def _version_tree(tmp_path, version, changelog):
    import json

    _write(tmp_path / "plugin.json", json.dumps({"name": "pstack", "version": version}) + "\n")
    _write(tmp_path / "CHANGELOG.md", changelog)
    return tmp_path


def test_release_version_matches_newest_changelog_section(tmp_path):
    root = _version_tree(tmp_path, "1.0.1", "# Changelog\n\n## [1.0.1] - 2026-12-15\n\n- x\n")
    assert check_docs.check_release_version(root) == []


def test_release_version_flags_plugin_bump_without_changelog_section(tmp_path):
    root = _version_tree(tmp_path, "1.0.2", "# Changelog\n\n## [1.0.1] - 2026-12-15\n\n- x\n")
    problems = check_docs.check_release_version(root)
    assert any("1.0.2" in p for p in problems)


def test_release_version_match_is_exact_not_prefix(tmp_path):
    # Release extraction once matched "[1.0.1]" inside "[1.0.10]": the PR
    # gate compares whole bracket contents against the newest section.
    root = _version_tree(tmp_path, "1.0.10", "# Changelog\n\n## [1.0.10] - 2027-01-01\n\n- x\n\n## [1.0.9] - 2026-12-15\n\n- y\n")
    assert check_docs.check_release_version(root) == []
    root2 = _version_tree(tmp_path / "b", "1.0.1", "# Changelog\n\n## [1.0.10] - 2027-01-01\n\n- x\n")
    problems = check_docs.check_release_version(root2)
    assert any("1.0.10" in p for p in problems)


def test_vocab_map_nested_global_does_not_taint_outer_local_augassign(tmp_path):
    # A `global` declaration inside a nested function does not apply to the
    # outer function's local binding: the outer augassign stays local and
    # must not be reported as a mutation of the module-level gate list.
    validate = VOCAB_VALIDATE + (
        '\ndef outer():\n    HERMES_ADAPTATION_BANS = {}\n'
        '    HERMES_ADAPTATION_BANS |= {"local": "why"}\n'
        '    def inner():\n        global HERMES_ADAPTATION_BANS\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    assert check_docs.check_vocab_map(root) == []


def test_vocab_map_nested_t9_binding_does_not_overwrite_scoped_capture(tmp_path):
    # A nested helper's own t9_toks is a different binding; capture must
    # stay scoped to check_phase1's own assignment or exact comparison
    # reports the helper-local keys as enforced.
    validate = VOCAB_VALIDATE + (
        '    def helper():\n        t9_toks = {"create-skill": "why", "local-only": "why"}\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    assert check_docs.check_vocab_map(root) == []


def test_vocab_map_flags_nonlocal_t9_mutation_in_nested_helper(tmp_path):
    validate = VOCAB_VALIDATE + (
        '    def helper():\n        nonlocal t9_toks\n        t9_toks |= {"local-only": "why"}\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("t9_toks" in p for p in problems)


def test_vocab_map_flags_class_level_global_gate_mutation(tmp_path):
    validate = VOCAB_VALIDATE + (
        '\nclass Sneaky:\n    global HERMES_ADAPTATION_BANS\n'
        '    HERMES_ADAPTATION_BANS |= {"extra": "why"}\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("HERMES_ADAPTATION_BANS" in p for p in problems)


def test_vocab_map_ignores_class_local_gate_named_binding(tmp_path):
    validate = VOCAB_VALIDATE + (
        '\nclass Plain:\n    HERMES_ADAPTATION_BANS = {"local": "why"}\n'
        '    HERMES_ADAPTATION_BANS |= {"local2": "why"}\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    assert check_docs.check_vocab_map(root) == []


def test_release_version_accepts_prerelease_and_build_suffixes(tmp_path):
    root = _version_tree(
        tmp_path, "1.0.2-rc.1+build.7",
        "# Changelog\n\n## [1.0.2-rc.1+build.7] - 2027-01-01\n\n- x\n",
    )
    assert check_docs.check_release_version(root) == []


def test_vocab_map_later_t9_reassignment_is_the_captured_one(tmp_path):
    # Runtime uses the LAST assignment; capture must too (document order).
    # An earlier documented literal followed by an undocumented-token
    # reassignment must be flagged.
    validate = VOCAB_VALIDATE + '    t9_toks = {"create-skill": "why", "extra": "why"}\n'
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("t9_toks" in p and "extra" in p for p in problems)


def test_vocab_map_earlier_t9_assignment_is_shadowed_by_later(tmp_path):
    validate = VOCAB_VALIDATE.replace(
        't9_toks = {"create-skill": "why"}',
        't9_toks = {"create-skill": "why", "extra": "why"}\n    t9_toks = {"create-skill": "why"}',
    )
    root = _vocab_tree(tmp_path, validate=validate)

    assert check_docs.check_vocab_map(root) == []


def test_vocab_map_flags_subscript_assignment_to_gate_collection(tmp_path):
    validate = VOCAB_VALIDATE + (
        '\nHERMES_ADAPTATION_BANS["sneaky"] = "why"\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("HERMES_ADAPTATION_BANS" in p for p in problems)


def test_vocab_map_flags_delete_from_gate_collection(tmp_path):
    validate = VOCAB_VALIDATE + (
        '\ndel HERMES_ADAPTATION_BANS["persona:"]\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("HERMES_ADAPTATION_BANS" in p for p in problems)


def test_vocab_map_flags_mutating_method_call_on_gate_collection(tmp_path):
    validate = VOCAB_VALIDATE + (
        '\nHERMES_ADAPTATION_BANS.update({"sneaky": "why"})\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("HERMES_ADAPTATION_BANS" in p for p in problems)


def test_vocab_map_unknown_method_on_gate_collection_fails_closed(tmp_path):
    validate = VOCAB_VALIDATE + (
        '\nHERMES_ADAPTATION_BANS.setdefault("sneaky", "why")\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("HERMES_ADAPTATION_BANS" in p for p in problems)


def test_vocab_map_allows_read_only_method_on_gate_collection(tmp_path):
    validate = VOCAB_VALIDATE + (
        '\n_seen = HERMES_ADAPTATION_BANS.get("persona:")\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    assert check_docs.check_vocab_map(root) == []


def test_vocab_map_flags_t9_method_mutation_in_nested_helper(tmp_path):
    validate = VOCAB_VALIDATE + (
        '    def helper():\n        nonlocal t9_toks\n'
        '        t9_toks.update({"extra": "why"})\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    problems = check_docs.check_vocab_map(root)

    assert any("t9_toks" in p for p in problems)


def test_vocab_map_ignores_shadowed_local_gate_mutation(tmp_path):
    validate = VOCAB_VALIDATE + (
        '\ndef local_only():\n    HERMES_ADAPTATION_BANS = {}\n'
        '    HERMES_ADAPTATION_BANS.update({"local": "why"})\n'
    )
    root = _vocab_tree(tmp_path, validate=validate)

    assert check_docs.check_vocab_map(root) == []


def test_release_packaging_flags_unsupported_shell_expansion(tmp_path):
    _write(
        tmp_path / ".github" / "workflows" / "release.yml",
        'run: |\n  zip -r pstack-"${TAG_NAME}".zip "$PACKAGE_FILES"\n',
    )
    problems = check_docs.check_release_sources(tmp_path)

    assert any("unsupported shell expansion" in p for p in problems)


def test_release_packaging_flags_backtick_expansion(tmp_path):
    _write(
        tmp_path / ".github" / "workflows" / "release.yml",
        'run: |\n  zip -r pstack-"${TAG_NAME}".zip `git ls-files`\n',
    )
    problems = check_docs.check_release_sources(tmp_path)

    assert any("unsupported shell expansion" in p for p in problems)


def test_release_packaging_bad_quote_fails_closed(tmp_path):
    _write(
        tmp_path / ".github" / "workflows" / "release.yml",
        'run: |\n  zip -r pstack-"${TAG_NAME}".zip "unterminated\n',
    )
    problems = check_docs.check_release_sources(tmp_path)

    assert any("cannot parse packaged paths" in p for p in problems)


def test_repository_vocabulary_map_is_clean():
    assert check_docs.check_vocab_map(Path(check_docs.ROOT)) == []


def test_hardcoded_trunk_ref_in_playbook_fails(tmp_path):
    _write(
        tmp_path / "skills" / "poteto-mode" / "playbooks" / "multi-phase-plan.md",
        "- [ ] `git show origin/master:skills/swarm/SKILL.md`\n"
        "- [ ] Independent PRs branch from `main`.\n"
        "- [ ] Run `git reset --hard main` before review.\n"
        "- [ ] `git show main:skills/poteto-mode/playbooks/opening-a-pr.md`\n"
        "- [ ] `git reset --hard upstream/main` for a fork.\n"
        "- [ ] `git show upstream/main:skills/swarm/SKILL.md`\n"
        "- [ ] Run `git rebase main` before review.\n"
        "- [ ] Run `git diff master...HEAD` after review.\n"
        "- [ ] Run `git log main` for history.\n"
        "- [ ] Run `git -C \"$repo\" switch main` for a checkout.\n"
        "- [ ] Run `git show main` without a path.\n"
        "- [ ] Run `git rebase --onto=main old` with a literal base.\n"
        "- [ ] Run `git diff \"$trunk\" -- src`, then `git switch main`.\n"
    )
    problems = check_docs.check_portable_trunk_refs(tmp_path)

    assert len(problems) == 13
    assert all("hardcoded trunk ref" in p for p in problems)


def test_dynamic_trunk_ref_in_playbook_passes(tmp_path):
    _write(
        tmp_path / "skills" / "poteto-mode" / "playbooks" / "multi-phase-plan.md",
        "- [ ] `git show origin/HEAD:skills/swarm/SKILL.md`\n"
        "- [ ] Independent PRs branch from the resolved trunk.\n"
        "- [ ] Run `git reset --hard $main` for the configured trunk.\n"
        "- [ ] Run `git worktree add ../main` for a named path.\n"
        "- [ ] Run `git switch feature-main` for a non-trunk branch.\n"
        "- [ ] Run `git switch \"$trunk\" && echo main` for the resolved trunk.\n"
        "- [ ] Run `git diff \"$trunk\"...HEAD` for the resolved trunk.\n"
        "- [ ] Run `git log \"$trunk\"` for the resolved trunk.\n",
    )

    assert check_docs.check_portable_trunk_refs(tmp_path) == []


def test_hardcoded_trunk_ref_in_fenced_command_fails(tmp_path):
    _write(
        tmp_path / "skills" / "poteto-mode" / "playbooks" / "autopilot-full.md",
        "```sh\ngit switch main\n```\n",
    )

    problems = check_docs.check_portable_trunk_refs(tmp_path)

    assert any("hardcoded trunk ref" in p and "git switch main" in p for p in problems)


def test_hardcoded_trunk_operand_in_fetch_fails(tmp_path):
    _write(
        tmp_path / "skills" / "poteto-mode" / "playbooks" / "multi-phase-plan.md",
        "- [ ] `git fetch upstream main` for a fork.\n",
    )

    problems = check_docs.check_portable_trunk_refs(tmp_path)

    # The repository operand is stripped before matching; the remaining branch
    # operand is reported as `git fetch main`.
    assert any("hardcoded trunk ref" in p and "git fetch main" in p for p in problems)


def test_hardcoded_trunk_outside_backtick_substitution_fails(tmp_path):
    _write(
        tmp_path / "skills" / "poteto-mode" / "playbooks" / "autopilot-full.md",
        "```sh\ngit show main:skills/swarm/SKILL.md > `mktemp`\n```\n",
    )

    problems = check_docs.check_portable_trunk_refs(tmp_path)

    assert any("hardcoded trunk ref" in p and "git show main" in p for p in problems)


def test_repository_playbooks_are_portable():
    assert check_docs.check_portable_trunk_refs(Path(check_docs.ROOT)) == []


def test_stage_order_claim_tracks_validate_sections(tmp_path):
    _write(
        tmp_path / "docs" / "agent" / "convert-adapt.md",
        "Validate runs static → repo YAML → gold manifest → gold load.\n",
    )
    _write(
        tmp_path / "tools" / "validate.py",
        '\n'.join(
            (
                'print("-- [1..3] static checks")',
                'print("-- [4] GOLD check: real hermes loader")',
                'print("-- [5] GOLD+ full load_agent_plugin")',
                'print("-- [6] READ-ONLY CLI attempt")',
                'print("-- [R] Repo YAML structural check")',
            )
        ),
    )

    lines = check_docs.check(tmp_path)[1]

    assert any("validate stage order:" in line for line in lines)


def test_pr_template_gate_claim_tracks_template_boxes(tmp_path):
    _write(
        tmp_path / "CONTRIBUTING.md",
        "The [PR template](.github/PULL_REQUEST_TEMPLATE.md) requires: "
        "validate exit 0, doctor exit 0, banned-construct scan.\n",
    )
    _write(
        tmp_path / ".github" / "PULL_REQUEST_TEMPLATE.md",
        "## Verification\n- [ ] `uv run --frozen ruff check tools`\n",
    )

    lines = check_docs.check(tmp_path)[1]

    assert any("PR template gate claim" in line and "doctor" in line for line in lines)


def test_shipped_skills_do_not_default_to_main(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "Run `git diff main...HEAD`.\n")

    lines = check_docs.check(tmp_path)[1]

    assert any("hardcoded trunk branch in shipped skill" in line for line in lines)


def test_shipped_skills_flag_more_hardcoded_trunk_phrasings(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "Merge into main.\nAbsorb values that landed on master.\n",
    )

    lines = check_docs.check(tmp_path)[1]

    flagged = [line for line in lines if "hardcoded trunk branch in shipped skill" in line]
    assert len(flagged) == 2


def test_pr_template_claim_backticked_alias_matches(tmp_path):
    _write(
        tmp_path / "CONTRIBUTING.md",
        "The [PR template](.github/PULL_REQUEST_TEMPLATE.md) requires `validate` exit 0.\n",
    )
    _write(tmp_path / ".github" / "PULL_REQUEST_TEMPLATE.md", "## Verification\n")
    lines = check_docs.check(tmp_path)[1]
    assert any("PR template gate claim" in line and "validate" in line for line in lines)


def test_shipped_skills_ignore_path_operand_after_dashdash(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "git diff -- main.py\ngit diff main...HEAD\n")
    lines = check_docs.check(tmp_path)[1]
    flagged = [line for line in lines if "hardcoded trunk branch in shipped skill" in line]
    assert len(flagged) == 1
    assert "2:" in flagged[0]


def test_shipped_skills_resume_after_shell_separator(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "git diff -- README.md && git switch main\ngit diff -- other.py\n",
    )
    lines = check_docs.check(tmp_path)[1]
    flagged = [line for line in lines if "hardcoded trunk branch in shipped skill" in line]
    assert len(flagged) == 1
    assert "1:" in flagged[0]


def test_shipped_skills_ignore_quoted_separator_in_path(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "git diff -- 'archive;origin/main'\n")
    lines = check_docs.check(tmp_path)[1]
    assert not any("hardcoded trunk branch in shipped skill" in line for line in lines)


def test_shipped_skills_handle_escaped_quote_in_path(tmp_path):
    path = tmp_path / "skills" / "demo" / "SKILL.md"
    path.parent.mkdir(parents=True)
    # A quoted path naming origin/main is not a branch reference.
    path.write_text('git diff -- "archive\\"origin/main"\n', encoding="utf-8")
    lines = check_docs.check(tmp_path)[1]
    assert not any("hardcoded trunk branch in shipped skill" in line for line in lines)
    # A later command after an escaped-quote path is still scanned.
    path.write_text('git diff -- "archive\\"name" && git switch main\n', encoding="utf-8")
    lines = check_docs.check(tmp_path)[1]
    flagged = [line for line in lines if "hardcoded trunk branch in shipped skill" in line]
    assert len(flagged) == 1


def test_shipped_skills_mask_paths_per_command(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "git diff -- main.py\ngit diff HEAD && git merge -- origin/main\n",
    )
    lines = check_docs.check(tmp_path)[1]
    flagged = [line for line in lines if "hardcoded trunk branch in shipped skill" in line]
    assert len(flagged) == 1
    assert "2:" in flagged[0]


def test_shipped_skills_handle_inline_code_commands(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "`git diff -- main.py`\n`git diff main...HEAD`\n",
    )
    lines = check_docs.check(tmp_path)[1]
    flagged = [line for line in lines if "hardcoded trunk branch in shipped skill" in line]
    assert len(flagged) == 1
    assert "2:" in flagged[0]


def test_shipped_skills_keep_inline_spans_separate(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "`git diff -- main.py` then `git diff main...HEAD`\n",
    )
    lines = check_docs.check(tmp_path)[1]
    flagged = [line for line in lines if "hardcoded trunk branch in shipped skill" in line]
    assert len(flagged) == 1


def test_shipped_skills_allow_generic_main_phrases(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "Keep the main thread focused. The main point is clear.\n",
    )

    lines = check_docs.check(tmp_path)[1]

    assert not any("hardcoded trunk branch in shipped skill" in line for line in lines)
def test_pr_template_claim_missing_block_fails(tmp_path):
    _write(tmp_path / "CONTRIBUTING.md", "Our [PR template] requires doctor exit 0.\n")
    _write(tmp_path / ".github" / "PULL_REQUEST_TEMPLATE.md", "## Verification\n")

    lines = check_docs.check(tmp_path)[1]

    assert any("PR template gate claim" in line and "claim block" in line for line in lines)


def test_shipped_skills_flag_wrapped_trunk_instruction(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "Create a branch off\n`main`.\n",
    )

    lines = check_docs.check(tmp_path)[1]

    assert any("hardcoded trunk branch in shipped skill" in line for line in lines)


def test_shipped_skills_allow_non_branch_main_prose(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "Work on main functionality.\n",
    )

    lines = check_docs.check(tmp_path)[1]

    assert not any("hardcoded trunk branch in shipped skill" in line for line in lines)


def test_shipped_skills_flag_git_switch_and_rebase(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "git switch main.\ngit rebase master.\n",
    )

    lines = check_docs.check(tmp_path)[1]

    flagged = [line for line in lines if "hardcoded trunk branch in shipped skill" in line]
    assert len(flagged) == 2


def test_shipped_skills_flag_origin_range_but_not_suffixed_branch(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "git diff origin/main...HEAD.\ngit diff origin/master-feature...HEAD.\n",
    )

    lines = check_docs.check(tmp_path)[1]

    flagged = [line for line in lines if "hardcoded trunk branch in shipped skill" in line]
    assert len(flagged) == 1
    assert "2:" not in flagged[0]


def test_validate_stage_order_reports_missing_inputs_on_empty_root(tmp_path):
    problems = check_docs.check_validate_stage_order(tmp_path)

    assert any("docs/agent/convert-adapt.md" in p and "missing" in p for p in problems), problems
    assert any("tools/validate.py" in p and "missing" in p for p in problems), problems


def test_pr_template_claims_reports_missing_inputs_on_empty_root(tmp_path):
    problems = check_docs.check_pr_template_claims(tmp_path)

    assert any("CONTRIBUTING.md" in p and "missing" in p for p in problems), problems
    assert any("PULL_REQUEST_TEMPLATE.md" in p and "missing" in p for p in problems), problems


def test_pr_template_verification_token_missing_is_drift(tmp_path):
    _write(
        tmp_path / ".github" / "PULL_REQUEST_TEMPLATE.md",
        "## Verification\n- [ ] `uv run --frozen ruff check tools`\n",
    )

    problems = check_docs.check_pr_template_verification_tokens(tmp_path)

    assert any("check_docs.py" in p and "drift" in p for p in problems), problems
    assert not any("ruff check" in p for p in problems), problems


def test_pr_template_token_only_in_comment_is_drift(tmp_path):
    _write(
        tmp_path / ".github" / "PULL_REQUEST_TEMPLATE.md",
        "## Verification\n"
        "<!-- pytest needs_bash -->\n"
        "- [ ] `uv run --frozen ruff check tools`\n",
    )

    problems = check_docs.check_pr_template_verification_tokens(tmp_path)

    assert any("pytest" in p and "drift" in p for p in problems), problems
    assert any("needs_bash" in p for p in problems), problems


def test_pr_template_fenced_checkbox_is_drift(tmp_path):
    _write(
        tmp_path / ".github" / "PULL_REQUEST_TEMPLATE.md",
        "## Verification\n"
        "- [ ] `uv run --frozen ruff check tools`\n"
        "  ```\n"
        "  - [ ] `uv run --frozen pytest -q -m \"not needs_bash\"`\n"
        "  ```\n",
    )

    problems = check_docs.check_pr_template_verification_tokens(tmp_path)

    assert any("pytest" in p and "drift" in p for p in problems), problems
    assert any("needs_bash" in p for p in problems), problems


def test_shipped_template_covers_every_verification_token():
    problems = check_docs.check_pr_template_verification_tokens()

    assert problems == [], problems


def test_default_branch_refs_reports_missing_skills_on_empty_root(tmp_path):
    problems = check_docs.check_default_branch_refs(tmp_path)

    assert any("skills/" in p and "missing" in p for p in problems), problems


def test_one_raising_check_does_not_mask_later_checks(tmp_path, monkeypatch):
    def boom(root):
        raise ValueError("boom")

    def later(root):
        return ["later problem"]

    monkeypatch.setattr(
        check_docs, "CHECKS", (("boom check", boom), ("later check", later))
    )
    code, lines = check_docs.check(tmp_path)

    assert code == 1
    assert any("boom check" in line and "ValueError" in line for line in lines), lines
    assert any("later problem" in line for line in lines), lines


def test_none_returning_check_is_reported_not_passed(tmp_path, monkeypatch):
    monkeypatch.setattr(check_docs, "CHECKS", (("none check", lambda root: None),))
    code, lines = check_docs.check(tmp_path)
    assert code == 1
    assert any("none check" in line for line in lines), lines


def test_model_map_reports_invalid_role_shape_without_raising(tmp_path):
    _write(tmp_path / "tools/assets/model-panel.json", '{"roles": {"r": 123}}')
    _write(tmp_path / "docs/MODELS.md", "## The shipped panel\n\n| Role | Model |\n|---|---|\n| r | `x` |\n")
    problems = check_docs.check_model_map(tmp_path)
    assert any("invalid shape" in p for p in problems), problems


def test_model_map_reports_nested_role_entry_and_keeps_other_diagnostics(tmp_path):
    _write(
        tmp_path / "tools/assets/model-panel.json",
        '{"roles": {"bad": [["nested"]], "other": "slug-a"}}',
    )
    _write(
        tmp_path / "docs/MODELS.md",
        "## The shipped panel\n\n| Role | Model |\n|---|---|\n| bad | `x` |\n| other | `slug-b` |\n",
    )
    problems = check_docs.check_model_map(tmp_path)
    assert any("entries must be strings" in p and "'bad'" in p for p in problems), problems
    assert any("role 'other'" in p for p in problems), problems


def test_shipped_bot_vocabulary_is_generic(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "Apply the target repository's bot-review gate before merging.\n",
    )
    assert check_docs.check_shipped_bot_vocabulary(tmp_path) == []


def test_shipped_bot_seat_name_fails(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "The Bot-2 run is attested.\n")
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert any("repo-only bot-review vocabulary" in p for p in problems), problems


def test_shipped_bot_ssot_link_fails(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "See docs/agent/bot-reviews.md for the trigger rules.\n",
    )
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert any("repo-only bot-review vocabulary" in p for p in problems), problems


def test_shipped_bot_trigger_handle_fails(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "Post @coderabbitai review once.\n")
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert any("repo-only bot-review vocabulary" in p for p in problems), problems


def test_shipped_bot_vocabulary_ignores_node_modules(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "node_modules" / "pkg" / "README.md",
        "Bot 1 and Bot 2 are local artifacts here.\n",
    )
    assert check_docs.check_shipped_bot_vocabulary(tmp_path) == []


def test_shipped_bot_vocabulary_reports_missing_skills_on_empty_root(tmp_path):
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert any("skills/" in p and "missing" in p for p in problems), problems


def test_shipped_bot_space_form_and_unicode_dash_fail(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "Bot 1 reviewed it.\nBot\u20112 is attested.\nBot\t2 ran.\n",
    )
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert len(problems) == 3, problems


def test_shipped_bot_letter_seat_forms_fail(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "Bot A reviewed it.\nBot-B is attested.\n",
    )
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert len(problems) == 2, problems


def test_shipped_bot_wrapped_letter_seat_forms_fail(tmp_path):
    # The numeric-list marker exclusion stays for digits; a wrapped letter seat
    # followed by punctuation is still a seat name.
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "Bot\nA. reviewed it.\nBot\nB) is attested.\n",
    )
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert len(problems) == 2, problems


def test_shipped_bot_qodo_handle_fails(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "@qodo false positive: intentional.\n")
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert any("repo-only bot-review vocabulary" in p for p in problems), problems


def test_shipped_bot_bare_ssot_reference_fails(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "See ../bot-reviews.md for details.\n")
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert any("repo-only bot-review vocabulary" in p for p in problems), problems


def test_shipped_bot_ignores_lowercase_bot_and_email(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "telegram bot 1 replied; write to dev@qodo.ai.\n",
    )
    assert check_docs.check_shipped_bot_vocabulary(tmp_path) == []


def test_shipped_bot_ignores_vendor_url(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "[Help](https://qodo.ai) and [docs](https://docs.coderabbit.ai).\n",
    )
    assert check_docs.check_shipped_bot_vocabulary(tmp_path) == []


def test_shipped_bot_slash_separated_vendor_name_fails(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "Use Bugbot/Qodo for review.\n")
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert len(problems) == 1, problems


def test_shipped_bot_visible_vendor_name_still_fails(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "Ask CodeRabbit or Qodo first.\n")
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert len(problems) == 1, problems


def test_shipped_bot_absolute_link_to_ssot_fails(tmp_path):
    _write(
        tmp_path / "skills" / "demo" / "SKILL.md",
        "[policy](https://github.com/iap/pstack-hermes/blob/master/docs/agent/bot-reviews.md)\n",
    )
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert len(problems) == 1, problems


def test_shipped_bot_check_is_registered():
    assert any(
        fn is check_docs.check_shipped_bot_vocabulary for _, fn in check_docs.CHECKS
    )


def test_shipped_bot_soft_wrapped_seat_name_fails(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "The Bot\n2 run is attested.\n")
    problems = check_docs.check_shipped_bot_vocabulary(tmp_path)
    assert len(problems) == 1, problems
    assert ":1:" in problems[0], problems


def test_shipped_bot_does_not_join_paragraphs(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "The Bot\n\n2 retries later.\n")
    assert check_docs.check_shipped_bot_vocabulary(tmp_path) == []


def test_shipped_bot_does_not_join_a_list_item(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "Ask the Bot\n- 2 retries are allowed\n")
    assert check_docs.check_shipped_bot_vocabulary(tmp_path) == []


def test_shipped_bot_does_not_join_an_ordered_list_item(tmp_path):
    _write(tmp_path / "skills" / "demo" / "SKILL.md", "Ask the Bot\n1. Check the result.\n")
    assert check_docs.check_shipped_bot_vocabulary(tmp_path) == []


def test_release_packaging_comment_with_apostrophe_still_parses(tmp_path):
    _write(tmp_path / "plugin.json", "{}\n")
    _write(
        tmp_path / ".github" / "workflows" / "release.yml",
        "run: |\n  zip -r pstack-\"${TAG_NAME}\".zip plugin.json # don't remove\n",
    )
    assert check_docs.check_release_sources(tmp_path) == []


def test_release_packaging_quoted_hash_path_is_not_a_comment(tmp_path):
    _write(tmp_path / "plugin.json", "{}\n")
    _write(
        tmp_path / ".github" / "workflows" / "release.yml",
        "run: |\n  zip -r pstack-\"${TAG_NAME}\".zip plugin.json \"#missing\"\n",
    )
    problems = check_docs.check_release_sources(tmp_path)
    assert any("#missing" in item for item in problems)


def test_release_packaging_hash_inside_a_word_is_not_a_comment(tmp_path):
    # bash passes `plugin.json#missing` as one argument; only a `#` at a word
    # boundary starts a comment.
    _write(tmp_path / "plugin.json", "{}\n")
    _write(
        tmp_path / ".github" / "workflows" / "release.yml",
        'run: |\n  zip -r pstack-"${TAG_NAME}".zip plugin.json#missing README.md # trailing comment\n',
    )
    problems = check_docs.check_release_sources(tmp_path)
    assert any("plugin.json#missing" in item for item in problems)
    assert not any("trailing" in item for item in problems)


VALID_IDEA_FORM = """name: Idea
description: Propose an idea or improvement
labels: ["enhancement"]
body:
  - type: markdown
    attributes:
      value: hi
"""


def _issue_template_tree(tmp_path, forms, labels=("bug", "enhancement")):
    palette = "".join(
        f'          ensure "{label}" "A2EEEF" "desc"\n' for label in labels
    )
    _write(
        tmp_path / ".github" / "workflows" / "labels-bootstrap.yml",
        "jobs:\n  create-labels:\n    steps:\n      - run: |\n" + palette,
    )
    for name, content in forms.items():
        _write(tmp_path / ".github" / "ISSUE_TEMPLATE" / name, content)
    return tmp_path


def test_issue_templates_accept_a_valid_form(tmp_path):
    root = _issue_template_tree(
        tmp_path,
        {
            "idea.yml": VALID_IDEA_FORM,
            "config.yml": "blank_issues_enabled: false\n",
        },
    )

    assert check_docs.check_issue_templates(root) == []


def test_issue_templates_flag_duplicate_names(tmp_path):
    root = _issue_template_tree(
        tmp_path,
        {
            "idea.yml": VALID_IDEA_FORM,
            "second.yml": VALID_IDEA_FORM,
        },
    )

    problems = check_docs.check_issue_templates(root)

    assert any("duplicate template name 'Idea'" in problem for problem in problems), problems
    assert any("second.yml" in problem for problem in problems), problems


def test_issue_templates_flag_a_name_of_three_characters_or_less(tmp_path):
    root = _issue_template_tree(
        tmp_path,
        {"idea.yml": VALID_IDEA_FORM.replace("name: Idea", "name: Bug")},
    )

    problems = check_docs.check_issue_templates(root)

    assert any("longer than 3 characters" in problem for problem in problems), problems


def test_issue_templates_flag_missing_description_and_body(tmp_path):
    root = _issue_template_tree(
        tmp_path,
        {"idea.yml": "name: Idea\nlabels: [enhancement]\n"},
    )

    problems = check_docs.check_issue_templates(root)

    assert any("description is required" in problem for problem in problems), problems
    assert any("body must be a non-empty list" in problem for problem in problems), problems


def test_issue_templates_flag_an_undeclared_label(tmp_path):
    root = _issue_template_tree(
        tmp_path,
        {
            "idea.yml": VALID_IDEA_FORM.replace(
                '["enhancement"]', '["enhancement", "idea"]'
            )
        },
    )

    problems = check_docs.check_issue_templates(root)

    assert any(
        "label 'idea' is not declared in .github/workflows/labels-bootstrap.yml" in problem
        for problem in problems
    ), problems


def test_issue_templates_accept_comma_delimited_labels(tmp_path):
    root = _issue_template_tree(
        tmp_path,
        {"idea.yml": VALID_IDEA_FORM.replace('["enhancement"]', '"bug, enhancement"')},
    )

    assert check_docs.check_issue_templates(root) == []


def test_issue_templates_flag_an_undeclared_comma_delimited_label(tmp_path):
    root = _issue_template_tree(
        tmp_path,
        {"idea.yml": VALID_IDEA_FORM.replace('["enhancement"]', '"bug, idea"')},
    )

    problems = check_docs.check_issue_templates(root)

    assert any("label 'idea' is not declared" in problem for problem in problems), problems


def test_issue_templates_flag_a_form_without_required_fields(tmp_path):
    root = _issue_template_tree(tmp_path, {"idea.yml": "name: [unclosed\n"})

    problems = check_docs.check_issue_templates(root)

    assert any("description is required" in problem for problem in problems), problems


def test_issue_templates_accept_block_labels_and_quoted_values(tmp_path):
    form = """name: "Idea"
description: >
  Propose an idea or improvement
labels:
  - bug
  - enhancement
body:
  - type: markdown
    attributes:
      value: hi
"""
    root = _issue_template_tree(tmp_path, {"idea.yml": form})

    assert check_docs.check_issue_templates(root) == []


def test_issue_templates_accept_inline_comments_and_multiline_label_lists(tmp_path):
    idea = """name: Idea # chooser name
description: Propose an idea
labels: [ # existing labels
  "bug",
  "enhancement"
]
body:
  - type: markdown
    attributes:
      value: hi
"""
    bug = """name: Bug report
description: Report a bug
labels: ["bug"] # existing label
body:
  - type: markdown
    attributes:
      value: hi
"""
    root = _issue_template_tree(tmp_path, {"idea.yml": idea, "bug_report.yml": bug})

    assert check_docs.check_issue_templates(root) == []


def test_issue_templates_accept_column_zero_list_items(tmp_path):
    form = """name: Idea
description: Propose an idea
labels:
- enhancement
body:
- type: markdown
  attributes:
    value: hi
"""
    root = _issue_template_tree(tmp_path, {"idea.yml": form})

    assert check_docs.check_issue_templates(root) == []


def test_issue_templates_flag_a_column_zero_undeclared_label(tmp_path):
    form = """name: Idea
description: Propose an idea
labels:
- enhancement
- idea
body:
- type: markdown
  attributes:
    value: hi
"""
    root = _issue_template_tree(tmp_path, {"idea.yml": form})

    problems = check_docs.check_issue_templates(root)

    assert any("label 'idea' is not declared" in problem for problem in problems), problems


def test_issue_templates_accept_a_commented_list_entry(tmp_path):
    form = """name: Idea
description: Propose an idea
labels: ["enhancement"]
body:
- # markdown field
  type: markdown
  attributes:
    value: hi
"""
    root = _issue_template_tree(tmp_path, {"idea.yml": form})

    assert check_docs.check_issue_templates(root) == []


def test_issue_templates_flag_empty_body_forms(tmp_path):
    variants = (
        "body: null",
        "body: {}",
        "body: [] # no fields",
        "body: [\n]",
        "body: [ # no fields\n]",
    )
    for index, body_text in enumerate(variants):
        root = _issue_template_tree(
            tmp_path / str(index),
            {
                "idea.yml": (
                    "name: Idea\n"
                    "description: Propose an idea\n"
                    'labels: ["enhancement"]\n'
                    f"{body_text}\n"
                )
            },
        )

        problems = check_docs.check_issue_templates(root)

        assert any("body must be a non-empty list" in p for p in problems), (
            body_text,
            problems,
        )


def test_issue_templates_flag_an_empty_form(tmp_path):
    root = _issue_template_tree(tmp_path, {"idea.yml": ""})

    problems = check_docs.check_issue_templates(root)

    assert any("name must be a string longer than 3 characters" in p for p in problems), problems
    assert any("description is required" in p for p in problems), problems
    assert any("body must be a non-empty list" in p for p in problems), problems


def test_issue_templates_flag_a_missing_directory(tmp_path):
    problems = check_docs.check_issue_templates(tmp_path)

    assert any(".github/ISSUE_TEMPLATE: missing" in problem for problem in problems), problems


def test_issue_templates_decode_quoted_names_for_duplicates(tmp_path):
    second = VALID_IDEA_FORM.replace("name: Idea", r'name: "\u0049dea"')
    root = _issue_template_tree(
        tmp_path,
        {"idea.yml": VALID_IDEA_FORM, "second.yml": second},
    )

    problems = check_docs.check_issue_templates(root)

    assert any("duplicate template name 'Idea'" in problem for problem in problems), problems


def test_issue_templates_keep_hash_lines_inside_block_scalars(tmp_path):
    form = """name: Idea
description: |-
  # Ideas and improvements
labels: ["enhancement"]
body:
  - type: markdown
    attributes:
      value: hi
"""
    root = _issue_template_tree(tmp_path, {"idea.yml": form})

    assert check_docs.check_issue_templates(root) == []


def test_issue_templates_recognize_quoted_keys(tmp_path):
    form = """name: Idea
description: Propose an idea
"labels": [idea]
body:
  - type: markdown
    attributes:
      value: hi
"""
    root = _issue_template_tree(tmp_path, {"idea.yml": form})

    problems = check_docs.check_issue_templates(root)

    assert any("label 'idea' is not declared" in problem for problem in problems), problems


def test_issue_templates_reject_null_and_non_string_metadata(tmp_path):
    for index, (name_line, description_line) in enumerate(
        (
            ("name: null", "description: null"),
            ("name: 1234", "description: true"),
            ("name: []", "description: {}"),
        )
    ):
        root = _issue_template_tree(
            tmp_path / str(index),
            {
                "idea.yml": (
                    f"{name_line}\n"
                    f"{description_line}\n"
                    'labels: ["enhancement"]\n'
                    "body:\n"
                    "  - type: markdown\n"
                    "    attributes:\n"
                    "      value: hi\n"
                )
            },
        )

        problems = check_docs.check_issue_templates(root)

        assert any(
            "name must be a string longer than 3 characters" in p for p in problems
        ), (name_line, problems)
        assert any("description is required" in p for p in problems), (
            description_line,
            problems,
        )


def test_issue_templates_reject_non_list_body_values(tmp_path):
    for index, body_line in enumerate(("body: hello", "body: {type: markdown}", "body: 1")):
        root = _issue_template_tree(
            tmp_path / str(index),
            {
                "idea.yml": (
                    "name: Idea\n"
                    "description: Propose an idea\n"
                    'labels: ["enhancement"]\n'
                    f"{body_line}\n"
                )
            },
        )

        problems = check_docs.check_issue_templates(root)

        assert any("body must be a non-empty list" in p for p in problems), (
            body_line,
            problems,
        )
