import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import type { Dirent } from "node:fs";
import {
  access,
  link,
  mkdir,
  open,
  readFile,
  readdir,
  rename,
  rm,
  writeFile,
} from "node:fs/promises";
import { basename, dirname, join, resolve } from "node:path";
import { hostEnv } from "../host-env.ts";

const UNIT_HEADER = "id\ttrack\tstate\tbranch\tpr\tsha\tbrief\towner";
// Stores created before the owner column read as legacy: rows are padded in
// memory (owner ""), and the next write persists the new header.
const LEGACY_UNIT_HEADER = "id\ttrack\tstate\tbranch\tpr\tsha\tbrief";
const LEDGER_HEADER = "pr\tsha\tverdict\tevidence\tverifier\tts";
const LOCK_FILE = ".orch.lock";
// Cap every synchronous gh/git child: a hung process (dead TLS, credential
// prompt, stale index.lock) would otherwise block the whole orch process.
const COMMAND_TIMEOUT_MS = 120_000;

export type Verdict =
  | "live-ui-verified"
  | "unit-test-verified"
  | "type-check-only"
  | "verifier-blocked"
  | "verifier-failed";

export interface Unit {
  readonly id: string;
  readonly track: string;
  readonly state: string;
  readonly branch: string;
  readonly pr: string;
  readonly sha: string;
  readonly brief: string;
  // The agent that owns the unit's writer slot (set when spawned, updated by
  // a replacement). Restart recovery reconciles it instead of guessing.
  readonly owner: string;
}

export interface LedgerEntry {
  readonly pr: string;
  readonly sha: string;
  readonly verdict: Verdict;
  readonly evidence: string;
  readonly verifier: string;
  readonly ts: string;
}

export interface InboxPointer {
  readonly ts: string;
  readonly agent: string;
  readonly unit: string;
  readonly status: string;
  readonly report: string;
}

export interface InboxPushResult {
  readonly pointer: InboxPointer;
  readonly filename: string;
}

export interface OpenGate {
  readonly kind: "open";
  readonly id: string;
  readonly question: string;
  readonly options: string;
  readonly defaultAnswer: string;
}

export interface ResolvedGate {
  readonly kind: "resolved";
  readonly id: string;
  readonly question: string;
  readonly options: string;
  readonly defaultAnswer: string;
  readonly answer: string;
}

export type Gate = OpenGate | ResolvedGate;

export type FrontierPrState = "OPEN" | "MERGED" | "CLOSED";

export interface FrontierPr {
  readonly pr: number;
  readonly branches: string;
  readonly sha: string;
  readonly state: FrontierPrState;
}

export interface Frontier {
  readonly generation: number;
  readonly prs: readonly FrontierPr[];
  readonly lowestUnmerged: number | null;
}

export type StackProvider = "github" | "gitlab" | "local";

export interface StandingLine {
  readonly number: number;
  readonly line: string;
}

export type Counts = Readonly<Record<string, number>>;

export interface StatusSummary {
  readonly unitStates: Counts;
  readonly ledgerVerdicts: Counts;
  readonly frontierGeneration: number;
  readonly openGateIds: readonly string[];
}

export interface StatusReport {
  readonly units: readonly Unit[];
  readonly ledger: readonly LedgerEntry[];
  readonly frontier: Frontier;
  readonly gates: readonly Gate[];
  readonly summary: StatusSummary;
  readonly changed: string;
}

export interface AddUnitParams {
  readonly id: string;
  readonly track: string;
  readonly brief?: string;
  readonly owner?: string;
}

export interface SetUnitParams {
  readonly id: string;
  readonly state: string;
  readonly branch?: string;
  readonly pr?: number;
  readonly sha?: string;
  readonly owner?: string;
}

export interface ListUnitsParams {
  readonly state?: string;
  readonly track?: string;
}

export interface RecordLedgerParams {
  readonly pr: number;
  readonly sha: string;
  readonly verdict: Verdict;
  readonly evidence: string;
  readonly verifier?: string;
}

export interface CheckLedgerParams {
  readonly pr: number;
  readonly sha: string;
}

export interface PushInboxParams {
  readonly agent: string;
  readonly unit: string;
  readonly status: string;
  readonly report?: string;
}

export interface ParkGateParams {
  readonly id: string;
  readonly question: string;
  readonly options: string;
  readonly defaultAnswer: string;
}

export interface ResolveGateParams {
  readonly id: string;
  readonly answer: string;
}

export interface SetFrontierParams {
  readonly repo: string;
  readonly prs?: readonly number[];
  readonly provider?: StackProvider;
}

export interface AddStandingParams {
  readonly line: string;
}

export interface OpenStoreOptions {
  readonly force?: boolean;
  readonly onLockStolen?: (holder: string) => void;
  readonly onStaleLock?: (holder: string) => void;
}

export interface Store {
  readonly units: {
    readonly add: (params: AddUnitParams) => Promise<Unit>;
    readonly set: (params: SetUnitParams) => Promise<Unit>;
    readonly get: (id: string) => Promise<Unit>;
    readonly list: (params?: ListUnitsParams) => Promise<readonly Unit[]>;
    readonly counts: () => Promise<Counts>;
  };
  readonly ledger: {
    readonly record: (params: RecordLedgerParams) => Promise<LedgerEntry>;
    readonly check: (params: CheckLedgerParams) => Promise<LedgerEntry>;
    readonly summary: () => Promise<Counts>;
  };
  readonly inbox: {
    readonly push: (params: PushInboxParams) => Promise<InboxPushResult>;
    readonly drain: () => Promise<readonly InboxPointer[]>;
    readonly peek: () => Promise<readonly InboxPointer[]>;
    readonly count: () => Promise<number>;
  };
  readonly gates: {
    readonly park: (params: ParkGateParams) => Promise<OpenGate>;
    readonly list: () => Promise<readonly OpenGate[]>;
    readonly resolve: (params: ResolveGateParams) => Promise<ResolvedGate>;
  };
  readonly frontier: {
    readonly set: (params: SetFrontierParams) => Promise<Frontier>;
    readonly show: () => Promise<Frontier>;
    readonly clear: () => Promise<Frontier>;
  };
  readonly standing: {
    readonly show: () => Promise<readonly StandingLine[]>;
    readonly add: (params: AddStandingParams) => Promise<StandingLine>;
  };
  readonly status: {
    readonly render: () => Promise<StatusReport>;
  };
  readonly init: () => Promise<{ readonly store: string }>;
  readonly close: () => Promise<void>;
}

export interface NotFoundOutput {
  readonly compact: string;
  readonly json: unknown;
}

export class UserError extends Error {}
export class UsageError extends UserError {}
export class NotFoundError extends UserError {
  public constructor(
    message: string,
    public readonly output?: NotFoundOutput
  ) {
    super(message);
  }
}

function errorCode(error: unknown): string | null {
  if (
    error !== null &&
    typeof error === "object" &&
    "code" in error &&
    typeof error.code === "string"
  ) {
    return error.code;
  }
  return null;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function isUnknownArray(value: unknown): value is readonly unknown[] {
  return Array.isArray(value);
}

function verdictOrNull(value: string): Verdict | null {
  switch (value) {
    case "live-ui-verified":
    case "unit-test-verified":
    case "type-check-only":
    case "verifier-blocked":
    case "verifier-failed":
      return value;
    default:
      return null;
  }
}

function frontierPrStateOrNull(value: unknown): FrontierPrState | null {
  switch (value) {
    case "OPEN":
    case "MERGED":
    case "CLOSED":
      return value;
    default:
      return null;
  }
}

export function parseVerdict(value: string): Verdict {
  const verdict = verdictOrNull(value);
  if (verdict === null) {
    throw new UserError(
      "verdict must be live-ui-verified, unit-test-verified, type-check-only, verifier-blocked, or verifier-failed"
    );
  }
  return verdict;
}

function cleanCell(value: string): string {
  const cleaned = value.replace(/[\t\n\r]/g, " ");
  return /^[=+\-@]/.test(cleaned) ? `'${cleaned}` : cleaned;
}

function requiredCell(value: string, label: string): string {
  const cleaned = cleanCell(value);
  if (cleaned.trim().length === 0) {
    throw new UserError(`${label} must not be empty`);
  }
  return cleaned;
}

function requiredLine(value: string, label: string): string {
  const cleaned = value.replace(/[\n\r]/g, " ").trim();
  if (cleaned.length === 0) {
    throw new UserError(`${label} must not be empty`);
  }
  return cleaned;
}

function positiveInteger(value: number, label: string): number {
  if (!Number.isSafeInteger(value) || value < 1) {
    throw new UserError(`${label} must be a positive integer`);
  }
  return value;
}

async function exists(path: string): Promise<boolean> {
  try {
    await access(path);
    return true;
  } catch (error) {
    if (errorCode(error) === "ENOENT") {
      return false;
    }
    throw error;
  }
}

async function atomicWrite(path: string, contents: string): Promise<void> {
  const temporary = join(
    dirname(path),
    `.${basename(path)}.${process.pid}.${randomUUID()}.tmp`
  );
  try {
    await writeFile(temporary, contents, { flag: "wx" });
    await rename(temporary, path);
  } finally {
    await rm(temporary, { force: true });
  }
}

async function writeIfMissing(path: string, contents: string): Promise<void> {
  if (!(await exists(path))) {
    await atomicWrite(path, contents);
  }
}

async function requiredFile(path: string): Promise<string> {
  try {
    const text = await readFile(path, "utf8");
    // Editors on Windows may save a leading BOM; it would corrupt the first
    // TSV header cell (and gates/frontier/preferences parsing) if kept.
    return text.startsWith("\uFEFF") ? text.slice(1) : text;
  } catch (error) {
    if (errorCode(error) === "ENOENT") {
      throw new UserError(
        `store is not initialized at ${dirname(path)}; run orch init`
      );
    }
    throw error;
  }
}

function holderIsDead(holder: string): boolean {
  const pid = Number.parseInt(holder, 10);
  if (!Number.isSafeInteger(pid) || pid <= 0 || String(pid) !== holder) {
    return false;
  }
  try {
    process.kill(pid, 0);
    return false;
  } catch (error) {
    return errorCode(error) === "ESRCH";
  }
}

// Legacy empty/unparseable holders (old writers created the lock before
// writing it) are recoverable only after this grace; new writers publish a
// fully-written lock atomically, so they can never leave an empty one.
const EMPTY_HOLDER_GRACE_MS = 10_000;
const TAKEOVER_ATTEMPTS = 3;
const LOCK_GONE_RETRIES = 5;
const RESTORE_TIMEOUT_MS = 5_000;

async function acquireLock(
  store: string,
  options: OpenStoreOptions
): Promise<() => Promise<void>> {
  const path = join(store, LOCK_FILE);
  const pid = String(process.pid);

  interface LockInstance {
    readonly holder: string;
    readonly ino: number;
    readonly mtimeMs: number;
  }

  const readLockInstance = async (
    lockPath: string
  ): Promise<LockInstance | null> => {
    const handle = await open(lockPath, "r").catch((error: unknown) => {
      if (errorCode(error) === "ENOENT") {
        return null;
      }
      throw new UserError(
        `store lock at ${lockPath} could not be read: ${errorMessage(error)}`
      );
    });
    if (handle === null) {
      return null;
    }
    try {
      const holder =
        (await handle.readFile({ encoding: "utf8" })).trim() || "unknown";
      const info = await handle.stat();
      return { holder, ino: Number(info.ino), mtimeMs: info.mtimeMs };
    } catch (error) {
      throw new UserError(
        `store lock at ${lockPath} could not be read: ${errorMessage(error)}`
      );
    } finally {
      await handle.close().catch(() => {});
    }
  };

  // Publish a fully-written lock atomically: the lock path only ever holds
  // complete content (link is exclusive and never exposes a partial file),
  // and the uniquely-named staging file is the only thing cleanup touches.
  const create = async (): Promise<LockInstance> => {
    const staged = `${path}.${pid}.${randomUUID()}.tmp`;
    try {
      const instance = await (async (): Promise<LockInstance> => {
        const handle = await open(staged, "wx");
        try {
          await handle.writeFile(`${pid}\n`, "utf8");
          const info = await handle.stat();
          return {
            holder: pid,
            ino: Number(info.ino),
            mtimeMs: info.mtimeMs,
          };
        } finally {
          await handle.close().catch(() => {});
        }
      })();
      await link(staged, path);
      return instance;
    } finally {
      // Best effort: once link published the lock, a staging-cleanup
      // failure must not reject the acquisition (the caller would hold a
      // lock with no release callback). The staging name is unique and
      // harmless if it survives.
      await rm(staged, { force: true }).catch(() => {});
    }
  };

  const lockState = async (): Promise<
    | { readonly kind: "gone" }
    | ({
        readonly kind: "held";
        readonly stale: boolean;
      } & LockInstance)
  > => {
    const instance = await readLockInstance(path);
    if (instance === null) {
      return { kind: "gone" };
    }
    const stale =
      holderIsDead(instance.holder) ||
      (instance.holder === "unknown" &&
        Date.now() - instance.mtimeMs > EMPTY_HOLDER_GRACE_MS);
    return { kind: "held", ...instance, stale };
  };

  // Takes over only the lock *instance* judged stale/stolen: the file is
  // parked under a unique name first (one contender wins the rename), then
  // its inode is verified against the recorded one. A lock recreated
  // meanwhile (possibly with identical text) is put back with link() - which
  // never overwrites - and reported as held; a live lock's file is never
  // deleted, so a loser can neither steal nor erase the winner's lock.
  const takeOver = async (
    expected: LockInstance
  ): Promise<"retry" | "done"> => {
    const parked = `${path}.takeover.${pid}.${randomUUID()}`;
    try {
      await rename(path, parked);
    } catch (error) {
      if (errorCode(error) === "ENOENT") {
        return "retry"; // someone else parked it; re-evaluate from create()
      }
      throw error;
    }
    let parkedInstance: LockInstance | null = null;
    try {
      parkedInstance = await readLockInstance(parked);
    } catch {
      parkedInstance = null;
    }
    const sameInstance =
      parkedInstance !== null &&
      parkedInstance.holder === expected.holder &&
      parkedInstance.ino === expected.ino &&
      parkedInstance.mtimeMs === expected.mtimeMs;
    if (sameInstance) {
      await rm(parked, { force: true });
      return "done";
    }
    const parkedHolder = parkedInstance?.holder ?? "unknown";
    const deadline = Date.now() + RESTORE_TIMEOUT_MS;
    for (;;) {
      try {
        await link(parked, path);
        await rm(parked, { force: true });
        break;
      } catch (error) {
        if (errorCode(error) !== "EEXIST" || Date.now() > deadline) {
          throw new UserError(
            `store lock held by pid ${parkedHolder}; a displaced lock could not be restored (kept at ${basename(parked)})`
          );
        }
        await new Promise((resolve) => setTimeout(resolve, 10));
      }
    }
    throw new UserError(`store lock held by pid ${parkedHolder}`);
  };

  const acquire = async (): Promise<LockInstance> => {
    let goneRetries = 0;
    let takeoverAttempts = 0;
    for (;;) {
      try {
        return await create();
      } catch (error) {
        if (errorCode(error) !== "EEXIST") {
          throw error;
        }
        const state = await lockState();
        if (state.kind === "gone") {
          if (goneRetries >= LOCK_GONE_RETRIES) {
            throw new UserError(
              `store lock at ${path} vanished during acquisition after ${LOCK_GONE_RETRIES} retries`
            );
          }
          goneRetries += 1;
          continue;
        }
        if (state.stale || options.force) {
          if (takeoverAttempts >= TAKEOVER_ATTEMPTS) {
            throw new UserError(`store lock held by pid ${state.holder}`);
          }
          takeoverAttempts += 1;
          if (state.stale) {
            options.onStaleLock?.(state.holder);
          } else {
            options.onLockStolen?.(state.holder);
          }
          await takeOver(state);
          continue;
        }
        throw new UserError(`store lock held by pid ${state.holder}`);
      }
    }
  };

  const acquired = await acquire();

  const isAcquiredInstance = (instance: LockInstance | null): boolean =>
    instance !== null &&
    instance.holder === acquired.holder &&
    instance.ino === acquired.ino &&
    instance.mtimeMs === acquired.mtimeMs;

  return async (): Promise<void> => {
    // Never park a lock we do not own. A --force takeover may have replaced
    // it; renaming first would leave the path free for a third writer to run
    // alongside the new holder, and restoring the lock afterward cannot undo
    // those overlapping writes. If the identity no longer matches, release is
    // a no-op and the current holder releases its own lock.
    let current: LockInstance | null = null;
    try {
      current = await readLockInstance(path);
    } catch {
      return;
    }
    if (!isAcquiredInstance(current)) {
      return;
    }
    const parked = `${path}.release.${pid}.${randomUUID()}`;
    try {
      await rename(path, parked);
    } catch (error) {
      if (errorCode(error) === "ENOENT") {
        return;
      }
      throw error;
    }
    // Re-verify the parked file: a takeover between the check above and the
    // rename is the only remaining window, and it gets the lock restored.
    let sameInstance = false;
    try {
      sameInstance = isAcquiredInstance(await readLockInstance(parked));
    } catch {
      sameInstance = false;
    }
    if (sameInstance) {
      await rm(parked, { force: true });
      return;
    }
    const deadline = Date.now() + RESTORE_TIMEOUT_MS;
    for (;;) {
      try {
        await link(parked, path);
        await rm(parked, { force: true });
        return;
      } catch (error) {
        if (errorCode(error) !== "EEXIST" || Date.now() > deadline) {
          throw new UserError(
            `store lock at ${path} was replaced during release; the displaced lock could not be restored (kept at ${basename(parked)})`
          );
        }
        await new Promise((resolve) => setTimeout(resolve, 10));
      }
    }
  };
}

async function readTsv(
  path: string,
  header: string,
  width: number
): Promise<readonly (readonly string[])[]> {
  const lines = (await requiredFile(path)).replace(/\r/g, "").split("\n");
  if (lines.shift() !== header) {
    throw new UserError(`${basename(path)} has an invalid header`);
  }
  return lines
    .filter((value) => value.length > 0)
    .map((value) => {
      const cells = value.split("\t");
      if (cells.length !== width) {
        throw new UserError(`${basename(path)} has a malformed row`);
      }
      return cells;
    });
}

async function writeTsv(
  path: string,
  header: string,
  rows: readonly (readonly string[])[]
): Promise<void> {
  const body = rows.map((row) => row.map(cleanCell).join("\t")).join("\n");
  await atomicWrite(path, `${header}\n${body}${body.length > 0 ? "\n" : ""}`);
}

async function readUnits(store: string): Promise<readonly Unit[]> {
  const path = join(store, "units.tsv");
  const lines = (await requiredFile(path)).replace(/\r/g, "").split("\n");
  const header = lines.shift();
  const legacy = header === LEGACY_UNIT_HEADER;
  if (header !== UNIT_HEADER && !legacy) {
    throw new UserError(`${basename(path)} has an invalid header`);
  }
  const width = legacy ? 7 : 8;
  return lines
    .filter((value) => value.length > 0)
    .map((value) => {
      const cells = value.split("\t");
      if (cells.length !== width) {
        throw new UserError(`${basename(path)} has a malformed row`);
      }
      const row = legacy ? [...cells, ""] : cells;
      return {
        id: row[0] ?? "",
        track: row[1] ?? "",
        state: row[2] ?? "",
        branch: row[3] ?? "",
        pr: row[4] ?? "",
        sha: row[5] ?? "",
        brief: row[6] ?? "",
        owner: row[7] ?? "",
      };
    });
}

function unitCells(unit: Unit): readonly string[] {
  return [
    unit.id,
    unit.track,
    unit.state,
    unit.branch,
    unit.pr,
    unit.sha,
    unit.brief,
    unit.owner,
  ];
}

async function saveUnits(store: string, rows: readonly Unit[]): Promise<void> {
  await writeTsv(
    join(store, "units.tsv"),
    UNIT_HEADER,
    rows.map(unitCells)
  );
}

async function readLedger(store: string): Promise<readonly LedgerEntry[]> {
  return (await readTsv(join(store, "ledger.tsv"), LEDGER_HEADER, 6)).map(
    (row) => {
      const rawVerdict = row[2] ?? "";
      const verdict = verdictOrNull(rawVerdict);
      if (verdict === null) {
        throw new UserError(`ledger.tsv has invalid verdict ${rawVerdict}`);
      }
      return {
        pr: row[0] ?? "",
        sha: row[1] ?? "",
        verdict,
        evidence: row[3] ?? "",
        verifier: row[4] ?? "",
        ts: row[5] ?? "",
      };
    }
  );
}

function ledgerCells(row: LedgerEntry): readonly string[] {
  return [
    row.pr,
    row.sha,
    row.verdict,
    row.evidence,
    row.verifier,
    row.ts,
  ];
}

async function saveLedger(
  store: string,
  rows: readonly LedgerEntry[]
): Promise<void> {
  await writeTsv(
    join(store, "ledger.tsv"),
    LEDGER_HEADER,
    rows.map(ledgerCells)
  );
}

function pointerCells(pointer: InboxPointer): readonly string[] {
  return [
    pointer.ts,
    pointer.agent,
    pointer.unit,
    pointer.status,
    pointer.report,
  ];
}

async function readPointers(
  directory: string
): Promise<readonly InboxPointer[] | null> {
  let entries: Dirent[];
  try {
    entries = await readdir(directory, { withFileTypes: true });
  } catch (error) {
    if (errorCode(error) === "ENOENT") {
      return null;
    }
    throw error;
  }
  const result: InboxPointer[] = [];
  const files = entries
    .filter((entry) => entry.isFile() && entry.name.endsWith(".tsv"))
    .sort((left, right) => left.name.localeCompare(right.name));
  for (const entry of files) {
    const raw = (await readFile(join(directory, entry.name), "utf8"))
      .replace(/^\uFEFF/, "")
      .replace(/\r?\n$/, "");
    const row = raw.split("\t");
    if (/[\r\n]/.test(raw) || row.length !== 5) {
      throw new UserError(`inbox pointer ${entry.name} is malformed`);
    }
    result.push({
      ts: row[0] ?? "",
      agent: row[1] ?? "",
      unit: row[2] ?? "",
      status: row[3] ?? "",
      report: row[4] ?? "",
    });
  }
  return result;
}

async function ensureInbox(store: string): Promise<string> {
  await requiredFile(join(store, "units.tsv"));
  const inbox = join(store, "inbox");
  const entries = await readdir(store, { withFileTypes: true });
  const drains = entries
    .filter(
      (entry) => entry.isDirectory() && entry.name.startsWith(".inbox-drain-")
    )
    .map((entry) => entry.name)
    .sort();
  const drain = drains.length === 1 ? join(store, drains[0] ?? "") : null;
  if (drains.length > 1) {
    throw new UserError(
      `store has multiple leftover inbox drains (${drains.join(", ")}); refusing to recover one`
    );
  }
  if (!(await exists(inbox))) {
    if (drain !== null) {
      await rename(drain, inbox);
      return inbox;
    }
    await mkdir(inbox);
    return inbox;
  }
  if (drain !== null) {
    // A crash after drain() recreated inbox/ but before it removed the parked
    // directory leaves both behind: merge the parked pointers back so they
    // are not skipped forever. A pointer already moved is left alone.
    for (const name of await readdir(drain)) {
      const target = join(inbox, name);
      if (await exists(target)) {
        continue;
      }
      try {
        await rename(join(drain, name), target);
      } catch (error) {
        if (errorCode(error) !== "ENOENT") {
          throw error;
        }
      }
    }
    await rm(drain, { recursive: true, force: true });
  }
  return inbox;
}

function renderGates(rows: readonly Gate[]): string {
  if (rows.length === 0) {
    return "";
  }
  const blocks = rows.map((gate) => {
    const answer =
      gate.kind === "resolved" ? `\n- Answer: ${gate.answer}` : "";
    return `## ${gate.id}

- Status: ${gate.kind}
- Question: ${gate.question}
- Options: ${gate.options}
- Default: ${gate.defaultAnswer}${answer}`;
  });
  return `# Gates\n\n${blocks.join("\n\n")}\n`;
}

async function readGates(store: string): Promise<readonly Gate[]> {
  const raw = (await requiredFile(join(store, "gates.md")))
    .replace(/\r/g, "")
    .trim();
  if (raw.length === 0) {
    return [];
  }
  const prefix = "# Gates\n\n## ";
  if (!raw.startsWith(prefix)) {
    throw new UserError("gates.md has an invalid heading");
  }
  const result: Gate[] = [];
  for (const block of raw.slice(prefix.length).split("\n\n## ")) {
    const lines = block.split("\n").filter((value) => value.length > 0);
    const id = lines.shift() ?? "";
    const fields = new Map<string, string>();
    for (const value of lines) {
      const match = /^- ([^:]+): (.*)$/.exec(value);
      if (match === null) {
        throw new UserError(`gates.md has a malformed gate ${id}`);
      }
      fields.set(match[1] ?? "", match[2] ?? "");
    }
    const status = fields.get("Status");
    const question = fields.get("Question");
    const options = fields.get("Options");
    const defaultAnswer = fields.get("Default");
    if (
      id.length === 0 ||
      question === undefined ||
      options === undefined ||
      defaultAnswer === undefined
    ) {
      throw new UserError(`gates.md has a malformed gate ${id}`);
    }
    if (status === "open") {
      result.push({ kind: "open", id, question, options, defaultAnswer });
    } else if (status === "resolved" && fields.has("Answer")) {
      result.push({
        kind: "resolved",
        id,
        question,
        options,
        defaultAnswer,
        answer: fields.get("Answer") ?? "",
      });
    } else {
      throw new UserError(`gates.md has invalid status ${status ?? ""}`);
    }
  }
  if (new Set(result.map((gate) => gate.id)).size !== result.length) {
    throw new UserError("gates.md has duplicate gate ids");
  }
  return result;
}

function parseFrontier(raw: string): Frontier {
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    throw new UserError("frontier.json is not valid JSON");
  }
  if (!isRecord(value)) {
    throw new UserError("frontier.json must contain an object");
  }
  if (Object.keys(value).length === 0) {
    return { generation: 0, prs: [], lowestUnmerged: null };
  }
  if (
    typeof value.generation !== "number" ||
    !Number.isSafeInteger(value.generation) ||
    value.generation < 0 ||
    !isUnknownArray(value.prs) ||
    !(
      value.lowestUnmerged === null ||
      (typeof value.lowestUnmerged === "number" &&
        Number.isSafeInteger(value.lowestUnmerged))
    )
  ) {
    throw new UserError("frontier.json has an invalid shape");
  }
  const prs: FrontierPr[] = [];
  for (const row of value.prs) {
    const state = isRecord(row)
      ? frontierPrStateOrNull(row.state)
      : null;
    if (
      !isRecord(row) ||
      typeof row.pr !== "number" ||
      !Number.isSafeInteger(row.pr) ||
      row.pr < 0 ||
      typeof row.branches !== "string" ||
      row.branches.length === 0 ||
      typeof row.sha !== "string" ||
      state === null
    ) {
      throw new UserError("frontier.json has an invalid PR row");
    }
    prs.push({
      pr: row.pr,
      branches: row.branches,
      sha: row.sha,
      state,
    });
  }
  return {
    generation: value.generation,
    prs,
    lowestUnmerged: value.lowestUnmerged,
  };
}

async function readFrontier(store: string): Promise<Frontier> {
  return parseFrontier(await requiredFile(join(store, "frontier.json")));
}

async function readStanding(
  store: string
): Promise<readonly StandingLine[]> {
  const raw = (await requiredFile(join(store, "preferences.md"))).replace(
    /\r/g,
    ""
  );
  if (raw.trim().length === 0) {
    return [];
  }
  const result: StandingLine[] = [];
  for (const value of raw.split("\n").filter((item) => item.length > 0)) {
    const match = /^([1-9]\d*)\. (.+)$/.exec(value);
    const number = Number(match?.[1] ?? 0);
    if (match === null || number !== result.length + 1) {
      throw new UserError("preferences.md has malformed numbering");
    }
    result.push({ number, line: match[2] ?? "" });
  }
  return result;
}

function countValues(values: readonly string[]): Counts {
  // Map, not a plain {}: states like "__proto__", "constructor", and
  // "toString" must count as ordinary keys, not hit Object.prototype.
  const result = new Map<string, number>();
  for (const value of values) {
    result.set(value, (result.get(value) ?? 0) + 1);
  }
  return Object.fromEntries(
    [...result.entries()].sort(([left], [right]) => left.localeCompare(right))
  ) as Counts;
}

function summarize(
  unitRows: readonly Unit[],
  ledgerRows: readonly LedgerEntry[],
  currentFrontier: Frontier,
  gateRows: readonly Gate[]
): StatusSummary {
  return {
    unitStates: countValues(unitRows.map((unit) => unit.state)),
    ledgerVerdicts: countValues(ledgerRows.map((row) => row.verdict)),
    frontierGeneration: currentFrontier.generation,
    openGateIds: gateRows
      .filter((gate): gate is OpenGate => gate.kind === "open")
      .map((gate) => gate.id)
      .sort(),
  };
}

function countRecord(value: unknown): Record<string, number> | null {
  if (!isRecord(value)) {
    return null;
  }
  // Same prototype-safety rule as countValues: a parsed "__proto__" count
  // must survive the status.md summary round-trip as an own number.
  const result = new Map<string, number>();
  for (const [name, count] of Object.entries(value)) {
    if (
      typeof count !== "number" ||
      !Number.isSafeInteger(count) ||
      count < 0
    ) {
      return null;
    }
    result.set(name, count);
  }
  return Object.fromEntries(result) as Record<string, number>;
}

function previousSummary(raw: string): StatusSummary | null {
  const match = /<!-- orch-summary (.+) -->/.exec(raw);
  if (match === null) {
    return null;
  }
  let value: unknown;
  try {
    value = JSON.parse(match[1] ?? "");
  } catch {
    return null;
  }
  if (
    !isRecord(value) ||
    typeof value.frontierGeneration !== "number" ||
    !isUnknownArray(value.openGateIds)
  ) {
    return null;
  }
  const unitStates = countRecord(value.unitStates);
  const ledgerVerdicts = countRecord(value.ledgerVerdicts);
  const openGateIds = value.openGateIds.filter(
    (item): item is string => typeof item === "string"
  );
  if (
    unitStates === null ||
    ledgerVerdicts === null ||
    openGateIds.length !== value.openGateIds.length
  ) {
    return null;
  }
  return {
    unitStates,
    ledgerVerdicts,
    frontierGeneration: value.frontierGeneration,
    openGateIds,
  };
}

function changed(before: StatusSummary | null, after: StatusSummary): string {
  if (before === null) {
    return "first render";
  }
  const result: string[] = [];
  const groups: readonly {
    readonly label: string;
    readonly oldCounts: Counts;
    readonly newCounts: Counts;
  }[] = [
    {
      label: "units",
      oldCounts: before.unitStates,
      newCounts: after.unitStates,
    },
    {
      label: "ledger",
      oldCounts: before.ledgerVerdicts,
      newCounts: after.ledgerVerdicts,
    },
  ];
  for (const { label, oldCounts, newCounts } of groups) {
    const names = [
      ...new Set([...Object.keys(oldCounts), ...Object.keys(newCounts)]),
    ].sort();
    for (const name of names) {
      // Own-property lookups only: a "__proto__"/"constructor" name absent
      // on one side must read as 0, not inherit from Object.prototype.
      const oldCount = Object.hasOwn(oldCounts, name) ? oldCounts[name] : 0;
      const newCount = Object.hasOwn(newCounts, name) ? newCounts[name] : 0;
      if (oldCount !== newCount) {
        result.push(`${label} ${name} ${oldCount}->${newCount}`);
      }
    }
  }
  if (before.frontierGeneration !== after.frontierGeneration) {
    result.push(
      `frontier generation ${before.frontierGeneration}->${after.frontierGeneration}`
    );
  }
  if (before.openGateIds.join("\0") !== after.openGateIds.join("\0")) {
    result.push(
      `open gates ${before.openGateIds.length}->${after.openGateIds.length}`
    );
  }
  return result.length === 0 ? "no derived changes" : result.join("; ");
}

function markdown(value: string): string {
  return value.replace(/\\/g, "\\\\").replace(/\|/g, "\\|");
}

function table(
  headers: readonly string[],
  rows: readonly (readonly string[])[]
): string {
  if (rows.length === 0) {
    return "(none)";
  }
  return [
    `| ${headers.join(" | ")} |`,
    `| ${headers.map(() => "---").join(" | ")} |`,
    ...rows.map((row) => `| ${row.map(markdown).join(" | ")} |`),
  ].join("\n");
}

function statusMarkdown(
  unitRows: readonly Unit[],
  ledgerRows: readonly LedgerEntry[],
  currentFrontier: Frontier,
  gateRows: readonly Gate[],
  currentSummary: StatusSummary
): string {
  return `# Orchestrate status

Generated: ${new Date().toISOString()}

## Units

States: ${countLine(currentSummary.unitStates)}

${table(
  ["ID", "Track", "State", "Branch", "PR", "SHA", "Brief", "Owner"],
  unitRows.map(unitCells)
)}

## Verification ledger

Verdicts: ${countLine(currentSummary.ledgerVerdicts)}

${table(
  ["PR", "SHA", "Verdict", "Evidence", "Verifier", "Timestamp"],
  ledgerRows.map(ledgerCells)
)}

## Frontier

Generation: ${currentFrontier.generation}
Lowest unmerged: ${currentFrontier.lowestUnmerged ?? "none"}

${table(
  ["Branch", "PR", "SHA", "State"],
  currentFrontier.prs.map((row) => [
    row.branches,
    String(row.pr),
    row.sha,
    row.state,
  ])
)}

## Gates

${table(
  ["ID", "Status", "Question", "Options", "Default", "Answer"],
  gateRows.map((gate) => [
    gate.id,
    gate.kind,
    gate.question,
    gate.options,
    gate.defaultAnswer,
    gate.kind === "resolved" ? gate.answer : "",
  ])
)}

<!-- orch-summary ${JSON.stringify(currentSummary)} -->
`;
}

function countLine(value: Counts): string {
  const entries = Object.entries(value);
  return entries.length === 0
    ? "none"
    : entries.map(([name, count]) => `${name}=${count}`).join(", ");
}

interface StackFrontierResult {
  readonly provider: StackProvider;
  readonly prs: readonly FrontierPr[];
}

interface GithubPr {
  readonly number: number;
  readonly headRefName: string;
  readonly headRefOid: string;
  readonly baseRefName: string;
  readonly state: FrontierPrState;
  readonly isCrossRepository: boolean;
  readonly headRepositoryOwnerLogin: string | null;
  readonly headRepositoryName: string | null;
}

function parseGithubPr(value: unknown, index: number): GithubPr {
  if (!isRecord(value)) {
    throw new UserError(`gh pr list row ${index + 1} must be an object`);
  }
  const number = value.number;
  const headRefName = value.headRefName;
  const headRefOid = value.headRefOid;
  const baseRefName = value.baseRefName;
  const state = frontierPrStateOrNull(value.state);
  const isCrossRepository = value.isCrossRepository;
  const ownerRaw = value.headRepositoryOwner;
  const repoRaw = value.headRepository;
  const ownerLogin =
    isRecord(ownerRaw) && typeof ownerRaw.login === "string"
      ? ownerRaw.login
      : null;
  const repoName =
    isRecord(repoRaw) && typeof repoRaw.name === "string" ? repoRaw.name : null;
  const repoShapeBad =
    (ownerRaw !== null &&
      ownerRaw !== undefined &&
      !isRecord(ownerRaw)) ||
    (repoRaw !== null && repoRaw !== undefined && !isRecord(repoRaw)) ||
    (isRecord(ownerRaw) &&
      ownerRaw.login !== undefined &&
      ownerRaw.login !== null &&
      typeof ownerRaw.login !== "string") ||
    (isRecord(repoRaw) &&
      repoRaw.name !== undefined &&
      repoRaw.name !== null &&
      typeof repoRaw.name !== "string");
  if (
    typeof number !== "number" ||
    !Number.isSafeInteger(number) ||
    number < 1 ||
    typeof headRefName !== "string" ||
    headRefName.trim().length === 0 ||
    typeof headRefOid !== "string" ||
    !/^[0-9a-f]{40}$/i.test(headRefOid) ||
    typeof baseRefName !== "string" ||
    baseRefName.trim().length === 0 ||
    state === null ||
    typeof isCrossRepository !== "boolean" ||
    repoShapeBad
  ) {
    throw new UserError(`gh pr list row ${index + 1} has an invalid shape`);
  }
  return {
    number,
    headRefName,
    headRefOid: headRefOid.toLowerCase(),
    baseRefName,
    state,
    isCrossRepository,
    headRepositoryOwnerLogin: ownerLogin,
    headRepositoryName: repoName,
  };
}

const GITHUB_PR_LIST_LIMIT = 300;

function githubPullRequests(repo: string): readonly GithubPr[] {
  let raw: string;
  try {
    raw = execFileSync(
      "gh",
      [
        "pr",
        "list",
        "--state",
        "all",
        "--json",
        "number,headRefName,baseRefName,state,headRefOid,isCrossRepository,headRepository,headRepositoryOwner",
        "--limit",
        String(GITHUB_PR_LIST_LIMIT),
      ],
      {
        cwd: repo,
        encoding: "utf8",
        env: hostEnv({ NO_COLOR: "1" }),
        stdio: ["ignore", "pipe", "pipe"],
        timeout: COMMAND_TIMEOUT_MS,
        killSignal: "SIGKILL",
      }
    );
  } catch (error) {
    throw new UserError(`gh pr list failed: ${errorMessage(error)}`);
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (error) {
    throw new UserError(`gh pr list returned invalid JSON: ${errorMessage(error)}`);
  }
  if (!isUnknownArray(parsed)) {
    throw new UserError("gh pr list JSON must be an array");
  }
  return parsed.map(parseGithubPr);
}

function githubPullRequestByNumber(
  repo: string,
  number: number
): GithubPr {
  let raw: string;
  try {
    raw = execFileSync(
      "gh",
      [
        "pr",
        "view",
        String(number),
        "--json",
        "number,headRefName,baseRefName,state,headRefOid,isCrossRepository,headRepository,headRepositoryOwner",
      ],
      {
        cwd: repo,
        encoding: "utf8",
        env: hostEnv({ NO_COLOR: "1" }),
        stdio: ["ignore", "pipe", "pipe"],
        timeout: COMMAND_TIMEOUT_MS,
        killSignal: "SIGKILL",
      }
    );
  } catch (error) {
    throw new UserError(`gh pr view ${number} failed: ${errorMessage(error)}`);
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (error) {
    throw new UserError(
      `gh pr view ${number} returned invalid JSON: ${errorMessage(error)}`
    );
  }
  const pr = parseGithubPr(parsed, 0);
  if (pr.number !== number) {
    throw new UserError(
      `gh pr view ${number} returned PR ${pr.number} instead`
    );
  }
  return pr;
}

function githubFrontier(
  repo: string,
  pin?: readonly number[]
): readonly FrontierPr[] {
  // A pin fetches exactly those PRs by number: the repository-wide list
  // (capped, unfiltered) must not let unrelated PRs break duplicate-head
  // checks or root detection for this program's stack.
  const rows =
    pin === undefined
      ? githubPullRequests(repo)
      : pin.map((number) => githubPullRequestByNumber(repo, number));
  if (rows.length === 0) {
    throw new UserError("gh pr list did not return any pull requests");
  }
  if (pin === undefined && rows.length >= GITHUB_PR_LIST_LIMIT) {
    // gh truncates silently at the cap: a merged history can fill it and
    // hide the open stack, so refuse instead of resolving a wrong frontier.
    throw new UserError(
      `gh pr list returned ${rows.length} pull requests (the ${GITHUB_PR_LIST_LIMIT}-row cap); pin the stack with --prs`
    );
  }
  // Branch names alone do not identify a ref: a fork head and a same-named
  // upstream branch are different refs. Qualify heads by repository; bases
  // always live in the queried repo (`same:`), so a fork head never matches
  // an upstream base (and a fork child targeting upstream still chains).
  const headKeyOf = (row: GithubPr): string =>
    row.isCrossRepository
      ? `${row.headRepositoryOwnerLogin ?? "unknown"}/${row.headRepositoryName ?? "unknown"}:${row.headRefName}`
      : `same:${row.headRefName}`;
  const baseKeyOf = (row: GithubPr): string => `same:${row.baseRefName}`;
  const byHead = new Map<string, GithubPr>();
  for (const row of rows) {
    const key = headKeyOf(row);
    if (byHead.has(key)) {
      throw new UserError(`gh pr list contains duplicate head branch ${key}`);
    }
    byHead.set(key, row);
  }
  const candidates = pin === undefined
    ? rows
    : rows.filter((row) => pin.includes(row.number));
  if (candidates.length === 0) {
    throw new UserError(
      pin === undefined
        ? "github stack discovery found no pull requests"
        : `github stack discovery found none of the pinned PRs: ${pin.join(",")}`
    );
  }
  const toFrontier = (row: GithubPr): FrontierPr => ({
    pr: row.number,
    branches: row.headRefName,
    sha: row.headRefOid,
    state: row.state,
  });
  // Order one connected chain: exactly one member without a parent inside the
  // set, then follow single children. Any fork/cycle is an error, never a
  // silently wrong order.
  const linearize = (members: readonly GithubPr[]): FrontierPr[] => {
    const memberNumbers = new Set(members.map((row) => row.number));
    const roots = members.filter((row) => {
      const parent = byHead.get(baseKeyOf(row));
      return parent === undefined || !memberNumbers.has(parent.number);
    });
    if (roots.length !== 1) {
      throw new UserError(
        roots.length === 0
          ? "github stack discovery found no root PR; at least one PR must target trunk"
          : `github stack discovery found multiple root PRs: ${roots.map((row) => row.number).join(",")}`
      );
    }
    const ordered: FrontierPr[] = [];
    const seen = new Set<number>();
    let current: GithubPr | undefined = roots[0];
    while (current !== undefined) {
      if (seen.has(current.number)) {
        throw new UserError(
          `github stack discovery found a cycle through PR ${current.number}`
        );
      }
      seen.add(current.number);
      ordered.push(toFrontier(current));
      const currentKey = headKeyOf(current);
      const children = members.filter((row) => baseKeyOf(row) === currentKey);
      if (children.length > 1) {
        throw new UserError(
          `github stack discovery found multiple children for ${currentKey}: ${children.map((row) => row.number).join(",")}`
        );
      }
      current = children[0];
    }
    if (ordered.length !== members.length) {
      throw new UserError(
        `github stack discovery found a cycle or disconnected PR component (${ordered.length} of ${members.length} PRs ordered)`
      );
    }
    return ordered;
  };
  if (pin !== undefined) {
    // An explicit pin names the exact stack: linearize those rows whatever
    // their state (a closed or merged tip is still part of what was named).
    return linearize(candidates);
  }
  const open = candidates.filter((row) => row.state === "OPEN");
  if (open.length === 0) {
    // No open PRs: the whole stack is history, so keep the old single-root
    // requirement over every row.
    return linearize(candidates);
  }
  // Unpinned discovery: the active stack is the union of the ancestor paths
  // of the open PRs. Walking through merged/closed connectors keeps an
  // OPEN -> MERGED -> OPEN chain connected, while unrelated merged history is
  // never on an open PR's ancestor path.
  const chain = new Map<number, GithubPr>();
  const pathOf = (row: GithubPr): readonly GithubPr[] => {
    const path: GithubPr[] = [];
    const seen = new Set<number>();
    let current: GithubPr | undefined = row;
    while (current !== undefined) {
      if (seen.has(current.number)) {
        throw new UserError(
          `github stack discovery found a cycle through PR ${current.number}`
        );
      }
      seen.add(current.number);
      path.push(current);
      current = byHead.get(baseKeyOf(current));
    }
    return path;
  };
  for (const row of open) {
    for (const ancestor of pathOf(row)) chain.set(ancestor.number, ancestor);
  }
  return linearize([...chain.values()]);
}

function gitFailureDetail(error: unknown): string {
  if (!isRecord(error)) {
    return errorMessage(error);
  }
  const parts: string[] = [];
  if (typeof error.status === "number") {
    parts.push(`exit ${error.status}`);
  }
  if (typeof error.signal === "string") {
    parts.push(`signal ${error.signal}`);
  }
  if (typeof error.code === "string") {
    parts.push(error.code);
  }
  if (typeof error.stderr === "string" && error.stderr.trim().length > 0) {
    parts.push(error.stderr.trim().split(/\r?\n/)[0] ?? "");
  }
  return parts.length === 0
    ? errorMessage(error)
    : `${parts.join(", ")}: ${errorMessage(error)}`;
}

function isNotAncestorExit(error: unknown): boolean {
  return (
    isRecord(error) &&
    error.status === 1 &&
    (error.signal === null || error.signal === undefined) &&
    (error.code === undefined || error.code === null)
  );
}

export function localFrontier(repo: string): readonly FrontierPr[] {
  const runGit = (args: string[]): string =>
    execFileSync("git", args, {
      cwd: repo,
      encoding: "utf8",
      env: hostEnv({ NO_COLOR: "1" }),
      stdio: ["ignore", "pipe", "pipe"],
      timeout: COMMAND_TIMEOUT_MS,
      killSignal: "SIGKILL",
    });

  // Full refs only: a short name is ambiguous when a local branch is named
  // like a remote-tracking ref (a local `origin/main` prints as
  // `heads/origin/main`), and `refs/heads/<short>` would then be a bad ref.
  let currentRef: string;
  try {
    currentRef = runGit(["symbolic-ref", "--quiet", "HEAD"]).trim();
  } catch (error) {
    if (isNotAncestorExit(error)) {
      currentRef = ""; // detached HEAD: no branch owns the checkout
    } else {
      throw new UserError(
        `git symbolic-ref HEAD failed: ${gitFailureDetail(error)}`
      );
    }
  }

  let allBranchRefs: string[];
  try {
    allBranchRefs = runGit(["for-each-ref", "--format=%(refname)", "refs/heads/"])
      .split("\n")
      .map((b) => b.trim())
      .filter((b) => b.length > 0);
  } catch (error) {
    throw new UserError(
      `git for-each-ref refs/heads/ failed: ${gitFailureDetail(error)}`
    );
  }
  const displayName = (ref: string): string => ref.replace(/^refs\/heads\//, "");

  const isAncestor = (ancestor: string, descendant: string): boolean => {
    const args = ["merge-base", "--is-ancestor", ancestor, descendant];
    try {
      runGit(args);
      return true;
    } catch (error) {
      if (isNotAncestorExit(error)) {
        return false;
      }
      throw new UserError(
        `git ${args.join(" ")} failed: ${gitFailureDetail(error)}`
      );
    }
  };

  const stackBranches: string[] = [];
  for (const ref of allBranchRefs) {
    if (ref === currentRef) {
      stackBranches.push(ref);
      continue;
    }
    if (isAncestor(ref, "HEAD") || isAncestor("HEAD", ref)) {
      stackBranches.push(ref);
    }
  }

  // Order by ancestry without a pairwise comparator: rev-list counts grow
  // monotonically from ancestor to descendant, so sorting by count puts the
  // bottom of the stack first. Siblings and equal SHAs tiebreak by code unit,
  // which keeps the comparator total and locale-independent.
  const depth = new Map<string, number>();
  for (const branch of stackBranches) {
    let count: number;
    try {
      count = Number(runGit(["rev-list", "--count", branch]).trim());
    } catch (error) {
      throw new UserError(
        `git rev-list --count ${branch} failed: ${gitFailureDetail(error)}`
      );
    }
    if (!Number.isSafeInteger(count) || count < 1) {
      throw new UserError(
        `git rev-list --count ${branch} returned an invalid count: ${count}`
      );
    }
    depth.set(branch, count);
  }
  stackBranches.sort((a, b) => {
    const da = depth.get(a) ?? Number.MAX_SAFE_INTEGER;
    const db = depth.get(b) ?? Number.MAX_SAFE_INTEGER;
    if (da !== db) return da - db;
    return a < b ? -1 : a > b ? 1 : 0;
  });

  const result: FrontierPr[] = [];
  for (const branch of stackBranches) {
    try {
      const sha = runGit(["rev-parse", branch]).trim();
      result.push({ pr: 0, branches: displayName(branch), sha, state: "OPEN" });
    } catch (error) {
      throw new UserError(
        `git rev-parse ${branch} failed: ${gitFailureDetail(error)}`
      );
    }
  }
  if (result.length === 0) {
    throw new UserError("local stack discovery found no branches in the current stack");
  }
  return result;
}

function resolveFrontier(
  repo: string,
  provider: StackProvider = "github",
  pin?: readonly number[]
): StackFrontierResult {
  if (provider === "github") {
    return { provider, prs: githubFrontier(repo, pin) };
  }
  if (provider === "gitlab") {
    throw new UserError("gitlab stack provider is not implemented yet");
  }
  if (provider === "local") {
    return { provider, prs: localFrontier(repo) };
  }
  throw new UserError(`unsupported stack provider: ${String(provider)}`);
}

function validateFrontierPin({
  actual,
  expected,
  provider,
}: {
  actual: readonly number[];
  expected: readonly number[];
  provider: string;
}): void {
  if (
    actual.length === expected.length &&
    actual.every((pr, index) => pr === expected[index])
  ) {
    return;
  }
  const actualSet = new Set(actual);
  const expectedSet = new Set(expected);
  const missing = expected.filter((pr) => !actualSet.has(pr));
  const extra = actual.filter((pr) => !expectedSet.has(pr));
  const drift: string[] = [];
  if (missing.length > 0) {
    drift.push(`missing from ${provider}: ${missing.join(",")}`);
  }
  if (extra.length > 0) {
    drift.push(`extra in ${provider}: ${extra.join(",")}`);
  }
  if (missing.length === 0 && extra.length === 0) {
    drift.push(
      `order differs: expected ${expected.join(",")}; ${provider} ${actual.join(",")}`
    );
  }
  throw new UserError(`frontier pin mismatch: ${drift.join("; ")}`);
}

export function openStore(
  directory: string,
  options: OpenStoreOptions = {}
): Store {
  const store = resolve(directory);
  let closed = false;
  let releaseLock: (() => Promise<void>) | null = null;
  let lockRequest: Promise<void> | null = null;

  const ensureOpen = (): void => {
    if (closed) {
      throw new UserError("store is closed");
    }
  };

  const ensureLock = async (): Promise<void> => {
    ensureOpen();
    if (releaseLock !== null) {
      return;
    }
    if (lockRequest === null) {
      lockRequest = acquireLock(store, options).then((release) => {
        releaseLock = release;
      });
    }
    try {
      await lockRequest;
    } catch (error) {
      lockRequest = null;
      throw error;
    }
  };

  const beginWrite = async (): Promise<void> => {
    ensureOpen();
    if (!(await exists(store))) {
      throw new UserError(
        `store is not initialized at ${store}; run orch init`
      );
    }
    await ensureLock();
  };

  const api: Store = {
    units: {
      add: async (params) => {
        await beginWrite();
        const row: Unit = {
          id: requiredCell(params.id, "unit id"),
          track: requiredCell(params.track, "track"),
          state: "pending",
          branch: "",
          pr: "",
          sha: "",
          brief:
            params.brief === undefined
              ? ""
              : requiredCell(params.brief, "brief"),
          owner:
            params.owner === undefined
              ? ""
              : requiredCell(params.owner, "owner"),
        };
        const rows = [...(await readUnits(store))];
        if (rows.some((unit) => unit.id === row.id)) {
          throw new UserError(`unit ${row.id} already exists`);
        }
        rows.push(row);
        await saveUnits(store, rows);
        return row;
      },
      set: async (params) => {
        await beginWrite();
        const id = requiredCell(params.id, "unit id");
        const state = requiredCell(params.state, "state");
        const rows = [...(await readUnits(store))];
        const index = rows.findIndex((unit) => unit.id === id);
        const old = rows[index];
        if (index < 0 || old === undefined) {
          throw new NotFoundError(`unit ${id} not found`);
        }
        const row: Unit = {
          ...old,
          state,
          branch:
            params.branch === undefined
              ? old.branch
              : requiredCell(params.branch, "branch"),
          pr:
            params.pr === undefined
              ? old.pr
              : String(positiveInteger(params.pr, "PR")),
          sha:
            params.sha === undefined
              ? old.sha
              : requiredCell(params.sha, "SHA"),
          owner:
            params.owner === undefined
              ? old.owner
              : requiredCell(params.owner, "owner"),
        };
        rows[index] = row;
        await saveUnits(store, rows);
        return row;
      },
      get: async (id) => {
        ensureOpen();
        const cleanId = requiredCell(id, "unit id");
        const row = (await readUnits(store)).find(
          (unit) => unit.id === cleanId
        );
        if (row === undefined) {
          throw new NotFoundError(`unit ${cleanId} not found`);
        }
        return row;
      },
      list: async (params = {}) => {
        ensureOpen();
        const state =
          params.state === undefined
            ? undefined
            : requiredCell(params.state, "state");
        const track =
          params.track === undefined
            ? undefined
            : requiredCell(params.track, "track");
        return (await readUnits(store)).filter(
          (unit) =>
            (state === undefined || unit.state === state) &&
            (track === undefined || unit.track === track)
        );
      },
      counts: async () => {
        ensureOpen();
        return countValues(
          (await readUnits(store)).map((unit) => unit.state)
        );
      },
    },
    ledger: {
      record: async (params) => {
        await beginWrite();
        const verdict = parseVerdict(params.verdict);
        const row: LedgerEntry = {
          pr: String(positiveInteger(params.pr, "PR")),
          sha: requiredCell(params.sha, "SHA"),
          verdict,
          evidence: requiredCell(params.evidence, "evidence"),
          verifier:
            params.verifier === undefined
              ? ""
              : requiredCell(params.verifier, "verifier"),
          ts: new Date().toISOString(),
        };
        const rows = [...(await readLedger(store))];
        const index = rows.findIndex(
          (old) => old.pr === row.pr && old.sha === row.sha
        );
        if (index < 0) {
          rows.push(row);
        } else {
          rows[index] = row;
        }
        await saveLedger(store, rows);
        return row;
      },
      check: async (params) => {
        ensureOpen();
        const pr = String(positiveInteger(params.pr, "PR"));
        const sha = requiredCell(params.sha, "SHA");
        const row = (await readLedger(store)).find(
          (value) => value.pr === pr && value.sha === sha
        );
        if (row === undefined) {
          throw new NotFoundError("NOT-VERIFIED", {
            compact: "NOT-VERIFIED",
            json: { pr, sha, verdict: "NOT-VERIFIED" },
          });
        }
        return row;
      },
      summary: async () => {
        ensureOpen();
        return countValues(
          (await readLedger(store)).map((row) => row.verdict)
        );
      },
    },
    inbox: {
      push: async (params) => {
        await beginWrite();
        const pointer: InboxPointer = {
          ts: new Date().toISOString(),
          agent: requiredCell(params.agent, "agent"),
          unit: requiredCell(params.unit, "unit"),
          status: requiredCell(params.status, "status"),
          report:
            params.report === undefined
              ? ""
              : requiredCell(params.report, "report"),
        };
        const inbox = await ensureInbox(store);
        const timestamp = pointer.ts.replace(/[:.]/g, "-");
        const filename = `${timestamp}-${process.pid}-${randomUUID()}.tsv`;
        const contents = `${pointerCells(pointer).map(cleanCell).join("\t")}\n`;
        await atomicWrite(join(inbox, filename), contents);
        return { pointer, filename };
      },
      drain: async () => {
        await beginWrite();
        const inbox = await ensureInbox(store);
        const rows = (await readPointers(inbox)) ?? [];
        const drained = join(
          store,
          `.inbox-drain-${process.pid}-${randomUUID()}`
        );
        await rename(inbox, drained);
        try {
          await mkdir(inbox);
        } catch (error) {
          await rename(drained, inbox);
          throw error;
        }
        await rm(drained, { recursive: true, force: true });
        return rows;
      },
      peek: async () => {
        ensureOpen();
        // An uninitialized store is an error, not an empty inbox; only a
        // missing inbox directory in an initialized store reads as empty.
        await requiredFile(join(store, "units.tsv"));
        return (await readPointers(join(store, "inbox"))) ?? [];
      },
      count: async () => {
        ensureOpen();
        await requiredFile(join(store, "units.tsv"));
        return ((await readPointers(join(store, "inbox"))) ?? []).length;
      },
    },
    gates: {
      park: async (params) => {
        await beginWrite();
        const gate: OpenGate = {
          kind: "open",
          id: requiredLine(params.id, "gate id"),
          question: requiredLine(params.question, "question"),
          options: requiredLine(params.options, "options"),
          defaultAnswer: requiredLine(
            params.defaultAnswer,
            "default"
          ),
        };
        const rows = [...(await readGates(store))];
        const index = rows.findIndex((old) => old.id === gate.id);
        if (index < 0) {
          rows.push(gate);
        } else {
          rows[index] = gate;
        }
        await atomicWrite(join(store, "gates.md"), renderGates(rows));
        return gate;
      },
      list: async () => {
        ensureOpen();
        return (await readGates(store)).filter(
          (gate): gate is OpenGate => gate.kind === "open"
        );
      },
      resolve: async (params) => {
        await beginWrite();
        const id = requiredLine(params.id, "gate id");
        const rows = [...(await readGates(store))];
        const index = rows.findIndex((gate) => gate.id === id);
        const old = rows[index];
        if (index < 0 || old === undefined) {
          throw new NotFoundError(`gate ${id} not found`);
        }
        const gate: ResolvedGate = {
          kind: "resolved",
          id: old.id,
          question: old.question,
          options: old.options,
          defaultAnswer: old.defaultAnswer,
          answer: requiredLine(params.answer, "answer"),
        };
        rows[index] = gate;
        await atomicWrite(join(store, "gates.md"), renderGates(rows));
        return gate;
      },
    },
    frontier: {
      set: async (params) => {
        await beginWrite();
        const repo = resolve(requiredLine(params.repo, "repo directory"));
        const pin =
          params.prs === undefined
            ? undefined
            : params.prs.map((pr) => positiveInteger(pr, "PR"));
        if (pin !== undefined && new Set(pin).size !== pin.length) {
          throw new UserError("--prs must not contain duplicates");
        }
        const old = await readFrontier(store);
        const frontier = resolveFrontier(repo, params.provider, pin);
        const prs = frontier.prs;
        if (pin !== undefined) {
          validateFrontierPin({
            actual: prs.map((row) => row.pr),
            expected: pin,
            provider: frontier.provider,
          });
        }
        const value: Frontier = {
          generation: old.generation + 1,
          prs,
          lowestUnmerged: prs.find((row) => row.state === "OPEN")?.pr ?? null,
        };
        await atomicWrite(
          join(store, "frontier.json"),
          `${JSON.stringify(value, null, 2)}\n`
        );
        return value;
      },
      show: async () => {
        ensureOpen();
        return readFrontier(store);
      },
      clear: async () => {
        await beginWrite();
        const old = await readFrontier(store);
        const value: Frontier = {
          generation: old.generation + 1,
          prs: [],
          lowestUnmerged: null,
        };
        await atomicWrite(
          join(store, "frontier.json"),
          `${JSON.stringify(value, null, 2)}\n`
        );
        return value;
      },
    },
    standing: {
      show: async () => {
        ensureOpen();
        return readStanding(store);
      },
      add: async (params) => {
        await beginWrite();
        const rows = [...(await readStanding(store))];
        const item: StandingLine = {
          number: rows.length + 1,
          line: requiredLine(params.line, "standing order"),
        };
        rows.push(item);
        await atomicWrite(
          join(store, "preferences.md"),
          `${rows.map((row) => `${row.number}. ${row.line}`).join("\n")}\n`
        );
        return item;
      },
    },
    status: {
      render: async () => {
        await beginWrite();
        const unitRows = await readUnits(store);
        const ledgerRows = await readLedger(store);
        const currentFrontier = await readFrontier(store);
        const gateRows = await readGates(store);
        const currentSummary = summarize(
          unitRows,
          ledgerRows,
          currentFrontier,
          gateRows
        );
        const path = join(store, "status.md");
        const before = (await exists(path))
          ? previousSummary(await readFile(path, "utf8"))
          : null;
        const change = changed(before, currentSummary);
        await atomicWrite(
          path,
          statusMarkdown(
            unitRows,
            ledgerRows,
            currentFrontier,
            gateRows,
            currentSummary
          )
        );
        return {
          units: unitRows,
          ledger: ledgerRows,
          frontier: currentFrontier,
          gates: gateRows,
          summary: currentSummary,
          changed: change,
        };
      },
    },
    init: async () => {
      ensureOpen();
      await mkdir(store, { recursive: true });
      await ensureLock();
      await writeIfMissing(join(store, "units.tsv"), `${UNIT_HEADER}\n`);
      await writeIfMissing(join(store, "ledger.tsv"), `${LEDGER_HEADER}\n`);
      await mkdir(join(store, "inbox"), { recursive: true });
      await writeIfMissing(join(store, "gates.md"), "");
      await writeIfMissing(join(store, "preferences.md"), "");
      await writeIfMissing(join(store, "frontier.json"), "{}\n");
      return { store };
    },
    close: async () => {
      if (closed) {
        return;
      }
      if (lockRequest !== null) {
        try {
          await lockRequest;
        } catch {
          // A failed acquisition has no lock to release.
        }
      }
      const release = releaseLock;
      releaseLock = null;
      closed = true;
      if (release !== null) {
        await release();
      }
    },
  };
  // The file lock excludes other processes, not overlapping calls in this
  // one: a read-modify-write pair can otherwise lose an update. Queue every
  // public call on one in-process tail. No method calls another, so this
  // cannot deadlock.
  let tail: Promise<unknown> = Promise.resolve();
  const serialize = <A extends readonly unknown[], R>(
    fn: (...args: A) => Promise<R>
  ): ((...args: A) => Promise<R>) =>
    (...args: A) => {
      const run = tail.then(
        () => fn(...args),
        () => fn(...args)
      );
      tail = run.then(
        () => undefined,
        () => undefined
      );
      return run;
    };
  const serializeSection = <T extends object>(section: T): T =>
    Object.fromEntries(
      Object.entries(section).map(([name, fn]) => [
        name,
        serialize(fn as (...args: readonly unknown[]) => Promise<unknown>),
      ])
    ) as T;
  return {
    ...api,
    units: serializeSection(api.units),
    ledger: serializeSection(api.ledger),
    inbox: serializeSection(api.inbox),
    gates: serializeSection(api.gates),
    frontier: serializeSection(api.frontier),
    standing: serializeSection(api.standing),
    status: serializeSection(api.status),
    // Close joins the queue so accepted work finishes first; a call submitted
    // after closing begins runs behind it and is rejected by ensureOpen.
    init: serialize(api.init),
    close: serialize(api.close),
  };
}
