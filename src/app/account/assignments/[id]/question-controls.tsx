type QuestionAction = (form: FormData) => Promise<void>;
export type Verdict = "correct" | "spelling" | "incorrect";

const feedback = {
  correct: "Верно",
  spelling: "Засчитано с опечаткой",
  incorrect: "Ответ не засчитан",
};

export function WrittenAnswer({ action, correction = false }: { action: QuestionAction; correction?: boolean }) {
  return <form action={action}>
    <label>Ответ на английском
      <input name="answer" lang="en" autoComplete="off" autoCapitalize="none" spellCheck={false} maxLength={250} required />
    </label>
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
