import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { RATE_LIMITED_MESSAGE, RATE_LIMITED_NOTICE } from "../../../../server/rate-limit";
import { currentAccount, supabase } from "../../../../server/supabase";
import { FocusTracker } from "../../assignments/[id]/focus-tracker";
import { PronunciationStep, type PronunciationRestore } from "../../assignments/[id]/pronunciation-step";
import {
  AnswerFeedback, MissedWords, WrittenAnswer,
  type MissedWord, type Verdict,
} from "../../assignments/[id]/question-controls";
import { submitReviewStep } from "../actions";

type Progress = { question: number; total: number; prompt: string; context?: string | null };
type State =
  | ({ phase: "question" | "pronunciation" } & Progress)
  | ({ phase: "feedback"; answer: string; expected: string; audio: string | null; verdict: Verdict } & Progress)
  | { phase: "result"; correct: number; total: number; missed: MissedWord[] };

export default async function ReviewPage({ params, searchParams }: {
  params: Promise<{ id: string }>; searchParams: Promise<{ notice?: string }>;
}) {
  const { id } = await params;
  const rateLimited = (await searchParams).notice === RATE_LIMITED_NOTICE;
  if (!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id)) notFound();

  const client = await supabase(true);
  if (!(await currentAccount(client))) redirect("/");
  const { data, error } = await client.rpc("read_review_session", { target: id });
  if (error?.code === "42501") notFound();
  if (error) throw new Error("Review session lookup failed");
  const state = data as State;

  if (state.phase === "result") {
    return <>
      <h1>Результат повторения</h1>
      <p>Верных ответов — {state.correct} из {state.total}.</p>
      <MissedWords words={state.missed} />
      <Link href="/account#review" prefetch={false}>Вернуться к очереди повторения</Link>
    </>;
  }

  // Restores attempts, issue state and reference audio after a reload (SPEC §8); the word is not passed on.
  let restored: PronunciationRestore | null = null;
  if (state.phase === "pronunciation") {
    const { data: ctx } = await client.rpc("pronunciation_question_context", {
      session_kind: "review", session_id: id, round_number: 0, question: state.question,
    });
    if (ctx) {
      const { attempts_used, max_attempts, issue_recorded, audio } = ctx as PronunciationRestore;
      restored = { attempts_used, max_attempts, issue_recorded, audio };
    }
  }
  const action = submitReviewStep.bind(null, id, state.question);
  return <>
    <FocusTracker sessionKind="review" sessionId={id} question={state.question} phase={state.phase} />
    <p><Link href="/account#review" prefetch={false}>Кабинет</Link></p>
    <h1>Повторение слов</h1>
    {rateLimited && <p role="alert">{RATE_LIMITED_MESSAGE}</p>}
    <p>Слово {state.question} из {state.total}</p>
    <h2>{state.prompt}</h2>
    {state.context && <p>{state.context}</p>}
    {state.phase === "question" && <WrittenAnswer action={action} />}
    {state.phase === "pronunciation" && <PronunciationStep
      key={state.question} sessionKind="review" sessionId={id} question={state.question} fallbackAction={action}
      restored={restored}
    />}
    {state.phase === "feedback" && <>
      <AnswerFeedback answer={state.answer} expected={state.expected} audio={state.audio} verdict={state.verdict} />
      <form action={action}><button name="step" value="next">
        {state.question === state.total ? "Показать результат" : "Следующее слово"}
      </button></form>
    </>}
  </>;
}
