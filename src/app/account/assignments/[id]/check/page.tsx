import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { currentAccount, supabase } from "../../../../../server/supabase";
import { FocusTracker } from "../focus-tracker";
import { PronunciationStep } from "../pronunciation-step";
import { AnswerFeedback, MissedWords, WrittenAnswer, type MissedWord, type Verdict } from "../question-controls";
import { submitCheckStep } from "./actions";

type Progress = { question: number; total: number; prompt: string };
type State =
  | { phase: "ready" }
  | { phase: "followup_active" }
  | ({ phase: "question" } & Progress)
  | ({ phase: "pronunciation"; answer: string } & Progress)
  | ({ phase: "feedback"; answer: string; expected: string; audio: string | null; verdict: Verdict } & Progress)
  | {
    phase: "result"; correct: number; total: number; required: number; passed: boolean;
    missed: MissedWord[];
  };

export default async function CheckPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id)) notFound();
  const client = await supabase(true);
  if (!(await currentAccount(client))) redirect("/");
  const { data, error } = await client.rpc("read_assignment_check", { target: id });
  if (error?.code === "42501") notFound();
  const followupPath = `/account/assignments/${id}/followup`;
  if (error?.code === "55000") redirect(followupPath);
  if (error) throw new Error("Assignment check lookup failed");
  const state = data as State;
  if (state.phase === "followup_active") redirect(followupPath);
  const studyPath = `/account/assignments/${id}/study`;
  const action = submitCheckStep.bind(null, id, "question" in state ? state.question : 0);

  return <>
    <p><Link href="/account">Кабинет</Link></p>
    <h1>Проверка слов</h1>
    {state.phase === "ready" && <>
      <p>Вспомните английское слово по русскому переводу.</p>
      <form action={action}><button name="step" value="start">Начать проверку</button></form>
      <Link href={studyPath}>Вернуться к изучению</Link>
    </>}
    {"question" in state && <>
      <FocusTracker sessionKind="check" sessionId={id} question={state.question} phase={state.phase} />
      <p>Слово {state.question} из {state.total}</p>
      <h2>{state.prompt}</h2>
    </>}
    {state.phase === "question" && <WrittenAnswer action={action} />}
    {state.phase === "pronunciation" && <PronunciationStep
      sessionKind="check" sessionId={id} question={state.question} fallbackAction={action}
    />}
    {state.phase === "feedback" && <>
      <AnswerFeedback answer={state.answer} expected={state.expected} audio={state.audio} verdict={state.verdict} />
      <form action={action}><button name="step" value="next">
        {state.question === state.total ? "Показать результат" : "Следующее слово"}
      </button></form>
    </>}
    {state.phase === "result" && <>
      <h2>{state.passed ? "Задание выполнено" : "Задание пока открыто"}</h2>
      <p>Первая проверка: {state.correct} из {state.total}. Для выполнения нужно {state.required}.</p>
      <MissedWords words={state.missed} />
      {!state.passed && <p><Link href={followupPath} prefetch={false}>Разобрать ошибки</Link></p>}
      <Link href={studyPath}>Вернуться к изучению</Link>
    </>}
  </>;
}
