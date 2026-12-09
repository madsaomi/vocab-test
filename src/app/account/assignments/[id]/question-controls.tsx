"use client";

import { useEffect, useId, useRef, useState, type ClipboardEvent, type DragEvent } from "react";
import { CircleAlertIcon, CircleCheckIcon, CircleXIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

type QuestionAction = (form: FormData) => Promise<void>;
export type Verdict = "correct" | "spelling" | "incorrect";

const PASTE_BLOCKED_HINT = "Вставка в этом поле отключена — введите слово вручную.";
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

export function WrittenAnswer({ action, correction = false }: { action: QuestionAction; correction?: boolean }) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const hintId = useId();
  const inputId = useId();
  const [pasteBlocked, setPasteBlocked] = useState(false);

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

  return <form action={action} className="flex flex-col gap-4">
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
          aria-describedby={pasteBlocked ? hintId : undefined}
          onPaste={handlePaste}
          onDrop={handleDrop}
          onChange={() => {
            if (pasteBlocked) setPasteBlocked(false);
          }}
        />
      <div role="status" aria-live="polite" aria-atomic="true">
        {pasteBlocked && <p id={hintId} className="text-sm text-warning-foreground dark:text-warning">{PASTE_BLOCKED_HINT}</p>}
      </div>
    </div>
    {/* "Ответить" comes first in the DOM: Enter in the field submits the form with the first
        submit button, and that must never be "Не знаю". row-reverse keeps it on the right. */}
    <div className="action-dock flex flex-col gap-2 sm:flex-row-reverse sm:justify-start">
      <Button name="step" value={correction ? "correction_write" : "write"} className="sm:min-w-36">Ответить</Button>
      <Button name="step" value={correction ? "correction_skip" : "skip"} formNoValidate variant="outline">Не знаю</Button>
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
