#!/usr/bin/env python3
"""Eval pack tooling (#312): manifest-pinned, hash-verified case packs.

A pack lives at tools/evals/packs/<pack>/ with manifest.json + cases/*.json.
`build` runs only on a maintainer machine with network access: it fetches
selected rows from the Hugging Face datasets-server (stdlib urllib, injectable
for tests), pins the 40-char revision, and writes cases + hashed manifest.
`verify` is fully offline: schema, revision/license rules, per-file sha256,
strict file-set equality, `hf-<pack>-<n>` id namespacing, and run.validate_case.

Trust boundary: build is maintainer-invoked against rows the maintainer
selected; cases (including protected tests) execute locally when the
maintainer runs the pack. Treat an unverified or foreign pack as untrusted
code, not data — `verify` proves snapshot integrity, not content safety.

Zero runtime dependencies by design (matching pyproject): the fetcher is
injected so tests never touch the network, and verify/run never fetch.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import run as eval_run  # noqa: E402

PACKS_DIR = Path(__file__).resolve().parent / "packs"
REVISION_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
PACK_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
CASE_ID_RE = re.compile(r"^hf-([a-z0-9][a-z0-9-]*)-(\d+)$")
DATASET_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$"
)
# CC-BY-4.0 added for deepset/prompt-injections (#316): its dataset card
# license is cc-by-4.0 (the issue text said Apache-2.0); attribution travels
# in the pack manifest `dataset` + this repo's pack README.
LICENSES = {"MIT", "Apache-2.0", "CC-BY-4.0"}
DATASETS_SERVER = "https://datasets-server.huggingface.co"
# One row of JSON is small; cap the read so a hostile server cannot stream
# an endless body (the socket timeout resets per chunk, not per response).
_MAX_FETCH_BYTES = 8 * 1024 * 1024
MANIFEST_NAME = "manifest.json"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(payload: object) -> bytes:
    return (json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _safe_relpath(pack_dir: Path, rel: str) -> Path | None:
    """Resolve a manifest path inside the pack, or None when it escapes."""
    if not isinstance(rel, str) or not rel or "\\" in rel:
        return None
    try:
        candidate = (pack_dir / rel).resolve()
    except (OSError, ValueError):
        # e.g. an embedded NUL from JSON: a problem entry, never a crash.
        return None
    try:
        candidate.relative_to(pack_dir.resolve())
    except (OSError, ValueError):
        return None
    return candidate


def validate_manifest(manifest: object, pack_dir: Path) -> list[str]:
    """Offline manifest validation: schema, pins, license, file entries."""
    problems: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest is not a JSON object"]
    pack = manifest.get("pack")
    if not isinstance(pack, str) or not PACK_NAME_RE.fullmatch(pack):
        problems.append(f"manifest pack {pack!r} is not a valid pack name")
    elif pack != pack_dir.name:
        problems.append(f"manifest pack {pack!r} != directory name {pack_dir.name!r}")
    dataset = manifest.get("dataset")
    if not isinstance(dataset, str) or not DATASET_RE.fullmatch(dataset):
        problems.append(f"manifest dataset {dataset!r} is not owner/name")
    revision = manifest.get("revision")
    if not isinstance(revision, str) or not REVISION_RE.fullmatch(revision):
        problems.append(
            f"manifest revision {revision!r} must be a pinned 40-char lowercase SHA"
        )
    license_name = manifest.get("license")
    if not isinstance(license_name, str) or license_name not in LICENSES:
        problems.append(f"manifest license {license_name!r} is not allowlisted {sorted(LICENSES)}")
    built_at = manifest.get("built_at")
    built_at_valid = isinstance(built_at, str) and built_at.endswith("Z")
    if built_at_valid:
        try:
            datetime.fromisoformat(built_at)
        except ValueError:
            built_at_valid = False
    if not built_at_valid:
        problems.append(f"manifest built_at {built_at!r} must be ISO-8601 UTC with Z")
    for field in ("config", "split"):
        value = manifest.get(field)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"manifest {field} {value!r} must be a non-empty string")
    rows = manifest.get("rows")
    if (
        not isinstance(rows, list)
        or not rows
        or not all(type(r) is int and r >= 0 for r in rows)
    ):
        problems.append("manifest rows must be a non-empty list of non-negative indices")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        problems.append("manifest files must be a non-empty list")
        return problems
    seen_paths: set[str] = set()
    for entry in files:
        if not isinstance(entry, dict):
            problems.append(f"manifest file entry {entry!r} is not an object")
            continue
        rel = entry.get("path")
        sha = entry.get("sha256")
        if _safe_relpath(pack_dir, rel if isinstance(rel, str) else "") is None:
            problems.append(f"manifest file path {rel!r} escapes the pack")
            continue
        if rel in seen_paths:
            problems.append(f"manifest file path {rel!r} listed twice")
        seen_paths.add(rel)
        if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha):
            problems.append(f"manifest file {rel!r} sha256 is malformed")
    return problems


def verify_pack(pack_dir: Path) -> list[str]:
    """Fully offline verification of one pack directory.

    All reads stay inside the pack: a symlinked manifest or case file
    pointing outside is refused rather than followed.
    """
    raw_manifest = pack_dir / MANIFEST_NAME
    if eval_run._is_link(raw_manifest):
        return [f"{pack_dir}: manifest.json is a symlink; refusing to follow it"]
    manifest_path = _safe_relpath(pack_dir, MANIFEST_NAME)
    if manifest_path is None or not manifest_path.is_file():
        return [f"{pack_dir}: manifest.json missing or not a plain file inside the pack"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{pack_dir}: manifest unreadable: {exc}"]
    problems = validate_manifest(manifest, pack_dir)
    if problems:
        return [f"{pack_dir.name}: {p}" for p in problems]

    pack = manifest["pack"]
    listed = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    on_disk: set[str] = set()
    # A pack is a flat snapshot of regular files: any symlink or junction in it
    # could hand a later consumer content that is outside the verified set.
    def _walk_error(exc: OSError) -> None:
        problems.append(f"{pack}: unreadable directory: {exc}")

    for dirpath, dirnames, filenames in os.walk(
        pack_dir, onerror=_walk_error, followlinks=False
    ):
        base = Path(dirpath)
        for name in list(dirnames):
            entry = base / name
            if eval_run._is_link(entry):
                problems.append(
                    f"{pack}: {entry.relative_to(pack_dir).as_posix()} is a link; refusing"
                )
                dirnames.remove(name)  # never descend into it
        for name in filenames:
            entry = base / name
            rel = entry.relative_to(pack_dir).as_posix()
            if eval_run._is_link(entry):
                problems.append(f"{pack}: {rel} is a link; refusing")
            elif rel != MANIFEST_NAME:
                on_disk.add(rel)
    for rel in sorted(set(listed) - on_disk):
        problems.append(f"{pack}: listed file {rel} is missing")
    for rel in sorted(on_disk - set(listed)):
        problems.append(f"{pack}: unlisted file {rel} present")
    case_ids: list[str] = []
    for rel, expected_sha in sorted(listed.items()):
        path = _safe_relpath(pack_dir, rel)
        if path is None or not path.is_file():
            # The inventory walk saw it, so it was a file a moment ago:
            # it changed under us. Fail closed instead of skipping it.
            problems.append(f"{pack}: listed file {rel} is not a plain file inside the pack")
            continue
        try:
            actual = _sha256(path.read_bytes())
        except OSError as exc:
            problems.append(f"{pack}: {rel} unreadable: {exc}")
            continue
        if actual != expected_sha:
            problems.append(f"{pack}: {rel} sha256 mismatch")
    cases_dir = pack_dir / "cases"
    case_paths = sorted(cases_dir.glob("*.json")) if cases_dir.is_dir() and not eval_run._is_link(cases_dir) else []
    for case_path in case_paths:
        contained = _safe_relpath(pack_dir, f"cases/{case_path.name}")
        if contained is None or eval_run._is_link(case_path):
            problems.append(f"{pack}: case {case_path.name} is not a plain file inside the pack")
            continue
        try:
            case = json.loads(contained.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"{pack}: case {case_path.name} unreadable: {exc}")
            continue
        problem = eval_run.validate_case(case)
        if problem:
            problems.append(f"{pack}: case {case_path.name}: {problem}")
            continue
        case_id = case["id"]
        match = CASE_ID_RE.fullmatch(case_id)
        if not match or match.group(1) != pack:
            problems.append(f"{pack}: case id {case_id!r} is not hf-{pack}-<n>")
        if case_id != case_path.stem:
            problems.append(
                f"{pack}: case id {case_id!r} does not match file name {case_path.name}"
            )
        case_ids.append(case_id)
    duplicates = sorted({cid for cid in case_ids if case_ids.count(cid) > 1})
    for cid in duplicates:
        problems.append(f"{pack}: duplicate case id {cid}")
    listed_cases = {rel for rel in listed if rel.startswith("cases/")}
    if listed_cases != {f"cases/{p.name}" for p in case_paths}:
        problems.append(f"{pack}: manifest cases/ entries do not match case files on disk")
    rows_declared = manifest.get("rows")
    if isinstance(rows_declared, list) and len(listed_cases) != len(rows_declared):
        problems.append(
            f"{pack}: manifest lists {len(listed_cases)} case(s) for {len(rows_declared)} row(s)"
        )
    if not listed_cases:
        problems.append(f"{pack}: manifest lists no cases")
    return problems


def verify_all(packs_dir: Path = PACKS_DIR) -> list[str]:
    # A missing packs root is a caller typo, not an empty success.
    # Private work dirs (name starts with ".") are build scratch, never packs.
    if not packs_dir.is_dir():
        return [f"{packs_dir}: packs directory not found"]
    problems: list[str] = []
    for pack_dir in sorted(
        p for p in packs_dir.iterdir() if p.is_dir() and not p.name.startswith(".")
    ):
        if eval_run._is_link(pack_dir):
            # build and `verify --pack` both refuse a symlinked destination;
            # verifying through one would hash a pack outside the root.
            problems.append(f"{pack_dir}: pack directory is a symlink; refusing")
            continue
        problems.extend(verify_pack(pack_dir))
    return problems


_WORK_MAX_AGE_S = 7 * 24 * 3600


def _sweep_work_root(work_root: Path, packs_dir: Path) -> None:
    """Drop abandoned staging trees older than a week.

    A ``<pack>-backup-<pid>`` directory is the only copy of its pack after an
    interrupted swap, and its mtime is inherited from the renamed pack, so it
    is never aged out while the pack directory is missing.
    """
    if not work_root.is_dir():
        return
    now = time.time()
    for child in work_root.iterdir():
        try:
            stale = now - child.stat().st_mtime > _WORK_MAX_AGE_S
        except OSError:
            continue
        if not stale:
            continue
        backup = re.fullmatch(r"(.+)-backup-\d+", child.name)
        if backup:
            if not (packs_dir / backup.group(1)).exists():
                continue
        elif not re.fullmatch(r".+-staging-[^/\\]+", child.name):
            continue
        if eval_run._is_link(child):
            try:
                child.unlink()
            except OSError:
                pass
        elif child.is_dir():
            shutil.rmtree(child, ignore_errors=True)


def _carry_modes(old_pack: Path, new_pack: Path) -> None:
    """Restrict regenerated paths to no broader than their previous modes.

    Rebuilding under umask 022 must not widen an owner-only (0700) pack or
    0600 sidecars: copy each existing path's mode onto its replacement
    (min of old/new), defaulting new paths to the pack root's old mode.
    """
    if not old_pack.is_dir():
        return
    import stat as _stat

    def _mode(path: Path) -> int:
        return _stat.S_IMODE(path.stat().st_mode)

    for old_path in [old_pack, *sorted(old_pack.rglob("*"))]:
        rel = old_path.relative_to(old_pack)
        new_path = new_pack / rel if str(rel) != "." else new_pack
        if new_path.exists():
            try:
                current = _mode(new_path)
                target = _mode(old_path) & current
                if target != current:
                    new_path.chmod(target)
            except OSError:
                pass
    # Paths only in the rebuilt pack keep their umask mode unless restricted to
    # the old pack root's mode (the documented default for new paths).
    root_mode = _mode(old_pack)
    for new_path in [new_pack, *sorted(new_pack.rglob("*"))]:
        rel = new_path.relative_to(new_pack)
        old_path = old_pack / rel if str(rel) != "." else old_pack
        if old_path.exists():
            continue
        try:
            current = _mode(new_path)
            target = root_mode & current
            if target != current:
                new_path.chmod(target)
        except OSError:
            pass


def default_fetch_rows(dataset: str, revision: str, config: str, split: str,
                       rows: list[int], opener=None) -> list[dict]:
    """Fetch selected rows from the HF datasets-server (maintainer-side only).

    Fails closed on provenance: the response must carry X-Revision equal
    to the pinned SHA. A missing header means the server did not pin the
    revision for this request, so the rows cannot be attributed to it.
    """
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    fetched: list[dict] = []
    if not config or not split:
        raise RuntimeError(
            "datasets-server rows need --config and --split (empty values are unusable requests)"
        )
    for index in rows:
        query = urllib.parse.urlencode(
            {"dataset": dataset, "config": config, "split": split, "offset": index, "length": 1}
        )
        request = urllib.request.Request(
            f"{DATASETS_SERVER}/rows?{query}",
            headers={"Accept": "application/json"},
        )
        try:
            with open_fn(request, timeout=60) as response:
                server_revision = response.headers.get("X-Revision") if response.headers else None
                raw = response.read(_MAX_FETCH_BYTES + 1)
                if len(raw) > _MAX_FETCH_BYTES:
                    raise RuntimeError(
                        f"datasets-server response exceeds {_MAX_FETCH_BYTES} bytes for {dataset}@{index}; refusing"
                    )
                payload = json.loads(raw.decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"datasets-server fetch failed for {dataset}@{index}: {exc}") from exc
        if server_revision != revision:
            raise RuntimeError(
                f"datasets-server revision {server_revision!r} != pinned {revision!r}; refusing"
            )
        rows_in_payload = payload.get("rows") if isinstance(payload, dict) else None
        if (
            not isinstance(rows_in_payload, list)
            or len(rows_in_payload) != 1
            or not isinstance(rows_in_payload[0], dict)
            or "row" not in rows_in_payload[0]
        ):
            raise RuntimeError(f"datasets-server returned no single row for {dataset}@{index}")
        entry = rows_in_payload[0]
        if entry.get("row_idx") != index:
            raise RuntimeError(
                f"datasets-server returned row_idx {entry.get('row_idx')!r} for requested {index}; refusing"
            )
        fetched.append(entry["row"])
    return fetched


def build_pack(pack: str, dataset: str, revision: str, license_name: str,
               rows: list[int], packs_dir: Path = PACKS_DIR, config: str = "default",
               split: str = "train", transform=None, fetch_rows=None) -> Path:
    """Fetch selected rows, transform to cases, write pack + hashed manifest.

    transform(row, seq) -> case dict; default is pass-through (rows that
    already carry id/prompt/expect). Fetcher is injectable for tests.
    """
    if not PACK_NAME_RE.fullmatch(pack):
        raise ValueError(f"invalid pack name {pack!r}")
    if not REVISION_RE.fullmatch(revision or ""):
        raise ValueError(f"revision {revision!r} must be a pinned 40-char lowercase SHA")
    if license_name not in LICENSES:
        raise ValueError(f"license {license_name!r} is not allowlisted {sorted(LICENSES)}")
    if not rows or not all(isinstance(r, int) and not isinstance(r, bool) and r >= 0 for r in rows):
        raise ValueError("rows must be non-empty non-negative integer indices")
    if not isinstance(dataset, str) or not DATASET_RE.fullmatch(dataset):
        raise ValueError(f"dataset {dataset!r} is not owner/name")
    if not isinstance(config, str) or not config.strip():
        raise ValueError(f"config {config!r} must be a non-empty string")
    if not isinstance(split, str) or not split.strip():
        raise ValueError(f"split {split!r} must be a non-empty string")
    fetch = fetch_rows or default_fetch_rows
    fetched = fetch(dataset, revision, config, split, rows)
    if len(fetched) != len(rows):
        raise ValueError(
            f"fetcher returned {len(fetched)} row(s) for {len(rows)} requested; refusing short pack"
        )
    if transform is None:
        transform = lambda row, _seq: row  # noqa: E731 - trivial default hook
    # Stage everything in memory first: a transform/validation failure must
    # never leave a half-written pack whose manifest points at new cases
    # (or stale cases from a previous build with more rows).
    staged_cases: list[tuple[str, bytes]] = []
    for seq, row in enumerate(fetched, start=1):
        case = transform(row, seq)
        case_id = f"hf-{pack}-{seq}"
        case = {**case, "id": case_id}
        problem = eval_run.validate_case(case)
        if problem:
            raise ValueError(f"transformed case {seq} invalid: {problem}")
        staged_cases.append((f"cases/{case_id}.json", _json_bytes(case)))
    pack_dir = packs_dir / pack
    work_root = packs_dir / ".hf-pack-work"
    if eval_run._is_link(work_root):
        raise ValueError(f"pack work root {work_root} is a symlink; refusing")
    if not pack_dir.exists():
        # Interrupted-swap recovery: restore the stranded snapshot from the
        # work dir BEFORE collecting sidecars, so its files are preserved.
        # Match the exact backup name (a pack may itself be named
        # "demo-backup-9") and restore the newest one.
        backup_re = re.compile(rf"^{re.escape(pack)}-backup-\d+$")
        orphans = []
        if work_root.is_dir():
            for orphan in work_root.iterdir():
                if (
                    backup_re.fullmatch(orphan.name)
                    and orphan.is_dir()
                    and not eval_run._is_link(orphan)
                ):
                    try:
                        orphans.append((orphan.stat().st_mtime, orphan))
                    except OSError:
                        continue
        if orphans:
            orphans.sort(reverse=True)
            orphans[0][1].replace(pack_dir)
    _sweep_work_root(work_root, packs_dir)
    cases_dir = pack_dir / "cases"
    if eval_run._is_link(pack_dir) or eval_run._is_link(cases_dir):
        raise ValueError(f"pack destination {pack_dir} or its cases/ is a symlink; refusing")
    for existing in cases_dir.glob("*.json") if cases_dir.is_dir() else []:
        if eval_run._is_link(existing) or _safe_relpath(pack_dir, f"cases/{existing.name}") is None:
            raise ValueError(f"existing case file {existing} escapes the pack; refusing")
    # Preserve non-case files a maintainer placed in the pack (e.g. fixtures/
    # sidecars) in the new inventory instead of orphaning them unlisted.
    # Policy: symlinked sidecars are refused (never read through), and any
    # path resolving outside the pack refuses — both before any write.
    preserved: list[tuple[str, bytes]] = []
    if pack_dir.is_dir():
        for path in sorted(pack_dir.rglob("*")):
            rel = path.relative_to(pack_dir).as_posix()
            if rel == MANIFEST_NAME or rel.startswith("cases/"):
                continue
            if eval_run._is_link(path):
                raise ValueError(f"sidecar {path} is a symlink; refusing to read through it")
            if not path.is_file():
                continue
            if _safe_relpath(pack_dir, rel) is None:
                raise ValueError(f"sidecar {path} escapes the pack; refusing")
            data = path.read_bytes()
            preserved.append((rel, data))
    files: list[dict] = []
    for rel, data in staged_cases:
        files.append({"path": rel, "sha256": _sha256(data)})
    for rel, data in preserved:
        files.append({"path": rel, "sha256": _sha256(data)})
    manifest = {
        "pack": pack,
        "dataset": dataset,
        "revision": revision,
        "license": license_name,
        "built_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "config": config,
        "split": split,
        "rows": list(rows),
        "files": sorted(files, key=lambda e: e["path"]),
    }
    problems = validate_manifest(manifest, pack_dir)
    if problems:
        raise ValueError(f"built manifest invalid: {problems}")
    # Publish atomically: build the complete replacement in a private work
    # dir on the same filesystem (outside pack discovery), verify it there,
    # then swap. A failure before the swap leaves the previous pack intact;
    # the swap rolls back on error. An interrupted swap strands the old
    # pack at the backup path; the next build restores it first.
    import tempfile

    packs_dir.mkdir(parents=True, exist_ok=True)
    # Re-check right before use: the earlier check and this creation must not
    # be separable by a swap to a symlink.
    if eval_run._is_link(work_root):
        raise ValueError(f"pack work root {work_root} is a symlink; refusing")
    work_root.mkdir(parents=True, exist_ok=True)
    staging_root = Path(tempfile.mkdtemp(prefix=f"{pack}-staging-", dir=work_root))
    staging = staging_root / pack
    staging.mkdir(parents=True)
    backup: Path | None = None
    try:
        staged_cases_dir = staging / "cases"
        staged_cases_dir.mkdir(parents=True)
        for rel, data in staged_cases:
            (staging / rel).parent.mkdir(parents=True, exist_ok=True)
            (staging / rel).write_bytes(data)
        for rel, data in preserved:
            dest = staging / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        (staging / MANIFEST_NAME).write_bytes(_json_bytes(manifest))
        _carry_modes(pack_dir, staging)
        post = verify_pack(staging)
        if post:
            raise ValueError(f"built pack does not verify: {post}")
        if pack_dir.exists():
            backup = work_root / f"{pack}-backup-{os.getpid()}"
            pack_dir.replace(backup)
        try:
            staging.replace(pack_dir)
        except OSError:
            if backup is not None and backup.exists():
                backup.replace(pack_dir)
            raise
        staging = None
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
    finally:
        if staging_root.exists():
            shutil.rmtree(staging_root, ignore_errors=True)
        try:
            work_root.rmdir()
        except OSError:
            pass
    return pack_dir


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--packs-dir", default=str(PACKS_DIR))
    sub = ap.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify", help="offline pack verification")
    verify.add_argument("--pack", default="", help="single pack name (default: all)")
    build = sub.add_parser("build", help="fetch + write a pack (network; maintainer only)")
    build.add_argument("--pack", required=True)
    build.add_argument("--dataset", required=True)
    build.add_argument("--revision", required=True, help="pinned 40-char SHA (never main/latest)")
    build.add_argument("--license", required=True, choices=sorted(LICENSES))
    build.add_argument("--rows", required=True, help="comma-separated row indices")
    build.add_argument("--config", default="")
    build.add_argument("--split", default="")
    # Also accepted after the subcommand (docs show it there); SUPPRESS keeps
    # the top-level default when the option is absent.
    for parser in (verify, build):
        parser.add_argument(
            "--packs-dir", default=argparse.SUPPRESS, help="pack root (default: tools/evals/packs)"
        )
    args = ap.parse_args(argv)

    packs_dir = Path(args.packs_dir)
    if args.command == "verify":
        if args.pack:
            if not PACK_NAME_RE.fullmatch(args.pack):
                print(f"hf-pack: invalid pack name {args.pack!r}", file=sys.stderr)
                return 2
            resolved_root = packs_dir.resolve()
            pack_dir = (resolved_root / args.pack).resolve()
            if not pack_dir.is_relative_to(resolved_root):
                print(f"hf-pack: pack {args.pack!r} escapes the packs root", file=sys.stderr)
                return 2
            problems = verify_pack(pack_dir)
        else:
            problems = verify_all(packs_dir)
        for problem in problems:
            print(f"hf-pack: {problem}", file=sys.stderr)
        if problems:
            return 1
        print("hf-pack: verify OK")
        return 0
    try:
        rows = [int(part) for part in args.rows.split(",") if part.strip()]
    except ValueError:
        print(f"hf-pack: --rows {args.rows!r} must be comma-separated integers", file=sys.stderr)
        return 2
    try:
        pack_dir = build_pack(
            args.pack, args.dataset, args.revision, args.license, rows,
            packs_dir=packs_dir, config=args.config, split=args.split,
        )
    except (ValueError, RuntimeError) as exc:
        print(f"hf-pack: build failed: {exc}", file=sys.stderr)
        return 2
    print(f"hf-pack: built {pack_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
