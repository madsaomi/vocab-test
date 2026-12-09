"use client";

import { useRouter } from "next/navigation";
import {
  useEffect, useId, useMemo, useRef, useState,
  type ClipboardEvent, type DragEvent, type FormEvent,
} from "react";
import { CircleAlertIcon, CircleCheckIcon, CircleXIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  getOfflineDraft, getTypingDraft, removeOfflineDraft, removeTypingDraft,
  saveOfflineDraft, saveTypingDraft,
  type SessionAnswerContext, type WrittenStep,
} from "@/lib/offline-drafts";
import { cn } from "@/lib/utils";

type QuestionAction = (form: FormData) => Promise<void>;
export type Verdict = "correct" | "spelling" | "incorrect";

const PASTE_BLOCKED_HINT = "Вставка в этом поле отключена — введите слово вручную.";
const OFFLINE_SAVED_BANNER =
  "Нет подключения к сети. Ответ сохранён локально и будет отправлен автоматически при восстановлении связи.";
const BLOCKED_BEFOREINPUT_TYPES = new Set([
  "insertFromPaste",
  "insertFromPasteAsQuotation",
  "insertFromDrop",
]);

const feedback = {
  correct: "Верно",
  spelling: "Засчитано с опечаткой",
  incorrect: "Ответ не засчитан",
};

export function WrittenAnswer({
  action,
  correction = false,
  sessionContext,
}: {
  action: QuestionAction;
  correction?: boolean;
  sessionContext?: SessionAnswerContext;
}) {
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const clientEventIdRef = useRef<string | null>(null);
  const hintId = useId();
  const inputId = useId();
  const [pasteBlocked, setPasteBlocked] = useState(false);
  const [answer, setAnswer] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submittedLock, setSubmittedLock] = useState(false);
  const [offlineSaved, setOfflineSaved] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const slot = useMemo<SessionAnswerContext | null>(() => {
    if (!sessionContext) return null;
    return {
      sessionKind: sessionContext.sessionKind,
      sessionId: sessionContext.sessionId,
      roundNumber: sessionContext.roundNumber ?? 0,
      question: sessionContext.question,
    };
  }, [
    sessionContext?.sessionKind,
    sessionContext?.sessionId,
    sessionContext?.roundNumber,
    sessionContext?.question,
  ]);

  useEffect(() => {
    if (!slot) return;
    setSubmitting(false);
    setSubmittedLock(false);
    setErrorMessage(null);
    const existingDraft = getOfflineDraft(slot);
    if (existingDraft) {
      clientEventIdRef.current = existingDraft.client_event_id;
      setOfflineSaved(true);
      setAnswer(
        existingDraft.step === "write" || existingDraft.step === "correction_write"
          ? existingDraft.answer
          : "",
      );
      return;
    }
    clientEventIdRef.current = typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
    setOfflineSaved(false);
    setAnswer(getTypingDraft(slot));
  }, [slot]);

  useEffect(() => {
    const input = inputRef.current;
    if (!input) return;

    const handleBeforeInput = (event: Event) => {
      const inputType = (event as InputEvent).inputType;
      if (typeof inputType === "string" && BLOCKED_BEFOREINPUT_TYPES.has(inputType)) {
        event.preventDefault();
        setPasteBlocked(true);
      }
    };

    input.addEventListener("beforeinput", handleBeforeInput);
    return () => {
      input.removeEventListener("beforeinput", handleBeforeInput);
    };
  }, []);

  function handlePaste(event: ClipboardEvent<HTMLInputElement>) {
    event.preventDefault();
    setPasteBlocked(true);
  }

  function handleDrop(event: DragEvent<HTMLInputElement>) {
    event.preventDefault();
    setPasteBlocked(true);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    if (!slot) return;
    event.preventDefault();
    if (submitting || submittedLock) return;

    const nativeEvent = event.nativeEvent as SubmitEvent | undefined;
    const submitter = nativeEvent?.submitter as HTMLButtonElement | HTMLInputElement | null | undefined;
    const submitterStep = submitter?.name === "step" ? submitter.value : undefined;
    const fallbackStep: WrittenStep = correction ? "correction_write" : "write";
    const step: WrittenStep =
      submitterStep === "write"
      || submitterStep === "skip"
      || submitterStep === "correction_write"
      || submitterStep === "correction_skip"
        ? submitterStep
        : fallbackStep;

    const isSkip = step === "skip" || step === "correction_skip";
    const written = isSkip ? "" : answer;

    if (!clientEventIdRef.current) {
      const existing = getOfflineDraft(slot);
      clientEventIdRef.current = existing?.client_event_id
        ?? (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
          ? crypto.randomUUID()
          : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`);
    }
    const clientEventId = clientEventIdRef.current;

    const persistLocally = () => {
      const saved = saveOfflineDraft({
        client_event_id: clientEventId,
        session_kind: slot.sessionKind,
        session_id: slot.sessionId,
        round_number: slot.roundNumber ?? 0,
        question: slot.question,
        step,
        answer: written,
      });
      clientEventIdRef.current = saved.client_event_id;
      removeTypingDraft(slot);
      setOfflineSaved(true);
      setErrorMessage(null);
    };

    if (typeof navigator !== "undefined" && !navigator.onLine) {
      persistLocally();
      return;
    }

    setSubmitting(true);
    setErrorMessage(null);
    try {
      const response = await fetch(`/api/sessions/${encodeURIComponent(slot.sessionId)}/answers`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          client_event_id: clientEventId,
          session_kind: slot.sessionKind,
          round_number: slot.roundNumber ?? 0,
          question: slot.question,
          step,
          answer: written,
        }),
      });

      if (response.ok || response.status === 409) {
        removeOfflineDraft(slot);
        removeTypingDraft(slot);
        setOfflineSaved(false);
        setSubmittedLock(true);
        router.refresh();
        return;
      }

      if (response.status === 429) {
        setErrorMessage("Слишком много попыток подряд. Подождите минуту и попробуйте снова.");
        return;
      }

      if (response.status === 401) {
        persistLocally();
        setErrorMessage("Сессия истекла. Войдите снова — ответ сохранён локально.");
        return;
      }

      if (response.status >= 500) {
        persistLocally();
        return;
      }

      setErrorMessage("Не удалось отправить ответ. Обновите страницу и попробуйте снова.");
    } catch {
      persistLocally();
    } finally {
      setSubmitting(false);
    }
  }

  const controlsDisabled = submitting || submittedLock;

  return <form action={action} onSubmit={slot ? handleSubmit : undefined} className="flex flex-col gap-4">
    <div className="flex flex-col gap-2">
      <label htmlFor={inputId} className="text-sm font-medium">Ответ на английском</label>
        <Input
          id={inputId}
          ref={inputRef}
          className="h-16 rounded-2xl px-5 text-2xl"
          name="answer"
          lang="en"
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          maxLength={250}
          required
          disabled={controlsDisabled}
          value={answer}
          aria-describedby={pasteBlocked ? hintId : undefined}
          onPaste={handlePaste}
          onDrop={handleDrop}
          onChange={(event) => {
            const nextValue = event.target.value;
            setAnswer(nextValue);
            if (pasteBlocked) setPasteBlocked(false);
            if (errorMessage) setErrorMessage(null);
            if (slot) saveTypingDraft(slot, nextValue);
          }}
        />
      <div role="status" aria-live="polite" aria-atomic="true" className="flex flex-col gap-2">
        {pasteBlocked && <p id={hintId} className="text-sm text-warning-foreground dark:text-warning">{PASTE_BLOCKED_HINT}</p>}
        {offlineSaved && (
          <p className="rounded-xl border border-warning/40 bg-warning/10 px-3 py-2 text-sm text-warning-foreground dark:text-warning">
            {OFFLINE_SAVED_BANNER}
          </p>
        )}
        {errorMessage && (
          <p className="rounded-xl border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
            {errorMessage}
          </p>
        )}
      </div>
    </div>
    {/* "Ответить" comes first in the DOM: Enter in the field submits the form with the first
        submit button, and that must never be "Не знаю". row-reverse keeps it on the right. */}
    <div className="action-dock flex flex-col gap-2 sm:flex-row-reverse sm:justify-start">
      <Button name="step" value={correction ? "correction_write" : "write"} disabled={controlsDisabled} className="sm:min-w-36">Ответить</Button>
      <Button name="step" value={correction ? "correction_skip" : "skip"} formNoValidate variant="outline" disabled={controlsDisabled}>Не знаю</Button>
    </div>
  </form>;
}

export function PronunciationUnavailable({ action }: { action: QuestionAction }) {
  return <div className="flex flex-col gap-3">
    <p className="text-muted-foreground">Автоматическая оценка произношения пока недоступна.</p>
    <form action={action}><Button name="step" value="unavailable" className="w-full">Продолжить без оценки произношения</Button></form>
  </div>;
}

const verdictStyles = {
  correct: { icon: CircleCheckIcon, className: "border-success/30 bg-success/10 text-success" },
  spelling: { icon: CircleAlertIcon, className: "border-warning/40 bg-warning/10 text-warning-foreground dark:text-warning" },
  incorrect: { icon: CircleXIcon, className: "border-destructive/30 bg-destructive/10 text-destructive" },
};

export function AnswerFeedback({ answer, expected, audio, verdict }: {
  answer: string;
  expected: string;
  audio: string | null;
  verdict?: Verdict;
}) {
  const style = verdict ? verdictStyles[verdict] : null;
  const Icon = style?.icon;
  return <div className="flex flex-col gap-4">
    {verdict && style && Icon && <h3 className={cn("flex items-center gap-3 rounded-2xl border px-4 py-3 text-lg font-semibold animate-in fade-in zoom-in-95 duration-300", style.className)}>
      <Icon className="size-6 shrink-0" aria-hidden="true" />{feedback[verdict]}
    </h3>}
    <dl className="grid divide-y rounded-2xl border sm:grid-cols-2 sm:divide-x sm:divide-y-0">
      <div className="flex flex-col gap-1 p-4">
        <dt className="text-sm text-muted-foreground">Ваш ответ</dt>
        <dd lang="en" className="text-xl break-words">{answer || "—"}</dd>
      </div>
      <div className="flex flex-col gap-1 p-4">
        <dt className="text-sm text-muted-foreground">Правильное написание</dt>
        <dd lang="en" className="font-display text-2xl font-semibold break-words">{expected}</dd>
      </div>
    </dl>
    {audio?.startsWith("https://") && <audio controls preload="none" src={audio} aria-label="Эталонное произношение" className="w-full" />}
  </div>;
}

export type MissedWord = { prompt: string; expected: string };

export function MissedWords({ words }: { words: MissedWord[] }) {
  if (words.length === 0) return null;
  return <div className="flex flex-col gap-3">
    <h3 className="font-semibold">Слова для разбора</h3>
    <ul className="divide-y rounded-2xl border bg-card">
      {words.map(({ prompt, expected }, index) => <li key={`${prompt}-${index}`} className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-4 py-3">
        <span>{prompt}</span>
        <span lang="en" className="font-display text-lg font-semibold">{expected}</span>
      </li>)}
    </ul>
  </div>;
}
