"use client";

import { useEffect, useId, useRef, useState, type ClipboardEvent, type DragEvent } from "react";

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

  return <form action={action}>
    <div>
      <label>Ответ на английском
        <input
          ref={inputRef}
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
      </label>
      <div role="status" aria-live="polite" aria-atomic="true">
        {pasteBlocked && <p id={hintId} style={{ marginBlock: ".35rem 0" }}>{PASTE_BLOCKED_HINT}</p>}
      </div>
    </div>
    <button name="step" value={correction ? "correction_write" : "write"}>Ответить</button>
    <button name="step" value={correction ? "correction_skip" : "skip"} formNoValidate>Не знаю</button>
  </form>;
}

export function PronunciationUnavailable({ action }: { action: QuestionAction }) {
  return <>
    <p>Автоматическая оценка произношения пока недоступна.</p>
    <form action={action}><button name="step" value="unavailable">Продолжить без оценки произношения</button></form>
  </>;
}

export function AnswerFeedback({ answer, expected, audio, verdict }: {
  answer: string;
  expected: string;
  audio: string | null;
  verdict?: Verdict;
}) {
  return <>
    {verdict && <h3>{feedback[verdict]}</h3>}
    <p>Ваш ответ: {answer || "—"}</p>
    <p>Правильное написание: <strong lang="en">{expected}</strong></p>
    {audio?.startsWith("https://") && <audio controls preload="none" src={audio} aria-label="Эталонное произношение" style={{ maxWidth: "100%" }} />}
  </>;
}

export type MissedWord = { prompt: string; expected: string };

export function MissedWords({ words }: { words: MissedWord[] }) {
  if (words.length === 0) return null;
  return <>
    <h3>Слова для разбора</h3>
    <ul>{words.map(({ prompt, expected }, index) => <li key={`${prompt}-${index}`}>{prompt} — <span lang="en">{expected}</span></li>)}</ul>
  </>;
}
