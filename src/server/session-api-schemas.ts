export const SESSION_KINDS = ["check", "followup", "review"] as const;
export type SessionKind = (typeof SESSION_KINDS)[number];

export const ANSWER_STEPS = ["write", "skip", "correction_write", "correction_skip"] as const;
export type AnswerStep = (typeof ANSWER_STEPS)[number];

export const SESSION_CONFLICT_ERRORS = [
  "already_answered",
  "session_finished",
  "session_not_started",
  "session_incomplete",
  "question_out_of_order",
  "client_event_id_conflict",
] as const;
export type SessionConflictError = (typeof SESSION_CONFLICT_ERRORS)[number];

const SESSION_KIND_SET = new Set<string>(SESSION_KINDS);
const ANSWER_STEP_SET = new Set<string>(ANSWER_STEPS);
const CONFLICT_ERROR_SET = new Set<string>(SESSION_CONFLICT_ERRORS);
const UUID_PATTERN = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export type ValidatedSessionAnswerInput = {
  client_event_id: string;
  question: number;
  written: string;
  session_kind: SessionKind | null;
  round_number: number | null;
  step: AnswerStep | null;
};

export type ValidatedSessionFinishInput = {
  session_kind: SessionKind | null;
  round_number: number | null;
};

export type MissedWordItem = {
  expected: string;
  prompt: string;
  answer: string | null;
  verdict: "incorrect" | "spelling";
};

export type SessionAnswerResponse =
  | {
    session_id: string;
    session_kind: SessionKind;
    round_number: number;
    question: number;
    phase: "pronunciation";
    answer: string;
    accepted: true;
    replayed: boolean;
    client_event_id: string;
  }
  | {
    session_id: string;
    session_kind: "followup";
    round_number: number;
    question: number;
    phase: "correction_feedback";
    answer: string;
    verdict: "correct" | "spelling" | "incorrect";
    expected?: string;
    audio?: string | null;
    accepted: true;
    replayed: boolean;
    client_event_id: string;
  }
  | {
    session_id: string;
    session_kind: SessionKind;
    round_number: number;
    question: number;
    phase: "feedback";
    answer: string;
    verdict: "correct" | "spelling" | "incorrect";
    pronunciation: string;
    expected?: string;
    audio?: string | null;
    accepted: true;
    replayed: true;
    client_event_id: string;
  };

export type SessionFinishResponse =
  | {
    session_id: string;
    session_kind: "check";
    phase: "result";
    already_finished: boolean;
    correct: number;
    total: number;
    required: number;
    passed: boolean;
    missed: MissedWordItem[];
  }
  | {
    session_id: string;
    session_kind: "followup";
    round_number: number;
    round: number;
    phase: "retake_ready";
    already_finished: boolean;
  }
  | {
    session_id: string;
    session_kind: "followup";
    round_number: number;
    phase: "result";
    already_finished: boolean;
    first_correct: number;
    correct: number;
    total: number;
    required: number;
    passed: boolean;
    attempts: number;
    pause: boolean;
    next_round: number;
    missed: MissedWordItem[];
  }
  | {
    session_id: string;
    id: string;
    session_kind: "review";
    phase: "result";
    already_finished: boolean;
    correct: number;
    total: number;
    missed: MissedWordItem[];
  };

export type ParseResult<T> =
  | { ok: true; data: T; error?: never }
  | { ok: false; data?: never; error: "invalid_json" | "invalid_payload" };

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function isUuid(value: unknown): value is string {
  return typeof value === "string" && UUID_PATTERN.test(value);
}

export function isConflictErrorMessage(message: unknown): message is SessionConflictError {
  return typeof message === "string" && CONFLICT_ERROR_SET.has(message);
}

export function noStoreJson(body: unknown, status = 200): Response {
  return Response.json(body, {
    status,
    headers: { "Cache-Control": "private, no-store" },
  });
}

export function parseSessionAnswerPayload(body: unknown): ParseResult<ValidatedSessionAnswerInput> {
  if (!isPlainObject(body)) {
    return { ok: false, error: "invalid_payload" };
  }

  const rawEventId = body.client_event_id;
  if (typeof rawEventId !== "string") {
    return { ok: false, error: "invalid_payload" };
  }
  const clientEventId = rawEventId.trim();
  if (clientEventId.length < 1 || clientEventId.length > 120) {
    return { ok: false, error: "invalid_payload" };
  }

  const question = body.question;
  if (typeof question !== "number" || !Number.isInteger(question) || question < 1) {
    return { ok: false, error: "invalid_payload" };
  }

  const rawKind = body.session_kind;
  let sessionKind: SessionKind | null = null;
  if (rawKind !== undefined) {
    if (typeof rawKind !== "string" || !SESSION_KIND_SET.has(rawKind)) {
      return { ok: false, error: "invalid_payload" };
    }
    sessionKind = rawKind as SessionKind;
  }

  const rawRound = body.round_number;
  let roundNumber: number | null = null;
  if (rawRound !== undefined) {
    if (typeof rawRound !== "number" || !Number.isInteger(rawRound) || rawRound < 0) {
      return { ok: false, error: "invalid_payload" };
    }
    roundNumber = rawRound;
  }

  const rawStep = body.step;
  let step: AnswerStep | null = null;
  if (rawStep !== undefined) {
    if (typeof rawStep !== "string" || !ANSWER_STEP_SET.has(rawStep)) {
      return { ok: false, error: "invalid_payload" };
    }
    step = rawStep as AnswerStep;
  }

  const rawSkip = body.skip;
  if (rawSkip !== undefined && typeof rawSkip !== "boolean") {
    return { ok: false, error: "invalid_payload" };
  }

  if (rawSkip === true && (step === "write" || step === "correction_write")) {
    return { ok: false, error: "invalid_payload" };
  }
  if (rawSkip === false && (step === "skip" || step === "correction_skip")) {
    return { ok: false, error: "invalid_payload" };
  }

  const isSkip = rawSkip === true || step === "skip" || step === "correction_skip";
  const rawAnswer = body.answer;
  if (isSkip) {
    if (rawAnswer !== undefined && (typeof rawAnswer !== "string" || rawAnswer.length > 250)) {
      return { ok: false, error: "invalid_payload" };
    }
    return {
      ok: true,
      data: {
        client_event_id: clientEventId,
        question,
        written: "",
        session_kind: sessionKind,
        round_number: roundNumber,
        step,
      },
    };
  }

  if (typeof rawAnswer !== "string" || rawAnswer.length > 250) {
    return { ok: false, error: "invalid_payload" };
  }

  return {
    ok: true,
    data: {
      client_event_id: clientEventId,
      question,
      written: rawAnswer,
      session_kind: sessionKind,
      round_number: roundNumber,
      step,
    },
  };
}

export async function parseSessionFinishRequest(request: Request): Promise<ParseResult<ValidatedSessionFinishInput>> {
  let rawText: string;
  try {
    rawText = await request.text();
  } catch {
    return { ok: false, error: "invalid_json" };
  }

  if (rawText.trim().length === 0) {
    return { ok: true, data: { session_kind: null, round_number: null } };
  }

  let body: unknown;
  try {
    body = JSON.parse(rawText);
  } catch {
    return { ok: false, error: "invalid_json" };
  }

  if (!isPlainObject(body)) {
    return { ok: false, error: "invalid_payload" };
  }

  const rawKind = body.session_kind;
  let sessionKind: SessionKind | null = null;
  if (rawKind !== undefined) {
    if (typeof rawKind !== "string" || !SESSION_KIND_SET.has(rawKind)) {
      return { ok: false, error: "invalid_payload" };
    }
    sessionKind = rawKind as SessionKind;
  }

  const rawRound = body.round_number;
  let roundNumber: number | null = null;
  if (rawRound !== undefined) {
    if (typeof rawRound !== "number" || !Number.isInteger(rawRound) || rawRound < 0) {
      return { ok: false, error: "invalid_payload" };
    }
    roundNumber = rawRound;
  }

  return {
    ok: true,
    data: {
      session_kind: sessionKind,
      round_number: roundNumber,
    },
  };
}
