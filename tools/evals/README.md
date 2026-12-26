# Installed-user lifecycle test (#194)

`install_smoke.py` is the tier-4 check that installs the published package
into a throwaway `HERMES_HOME` with Hermes' default install scanning, runs
`hermes plugins doctor --ci`, asserts the
shipped tree (skill count equals the source checkout,
`skills/poteto-mode/scripts/` with `orch` + `watch-pr`, `package.json` +
`bun.lock`, `config/models.json`), then `plugins remove` and asserts the
directory and listing entry are gone, reinstalls pinned to the installed
commit, and runs `plugins update` (a documented pinned-install refusal counts
as a pass) - re-asserting the tree after each stop. A profile-level
`pstack-models.json` written into the throwaway home must survive
remove/reinstall/update byte-identical. The `install-smoke` workflow runs
this against a pinned hermes build weekly, on manual dispatch, and as a
release gate (`release.yml` calls it with the tagged commit; `publish`
needs it). It catches the class behind
#168 and #169, which no static gate can see. It needs the `hermes` CLI and
network access for the clone; no provider credentials.

The behavioral eval harness and its packs live in
[iap/pstack-hermes-eval](https://github.com/iap/pstack-hermes-eval), so a
plugin install never carries a corpus of deliberately hostile strings.

## Run

```sh
uv run --frozen python tools/evals/install_smoke.py                # full lifecycle: install, remove, reinstall, update
uv run --frozen python tools/evals/install_smoke.py --timeout 1800 # per-step timeout (default 1800 s, must be > 0)
uv run --frozen python tools/evals/install_smoke.py --no-lifecycle # install + doctor only
uv run --frozen python tools/evals/install_smoke.py --ref <sha>    # pin every install (needed when the tree is not a git checkout)
uv run --frozen python tools/evals/install_smoke.py --validate tools/validate.py --keep
uv run --frozen pytest -q tools/tests/test_install_smoke.py
```

The default install target is `iap/pstack` (`--identifier` override). On
Windows, point `TEMP`/`TMP` at a short directory first: the throwaway home
lives under `%TEMP%`, and deep paths can exceed the Windows limit during
admission sync, leaving the plugin installed but disabled (the smoke now
fails on that state instead of passing silently). The `--validate` step is
the one boundary exception: `validate.py` discovers its loader (and the
`hermes` binary for its read-only doctor stage) under the caller's
`HERMES_HOME`, the staged package copy it checks lives in a temp dir, and
the install lifecycle steps themselves stay in the throwaway home.
