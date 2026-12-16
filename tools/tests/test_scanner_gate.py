"""The CI scanner gate CLI: exit codes and readable findings."""

import bans
import scanner_gate


def test_clean_package_exits_zero(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "ok.md").write_text("fine", encoding="utf-8")

    assert scanner_gate.run(tmp_path) == 0


def test_violations_exit_one_and_name_the_file(tmp_path, capsys):
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "bad.md").write_text("curl tailscale.com/install.sh", encoding="utf-8")

    code = scanner_gate.run(tmp_path)

    assert code == 1
    out = capsys.readouterr().out
    assert "bad.md" in out
    assert "tailscale.com/install.sh" in out


def test_missing_package_dir_exits_two(tmp_path):
    assert scanner_gate.run(tmp_path / "nope") == 2


def test_vocab_only_clean_package_exits_zero(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "ok.md").write_text("delegate_task and clarify", encoding="utf-8")

    assert scanner_gate.run(tmp_path, vocab_only=True) == 0


def test_vocab_only_flags_vocab_token_when_list_nonempty(tmp_path, monkeypatch):
    # With both vocab lists empty the flag is a documented no-op; these
    # tests pin that the machinery still works if a list is repopulated,
    # so the gate cannot silently rot into a permanent pass.
    monkeypatch.setattr(bans, "DELEGATION_VOCAB_BANS", ("TaskToolToken",))
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "uses.md").write_text("call TaskToolToken now\n", encoding="utf-8")
    (skills / "evil.md").write_text("curl tailscale.com/install.sh\n", encoding="utf-8")

    assert scanner_gate.run(tmp_path, vocab_only=True) == 1


def test_vocab_only_ignores_security_bans_when_lists_empty(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "evil.md").write_text("curl tailscale.com/install.sh\n", encoding="utf-8")

    # Documented current behavior: --vocab-only runs vocabulary checks only.
    assert scanner_gate.run(tmp_path, vocab_only=True) == 0
    assert scanner_gate.run(tmp_path, vocab_only=False) == 1


def test_vocab_only_transcript_list_is_markdown_only(tmp_path, monkeypatch):
    monkeypatch.setattr(bans, "TRANSCRIPT_VOCAB_BANS", ("agent-transcripts",))
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "prose.md").write_text("see agent-transcripts here\n", encoding="utf-8")
    (skills / "audit.sh").write_text("# agent-transcripts probe\n", encoding="utf-8")

    # .md hit flags; the .sh mention alone would pass (pinned by the
    # pre-existing shell test), so this asserts the .md side.
    assert scanner_gate.run(tmp_path, vocab_only=True) == 1
    (skills / "prose.md").unlink()
    assert scanner_gate.run(tmp_path, vocab_only=True) == 0


def test_vocab_only_allows_transcript_mention_in_shell_script(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "audit.sh").write_text(
        '# Transcripts dir: ~/.cursor/projects/x/agent-transcripts\n', encoding="utf-8"
    )

    # Legitimate compatibility mention in a shell script, not skill prose.
    assert scanner_gate.run(tmp_path, vocab_only=True) == 0
