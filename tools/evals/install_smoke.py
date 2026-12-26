#!/usr/bin/env python3
"""Installed-user lifecycle test (evals tier 4).

Installs the published package into a throwaway ``HERMES_HOME`` and walks the
whole user lifecycle — install, doctor, remove, reinstall pinned to a commit,
update — asserting the tree at every stop. A profile-level
`pstack-models.json` written into the throwaway home must survive
remove/reinstall/update byte-identical.

This is the only gate that covers the failure class behind #168 (root
``scripts/`` missing from the installed skill view) and #169 (a generated npm
lockfile breaking ``hermes plugins update``). The static gates in ``tools/``
cannot see either: they never install anything.

Usage::

    python tools/evals/install_smoke.py
    python tools/evals/install_smoke.py --ref 08db89f384c8fbf63ece78e6ec8d116dfd7b0aec
    python tools/evals/install_smoke.py --ref <sha> --timeout 1800
    python tools/evals/install_smoke.py --no-lifecycle      # install + doctor only
    python tools/evals/install_smoke.py --validate tools/validate.py --keep

Needs the ``hermes`` CLI on PATH and network access for the clone. No provider
credentials: nothing here runs a model turn.

Exit codes: 0 all steps passed; 1 a step failed; 2 the runner could not start
(no hermes CLI, unusable temp home).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLUGIN_NAME = "pstack"
PANEL_NAME = "pstack-models.json"
# A pinned-install refusal needs both the pin state and a refusal cue. A bare
# "pin"/"pinned" appears in unrelated failures ("pinned dependency", "the pin
# was removed") and must not be classified as the documented refusal.
PINNED_REFUSAL_RE = re.compile(r"Plugin '[^']+' is pinned\b", re.IGNORECASE)


def is_pinned_install_refusal(out: str) -> bool:
    """True only for the refusal sentence hermes actually prints.

    A generic 'pinned' plus '--ref' co-occurrence excuses unrelated failures
    (a pinned dependency, a dirty pin, a suggested retry command), so match
    the refusal itself: ``Plugin '<name>' is pinned...``.
    """
    return bool(PINNED_REFUSAL_RE.search(out or ""))


class StepFailed(Exception):
    """A smoke-test step failed; the message is the user-facing reason."""


def run(
    cmd: list[str], *, env: dict[str, str], timeout: int = 600, allow_fail: bool = False
) -> tuple[int, str]:
    """Run a command. Returns (returncode, combined output).

    A non-zero exit raises StepFailed unless *allow_fail*; callers that tolerate
    failure inspect the code and output themselves.
    """
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError as exc:
        raise StepFailed(f"cannot run {cmd[0]!r}: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise StepFailed(f"{' '.join(cmd)} timed out after {timeout}s") from exc
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0 and not allow_fail:
        tail = out.strip().splitlines()[-12:]
        raise StepFailed(f"{' '.join(cmd)} exited {proc.returncode}:\n  " + "\n  ".join(tail))
    return proc.returncode, out


def cleanup(path: Path) -> None:
    """Remove a temp tree, surviving read-only files (Windows git objects)."""

    def retry(func, target, _exc):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)


def find_installed(home: Path) -> Path:
    """Locate the installed plugin directory, or raise."""
    candidate = home / "plugins" / PLUGIN_NAME
    if (candidate / "plugin.json").is_file():
        return candidate
    for manifest in home.rglob("plugin.json"):
        if manifest.parent.name == PLUGIN_NAME:
            return manifest.parent
    raise StepFailed(f"no installed package found under {home}")


def count_skills(root: Path) -> int:
    return sum(1 for _ in root.glob("skills/*/SKILL.md"))


def _is_generation_member(home: Path, manifest: Path) -> bool:
    """True for hermes' dependency-generation cache of an enabled plugin's source.

    ``hermes`` keeps every enabled plugin as a uv workspace member under
    ``installs/<install>/environments/<generation>/workspace/plugin-sources/<key>``.
    ``plugins remove`` uninstalls the plugin but not that generation: it is
    lease-managed, and ``hermes pm gc`` reclaims it only after a day with no lease.
    For a content-only package the member is metadata-only (nothing importable),
    and the listing check is the authoritative post-remove assertion.
    """
    try:
        parts = manifest.relative_to(home).parts
    except ValueError:
        return False
    # Exactly the member's own manifest: a nested plugin.json under the member
    # is not the generation cache entry and must still be checked.
    return (
        len(parts) == 8
        and parts[0] == "installs"
        and parts[2] == "environments"
        and parts[4] == "workspace"
        and parts[5] == "plugin-sources"
        and parts[7] == "plugin.json"
    )


def assert_absent(home: Path) -> None:
    """No copy of the plugin may survive a remove.

    hermes parks trees a running process held (cache/plugin-pending-delete)
    and stages ``.<name>.remove-*`` directories, so a leftover is recognized
    by its manifest content, not only by a directory literally named pstack.
    The dependency-generation cache (``plugin-sources``) is skipped: it is
    hermes' own lease-managed workspace member, not a loadable copy.
    """
    stale = home / "plugins" / PLUGIN_NAME
    if stale.exists():
        raise StepFailed(f"remove left the install directory behind: {stale}")
    for manifest in home.rglob("plugin.json"):
        if _is_generation_member(home, manifest):
            continue
        if manifest.parent.name == PLUGIN_NAME:
            raise StepFailed(f"remove left a manifest behind: {manifest}")
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("name") == PLUGIN_NAME:
            raise StepFailed(f"remove left a parked copy behind: {manifest}")


def write_panel(home: Path) -> bytes:
    """Write a profile-level setup panel beside config.yaml, as setup-pstack
    does, and return its exact bytes. The panel lives outside the plugin
    tree, so update/remove/reinstall must leave it byte-identical."""
    payload = (
        b'{\n'
        b'  "stack": "github",\n'
        b'  "budget": "large",\n'
        b'  "roles": {"swarm workers": "inherit-parent"}\n'
        b'}\n'
    )
    (home / PANEL_NAME).write_bytes(payload)
    return payload


def assert_panel_survives(home: Path, expected: bytes) -> None:
    """The profile panel must survive plugin remove/update/reinstall intact:
    setup-pstack writes it in the hermes home, outside the package, so a
    lifecycle step that deletes or rewrites it silently discards the user's
    model choices (README 'Update and uninstall')."""
    path = home / PANEL_NAME
    if not path.is_file():
        raise StepFailed(f"lifecycle removed the profile panel {PANEL_NAME}")
    if path.read_bytes() != expected:
        raise StepFailed(f"lifecycle altered the profile panel {PANEL_NAME}")


def listing_contains(entries: object, name: str) -> bool:
    """Tolerant membership test over ``hermes plugins list --json`` output.

    The JSON shape is hermes' business, not ours: accept a list of objects, a
    dict of objects, or any nesting where the plugin name appears as a value.
    """
    if isinstance(entries, str):
        return entries == name
    if isinstance(entries, dict):
        return any(key == name for key in entries) or any(
            listing_contains(value, name) for value in entries.values()
        )
    if isinstance(entries, list):
        return any(listing_contains(entry, name) for entry in entries)
    return False


def _entry_status(entry: dict, name: str) -> bool | None:
    """Enabled status of one listing entry; None when the entry carries none."""
    if entry.get("name") != name:
        return None
    status = entry.get("status")
    if isinstance(status, str) and status.strip():
        return status.strip().lower() == "enabled"
    enabled = entry.get("enabled")
    if isinstance(enabled, bool):
        return enabled
    return None


def listing_status(entries: object, name: str) -> bool | None:
    """Enabled status of *name* in listing output; None when no shape carries one.

    `hermes plugins list --json` rows carry a `status` field; accept a
    boolean `enabled` field too. Unknown shapes stay unknown (None); the
    caller treats that as unverified enablement, never as a pass.
    """
    if isinstance(entries, dict):
        keyed = entries.get(name)
        if isinstance(keyed, dict):
            result = _entry_status({**keyed, "name": name}, name)
            if result is not None:
                return result
        result = _entry_status(entries, name)
        if result is not None:
            return result
        for value in entries.values():
            result = listing_status(value, name)
            if result is not None:
                return result
        return None
    if isinstance(entries, list):
        for entry in entries:
            result = listing_status(entry, name)
            if result is not None:
                return result
    return None


def listed(hermes: str, env: dict[str, str], timeout: int) -> bool | str | None:
    """Listing state of the plugin: True (listed and affirmatively enabled),
    False (absent), "disabled" (listed but disabled), "unverified" (listed
    but the listing carries no status field), or None (listing unusable).

    Absent, disabled, and unverified stay distinct: the post-remove check
    requires exactly False, and only an affirmative status passes install,
    so neither a disabled nor an unverifiable entry can pass either check."""
    rc, out = run(
        [hermes, "plugins", "list", "--json", "--user"],
        env=env,
        timeout=timeout,
        allow_fail=True,
    )
    if rc != 0:
        return None
    starts = [index for index in (out.find("["), out.find("{")) if index >= 0]
    if not starts:
        return None
    try:
        # raw_decode tolerates trailing stderr text after the JSON value.
        parsed, _end = json.JSONDecoder().raw_decode(out[min(starts):])
    except json.JSONDecodeError:
        # Unparsable output is not evidence either way: a log line or
        # traceback mentioning the name must not satisfy the check, and a
        # broken command must not pass the post-remove check either.
        return None
    if not listing_contains(parsed, PLUGIN_NAME):
        return False
    # Present but disabled (dependency consent skipped, Windows long-path
    # admission failure) must not pass as installed, and neither may a
    # listing whose shape carries no status field: presence alone is not
    # affirmative evidence of enablement.
    status = listing_status(parsed, PLUGIN_NAME)
    if status is False:
        return "disabled"
    if status is None:
        return "unverified"
    return True


def assert_tree(installed: Path, expected_skills: int | None) -> dict[str, str]:
    """Structural assertions on the installed tree. Returns facts for the report."""
    facts: dict[str, str] = {}
    if not (installed / "plugin.json").is_file():
        raise StepFailed("installed tree has no plugin.json")

    skills = count_skills(installed)
    if skills == 0:
        raise StepFailed("installed tree ships no skills/*/SKILL.md")
    if expected_skills is not None and skills != expected_skills:
        raise StepFailed(f"installed {skills} skills, source tree has {expected_skills}")
    facts["skills"] = str(skills)

    # #168: the orchestrator's tooling must survive packaging inside
    # skills/poteto-mode/scripts/.
    for rel in ("skills/poteto-mode/scripts/orch", "skills/poteto-mode/scripts/watch-pr"):
        if not (installed / rel).exists():
            raise StepFailed(f"installed tree is missing {rel} (regression class #168)")
    facts["scripts"] = "orch + watch-pr present"

    # #169: the bun lockfile is the only package lock now.
    for rel in ("skills/poteto-mode/scripts/package.json",
                "skills/poteto-mode/scripts/bun.lock"):
        if not (installed / rel).is_file():
            raise StepFailed(f"installed tree is missing {rel} (regression class #169)")
    facts["lockfiles"] = "skills/poteto-mode/scripts/package.json + skills/poteto-mode/scripts/bun.lock"

    if not (installed / "config" / "models.json").is_file():
        raise StepFailed("installed tree is missing config/models.json")
    facts["model_panel"] = "config/models.json present"
    return facts


def installed_commit(installed: Path, timeout: float = 60) -> str:
    """Commit the installed clone sits on, or "" when it is not a git checkout."""
    # A GIT_DIR/GIT_WORK_TREE/GIT_INDEX_FILE exported by a hook or CI step
    # would redirect `git -C` to another repository; scrub GIT_* for this call.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    try:
        out = subprocess.run(
            ["git", "-C", str(installed), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.TimeoutExpired):
            raise StepFailed(f"git rev-parse timed out after {timeout}s in {installed}") from exc
        return ""
    return (out.stdout or "").strip() if out.returncode == 0 else ""


def prepare_unpinned_source(identifier: str, ref: str, dest: Path, timeout: float = 600) -> str:
    """A file:// identifier for a local clone checked out at ``ref``.

    An unpinned ``owner/repo`` install tracks the live default branch, so
    when the lifecycle is pinned to an older commit (a release tag behind
    master) the applied-update step would test the wrong package. Hermes
    accepts a file:// URL and installs that clone's HEAD without pinning,
    which keeps the tested package identical across every step.
    """
    if "://" in identifier or "@" in identifier or ":" in identifier:
        url = identifier  # explicit URL or scp-style SSH target (git@host:owner/repo.git)
    else:
        parts = identifier.split("/")
        url = f"https://github.com/{identifier}.git" if len(parts) == 2 and all(parts) else identifier
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    # Branch (not detached HEAD) at the ref: hermes clones follow the source
    # HEAD, and its update path pulls - a detached HEAD has no tracking branch.
    branch_cmd = ["git", "-C", str(dest), "checkout", "-q", "-b", "smoke-ref", ref]
    for cmd in (["git", "clone", "-q", url, str(dest)], branch_cmd):
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout, check=False)
        if proc.returncode != 0:
            raise StepFailed(f"{' '.join(cmd)} failed: {(proc.stderr or proc.stdout or '').strip()[:200]}")
    return dest.as_uri()


def install(
    hermes: str, env: dict[str, str], identifier: str, ref: str, timeout: int, *, force: bool = False
) -> None:
    cmd = [hermes, "plugins", "install", identifier, "--enable", "--yes-deps"]
    if ref:
        cmd += ["--ref", ref]
    if force:
        cmd += ["--force"]
    run(cmd, env=env, timeout=timeout)


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{value!r} is not an integer") from exc
    if number <= 0:
        raise argparse.ArgumentTypeError(f"{value!r} must be > 0")
    return number


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--hermes", default="hermes", help="hermes executable (default: hermes)")
    ap.add_argument(
        "--identifier", default="iap/pstack", help="install target: owner/repo or Git URL"
    )
    ap.add_argument("--ref", default="", help="pin every install to one 40-character commit SHA")
    ap.add_argument(
        "--validate", default="", help="path to tools/validate.py to run against the installed tree"
    )
    ap.add_argument(
        "--no-lifecycle", action="store_true", help="stop after install + doctor + assertions"
    )
    ap.add_argument("--keep", action="store_true", help="keep the temp HERMES_HOME for inspection")
    ap.add_argument(
        "--timeout",
        type=_positive_int,
        default=1800,
        help="per-step subprocess timeout in seconds (default: 1800)",
    )
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    hermes = shutil.which(args.hermes)
    if hermes is None:
        print(f"install-smoke: cannot find {args.hermes!r} on PATH", file=sys.stderr)
        return 2

    expected = count_skills(ROOT)
    if not expected:
        print("install-smoke: the source checkout ships no skills; refusing", file=sys.stderr)
        return 2
    # The installed target can be a --ref different from this checkout, so
    # the exact count is only asserted when installing the local tree.
    expected_for_assert = None if args.ref else expected
    tmp = Path(tempfile.mkdtemp(prefix="pstack-install-smoke-"))
    home = tmp / "home"
    try:
        home.mkdir(parents=True)
    except OSError:
        cleanup(tmp)
        raise
    env = {
        **os.environ,
        "HERMES_HOME": str(home),
        "NO_COLOR": "1",
        # Never let a git/GCM credential prompt hang a non-interactive run.
        "GIT_TERMINAL_PROMPT": "0",
        "GCM_INTERACTIVE": "never",
    }
    facts: dict[str, str] = {}
    steps = ["install", "doctor"]
    if not args.no_lifecycle:
        steps += ["remove", "reinstall", "update", "unpinned-update"]
    if args.validate:
        steps.append("validate")
    total = len(steps)
    step = iter(range(1, total + 1))

    try:
        print(f"[{next(step)}/{total}] install {args.identifier}{' @ ' + args.ref[:8] if args.ref else ''}")
        install(hermes, env, args.identifier, args.ref, args.timeout)
        installed = find_installed(home)
        facts.update(assert_tree(installed, expected_for_assert))
        listing = listed(hermes, env, args.timeout)
        if listing is not True:
            reason = (
                "listing unreadable"
                if listing is None
                else "listed but disabled"
                if listing == "disabled"
                else "listed but enablement unverified (no status field)"
                if listing == "unverified"
                else "not listed"
            )
            raise StepFailed(f"plugin is {reason} after install")

        print(f"[{next(step)}/{total}] hermes plugins doctor --ci")
        doctor = run(
            [hermes, "plugins", "doctor", PLUGIN_NAME, "--ci"], env=env, timeout=args.timeout
        )[1]
        facts["doctor"] = next(
            (ln.strip() for ln in doctor.splitlines() if "manifest:" in ln), "ok"
        )

        if args.no_lifecycle:
            print("[skipped] lifecycle (--no-lifecycle)")
        else:
            # The pin is only needed for the reinstall step.
            pinned_ref = args.ref or installed_commit(installed, args.timeout)
            if not pinned_ref:
                raise StepFailed(
                    "installed tree is not a git checkout, so there is no commit to re-pin; "
                    "pass --ref <sha> explicitly"
                )
            panel = write_panel(home)
            print(f"[{next(step)}/{total}] remove {PLUGIN_NAME}")
            run([hermes, "plugins", "remove", PLUGIN_NAME], env=env, timeout=args.timeout)
            assert_absent(home)
            assert_panel_survives(home, panel)
            listing = listed(hermes, env, args.timeout)
            if listing is not False:
                reason = "listing unreadable" if listing is None else "still listed"
                raise StepFailed(f"plugin is {reason} after remove")
            facts["remove"] = "directory and listing entry gone"
            facts["panel_after_remove"] = "profile panel survived remove"

            print(f"[{next(step)}/{total}] reinstall pinned @ {pinned_ref[:8]}")
            install(hermes, env, args.identifier, pinned_ref, args.timeout)
            facts.update(assert_tree(find_installed(home), expected_for_assert))
            assert_panel_survives(home, panel)
            run([hermes, "plugins", "doctor", PLUGIN_NAME, "--ci"], env=env, timeout=args.timeout)
            facts["reinstall"] = f"pinned at {pinned_ref[:8]}"

            print(f"[{next(step)}/{total}] hermes plugins update")
            rc, out = run(
                [hermes, "plugins", "update", PLUGIN_NAME],
                env=env,
                timeout=args.timeout,
                allow_fail=True,
            )
            if rc != 0:
                if not is_pinned_install_refusal(out):
                    tail = out.strip().splitlines()[-6:]
                    raise StepFailed(
                        "update failed without the documented pinned-install reason:\n  "
                        + "\n  ".join(tail)
                    )
                facts["update"] = "refused, pinned install (documented)"
            else:
                facts["update"] = "applied"
            run([hermes, "plugins", "doctor", PLUGIN_NAME, "--ci"], env=env, timeout=args.timeout)
            facts.update(assert_tree(find_installed(home), expected_for_assert))
            assert_panel_survives(home, panel)
            facts["panel_after_refused_update"] = "profile panel survived refused pinned update"

            # The pinned reinstall above makes update refuse, which proves
            # nothing about panel survival across an applied update. A
            # --force reinstall without --ref keeps the pin, so remove first,
            # then install unpinned and exercise the succeeding update path.
            print(f"[{next(step)}/{total}] reinstall unpinned + hermes plugins update")
            run([hermes, "plugins", "remove", PLUGIN_NAME], env=env, timeout=args.timeout)
            assert_absent(home)
            assert_panel_survives(home, panel)
            unpinned_id = args.identifier
            if args.ref:
                unpinned_id = prepare_unpinned_source(
                    args.identifier, args.ref, tmp / "unpinned-src", timeout=args.timeout
                )
            install(hermes, env, unpinned_id, "", args.timeout)
            if args.ref and installed_commit(find_installed(home), args.timeout) != args.ref:
                raise StepFailed("unpinned reinstall did not land on the pinned ref commit")
            facts.update(assert_tree(find_installed(home), expected_for_assert))
            _rc, _out = run(
                [hermes, "plugins", "update", PLUGIN_NAME], env=env, timeout=args.timeout
            )
            # An update can exit 0 yet leave a broken tree; re-assert it.
            facts.update(assert_tree(find_installed(home), expected_for_assert))
            assert_panel_survives(home, panel)
            facts["panel_survival"] = (
                "profile panel byte-identical after remove/reinstall/refused-update/applied-update"
            )

        if args.validate:
            print(f"[{next(step)}/{total}] validate.py --require-gold against the installed tree")
            # validate.py locates the hermes loader under HERMES_HOME/hermes-agent;
            # the throwaway smoke home has no checkout, so restore the caller's
            # home (or drop the override so its platform default applies).
            validate_env = dict(env)
            caller_home = os.environ.get("HERMES_HOME")
            if caller_home:
                validate_env["HERMES_HOME"] = caller_home
            else:
                validate_env.pop("HERMES_HOME", None)
            out = run(
                [
                    sys.executable,
                    args.validate,
                    "--package",
                    str(find_installed(home)),
                    "--require-gold",
                ],
                env=validate_env,
                timeout=args.timeout,
            )[1]
            facts["gold"] = next(
                (ln.strip() for ln in out.splitlines() if "skill_count" in ln), "passed"
            )
    except StepFailed as exc:
        print(f"\nFAIL {exc}", file=sys.stderr)
        print(f"     temp home: {home}{'' if args.keep else ' (removed)'}", file=sys.stderr)
        if not args.keep:
            cleanup(tmp)
        return 1
    except BaseException:
        # An unexpected failure (or Ctrl-C) must not leave the throwaway home
        # behind; --keep is the explicit way to preserve it.
        if not args.keep:
            cleanup(tmp)
        raise

    print("\nPASS install lifecycle")
    for key, value in facts.items():
        print(f"  {key}: {value}")
    if args.keep:
        print(f"  home: {home}")
    else:
        cleanup(tmp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
