export type SessionKind = "check" | "followup" | "review";
export type WrittenStep = "write" | "skip" | "correction_write" | "correction_skip";

export type SessionAnswerContext = {
  sessionKind: SessionKind;
  sessionId: string;
  roundNumber?: number;
  question: number;
};

export type OfflineAnswerDraft = {
  client_event_id: string;
  session_kind: SessionKind;
  session_id: string;
  round_number: number;
  question: number;
  step: WrittenStep;
  answer: string;
  saved_at: string;
};

export type SaveOfflineDraftInput = {
  client_event_id?: string;
  session_kind: SessionKind;
  session_id: string;
  round_number?: number;
  question: number;
  step: WrittenStep;
  answer: string;
  saved_at?: string;
};

export type SyncOfflineDraftsResult = {
  synced: number;
  discarded: number;
  failed: number;
  shouldRefresh: boolean;
};

export type StorageLike = Pick<Storage, "length" | "key" | "getItem" | "setItem" | "removeItem">;
export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export type ServiceWorkerLike = {
  postMessage: (message: unknown, transfer?: Transferable[]) => void;
};

export type ServiceWorkerContainerLike = {
  controller?: ServiceWorkerLike | null;
  ready?: Promise<{ active?: ServiceWorkerLike | null }>;
};

export const OFFLINE_DRAFT_PREFIX = "sv_offline_draft_v1:";
export const TYPING_DRAFT_PREFIX = "sv_typing_draft_v1:";

export const FORBIDDEN_ANSWER_KEYS = new Set([
  "word",
  "expected",
  "correct_spelling",
  "audio",
  "reference_audio",
  "verdict",
]);

const VALID_SESSION_KINDS = new Set<SessionKind>(["check", "followup", "review"]);
const VALID_STEPS = new Set<WrittenStep>(["write", "skip", "correction_write", "correction_skip"]);

let inFlightSync: Promise<SyncOfflineDraftsResult> | null = null;

function defaultStorage(): StorageLike | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage ?? null;
  } catch {
    return null;
  }
}

function defaultFetch(): FetchLike | null {
  if (typeof globalThis.fetch !== "function") return null;
  return (input, init) => globalThis.fetch(input, init);
}

function normalizeRoundNumber(roundNumber?: number): number {
  return typeof roundNumber === "number" && Number.isInteger(roundNumber) && roundNumber >= 0
    ? roundNumber
    : 0;
}

function createUuid(): string {
  if (typeof globalThis.crypto !== "undefined" && typeof globalThis.crypto.randomUUID === "function") {
    return globalThis.crypto.randomUUID();
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

export function assertNoAnswerKeys(value: unknown, seen = new Set<unknown>()): void {
  if (value === null || typeof value !== "object") return;
  if (seen.has(value)) return;
  seen.add(value);
  if (Array.isArray(value)) {
    for (const item of value) {
      assertNoAnswerKeys(item, seen);
    }
    return;
  }
  for (const [key, entry] of Object.entries(value as Record<string, unknown>)) {
    if (FORBIDDEN_ANSWER_KEYS.has(key.toLowerCase())) {
      throw new Error(`Offline drafts must never store answer key field "${key}"`);
    }
    assertNoAnswerKeys(entry, seen);
  }
}

export function offlineDraftKey(ctx: SessionAnswerContext): string {
  const round = normalizeRoundNumber(ctx.roundNumber);
  return `${OFFLINE_DRAFT_PREFIX}${ctx.sessionKind}:${ctx.sessionId}:${round}:${ctx.question}`;
}

export function typingDraftKey(ctx: SessionAnswerContext): string {
  const round = normalizeRoundNumber(ctx.roundNumber);
  return `${TYPING_DRAFT_PREFIX}${ctx.sessionKind}:${ctx.sessionId}:${round}:${ctx.question}`;
}

function parseOfflineDraft(raw: string | null): OfflineAnswerDraft | null {
  if (!raw) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
  try {
    assertNoAnswerKeys(parsed);
  } catch {
    return null;
  }
  const obj = parsed as Record<string, unknown>;
  if (
    typeof obj.client_event_id !== "string"
    || obj.client_event_id.trim().length < 1
    || obj.client_event_id.trim().length > 120
    || typeof obj.session_kind !== "string"
    || !VALID_SESSION_KINDS.has(obj.session_kind as SessionKind)
    || typeof obj.session_id !== "string"
    || obj.session_id.length === 0
    || typeof obj.round_number !== "number"
    || !Number.isInteger(obj.round_number)
    || obj.round_number < 0
    || typeof obj.question !== "number"
    || !Number.isInteger(obj.question)
    || obj.question < 1
    || typeof obj.step !== "string"
    || !VALID_STEPS.has(obj.step as WrittenStep)
    || typeof obj.answer !== "string"
    || typeof obj.saved_at !== "string"
  ) {
    return null;
  }
  return {
    client_event_id: obj.client_event_id.trim(),
    session_kind: obj.session_kind as SessionKind,
    session_id: obj.session_id,
    round_number: obj.round_number,
    question: obj.question,
    step: obj.step as WrittenStep,
    answer: obj.answer.slice(0, 250),
    saved_at: obj.saved_at,
  };
}

export function getOfflineDraft(
  ctx: SessionAnswerContext,
  storage: StorageLike | null = defaultStorage(),
): OfflineAnswerDraft | null {
  if (!storage) return null;
  try {
    return parseOfflineDraft(storage.getItem(offlineDraftKey(ctx)));
  } catch {
    return null;
  }
}

export function saveOfflineDraft(
  input: SaveOfflineDraftInput,
  storage: StorageLike | null = defaultStorage(),
): OfflineAnswerDraft {
  assertNoAnswerKeys(input);
  const roundNumber = normalizeRoundNumber(input.round_number);
  const ctx: SessionAnswerContext = {
    sessionKind: input.session_kind,
    sessionId: input.session_id,
    roundNumber,
    question: input.question,
  };
  const existing = getOfflineDraft(ctx, storage);
  const requestedId = typeof input.client_event_id === "string" ? input.client_event_id.trim() : "";
  const clientEventId = existing?.client_event_id
    || (requestedId.length >= 1 && requestedId.length <= 120 ? requestedId : createUuid());
  const isSkip = input.step === "skip" || input.step === "correction_skip";
  const draft: OfflineAnswerDraft = {
    client_event_id: clientEventId,
    session_kind: input.session_kind,
    session_id: input.session_id,
    round_number: roundNumber,
    question: input.question,
    step: input.step,
    answer: isSkip ? "" : String(input.answer ?? "").slice(0, 250),
    saved_at: input.saved_at ?? new Date().toISOString(),
  };
  if (storage) {
    try {
      storage.setItem(offlineDraftKey(ctx), JSON.stringify(draft));
    } catch {
      // Ignore storage quota errors cleanly.
    }
  }
  return draft;
}

export function removeOfflineDraft(
  ctx: SessionAnswerContext,
  storage: StorageLike | null = defaultStorage(),
): void {
  if (!storage) return;
  try {
    storage.removeItem(offlineDraftKey(ctx));
  } catch {
    // Ignore storage errors cleanly.
  }
}

export function listOfflineDrafts(
  storage: StorageLike | null = defaultStorage(),
): OfflineAnswerDraft[] {
  if (!storage) return [];
  const entries: Array<{ key: string; draft: OfflineAnswerDraft }> = [];
  try {
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      if (!key || !key.startsWith(OFFLINE_DRAFT_PREFIX)) continue;
      const draft = parseOfflineDraft(storage.getItem(key));
      if (draft) {
        entries.push({ key, draft });
      }
    }
  } catch {
    return [];
  }
  entries.sort((a, b) => {
    const timeCmp = a.draft.saved_at.localeCompare(b.draft.saved_at);
    return timeCmp !== 0 ? timeCmp : a.key.localeCompare(b.key);
  });
  return entries.map((entry) => entry.draft);
}

export function getTypingDraft(
  ctx: SessionAnswerContext,
  storage: StorageLike | null = defaultStorage(),
): string {
  if (!storage) return "";
  try {
    const value = storage.getItem(typingDraftKey(ctx));
    return typeof value === "string" ? value.slice(0, 250) : "";
  } catch {
    return "";
  }
}

export function saveTypingDraft(
  ctx: SessionAnswerContext,
  answer: string,
  storage: StorageLike | null = defaultStorage(),
): void {
  if (!storage) return;
  try {
    const key = typingDraftKey(ctx);
    if (answer.length === 0) {
      storage.removeItem(key);
    } else {
      storage.setItem(key, answer.slice(0, 250));
    }
  } catch {
    // Ignore storage errors cleanly.
  }
}

export function removeTypingDraft(
  ctx: SessionAnswerContext,
  storage: StorageLike | null = defaultStorage(),
): void {
  if (!storage) return;
  try {
    storage.removeItem(typingDraftKey(ctx));
  } catch {
    // Ignore storage errors cleanly.
  }
}

async function runSyncOfflineDrafts(
  storage: StorageLike,
  fetchImpl: FetchLike,
): Promise<SyncOfflineDraftsResult> {
  const drafts = listOfflineDrafts(storage);
  let synced = 0;
  let discarded = 0;
  let failed = 0;
  let shouldRefresh = false;

  for (const draft of drafts) {
    const ctx: SessionAnswerContext = {
      sessionKind: draft.session_kind,
      sessionId: draft.session_id,
      roundNumber: draft.round_number,
      question: draft.question,
    };
    try {
      const response = await fetchImpl(`/api/sessions/${encodeURIComponent(draft.session_id)}/answers`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          client_event_id: draft.client_event_id,
          session_kind: draft.session_kind,
          round_number: draft.round_number,
          question: draft.question,
          step: draft.step,
          answer: draft.answer,
        }),
      });

      if (response.status === 200) {
        removeOfflineDraft(ctx, storage);
        removeTypingDraft(ctx, storage);
        synced += 1;
        shouldRefresh = true;
      } else if (response.status === 409) {
        removeOfflineDraft(ctx, storage);
        removeTypingDraft(ctx, storage);
        discarded += 1;
        shouldRefresh = true;
      } else if (response.status === 400 || response.status === 403 || response.status === 404) {
        removeOfflineDraft(ctx, storage);
        removeTypingDraft(ctx, storage);
        discarded += 1;
      } else {
        // 401, 429, 5xx: retain draft and defer further sync attempts.
        failed += 1;
        break;
      }
    } catch {
      // Network failure: retain draft and stop sync loop.
      failed += 1;
      break;
    }
  }

  return { synced, discarded, failed, shouldRefresh };
}

export function syncOfflineDrafts(
  storage: StorageLike | null = defaultStorage(),
  fetchImpl: FetchLike | null = defaultFetch(),
): Promise<SyncOfflineDraftsResult> {
  if (!storage || !fetchImpl) {
    return Promise.resolve({ synced: 0, discarded: 0, failed: 0, shouldRefresh: false });
  }
  if (inFlightSync) {
    return inFlightSync;
  }
  inFlightSync = runSyncOfflineDrafts(storage, fetchImpl).finally(() => {
    inFlightSync = null;
  });
  return inFlightSync;
}

export function clearAllLocalDrafts(storage: StorageLike | null = defaultStorage()): void {
  if (!storage) return;
  try {
    const keysToRemove: string[] = [];
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      if (key && (key.startsWith(OFFLINE_DRAFT_PREFIX) || key.startsWith(TYPING_DRAFT_PREFIX))) {
        keysToRemove.push(key);
      }
    }
    for (const key of keysToRemove) {
      storage.removeItem(key);
    }
  } catch {
    // Ignore storage errors cleanly.
  }
}

export type ClearUserCacheOptions = {
  storage?: StorageLike | null;
  serviceWorker?: ServiceWorkerContainerLike | null;
  timeoutMs?: number;
};

export async function clearUserCacheAndDrafts(options?: ClearUserCacheOptions): Promise<void> {
  const storage = options && "storage" in options ? options.storage ?? null : defaultStorage();
  clearAllLocalDrafts(storage);

  const swContainer = options && "serviceWorker" in options
    ? options.serviceWorker ?? null
    : (typeof navigator !== "undefined" && "serviceWorker" in navigator
      ? (navigator.serviceWorker as ServiceWorkerContainerLike)
      : null);

  if (!swContainer) return;

  const timeoutMs = options?.timeoutMs ?? 500;
  const deadline = Date.now() + timeoutMs;

  let worker: ServiceWorkerLike | null = swContainer.controller ?? null;
  if (!worker && swContainer.ready) {
    let readyTimer: ReturnType<typeof setTimeout> | undefined;
    try {
      const remaining = Math.max(0, deadline - Date.now());
      const reg = await Promise.race([
        swContainer.ready,
        new Promise<null>((resolve) => {
          readyTimer = setTimeout(() => resolve(null), remaining);
        }),
      ]);
      worker = reg?.active ?? null;
    } catch {
      worker = null;
    } finally {
      if (readyTimer !== undefined) clearTimeout(readyTimer);
    }
  }

  if (!worker) return;

  if (typeof MessageChannel === "undefined") {
    try {
      worker.postMessage({ type: "CLEAR_USER_CACHE" });
    } catch {
      // Ignore postMessage failure.
    }
    return;
  }

  const remaining = Math.max(0, deadline - Date.now());
  await new Promise<void>((resolve) => {
    const channel = new MessageChannel();
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try {
        channel.port1.close();
        channel.port2.close();
      } catch {
        // Ignore close errors.
      }
      resolve();
    };
    const timer = setTimeout(finish, remaining);
    channel.port1.onmessage = () => {
      finish();
    };
    try {
      worker.postMessage({ type: "CLEAR_USER_CACHE" }, [channel.port2]);
    } catch {
      finish();
    }
  });
}
