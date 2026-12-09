import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { isRateLimited, RATE_LIMITED_MESSAGE, RATE_LIMITED_NOTICE } from "../../../../server/rate-limit";
import { currentAccount, supabase } from "../../../../server/supabase";
import { pronunciationNeedsWav } from "../../../../server/pronunciation";
import { FocusTracker } from "../../assignments/[id]/focus-tracker";
import { PronunciationStep, type PronunciationRestore } from "../../assignments/[id]/pronunciation-step";
import {
  AnswerFeedback, MissedWords, WrittenAnswer,
  type MissedWord, type Verdict,
} from "../../assignments/[id]/question-controls";
import { ActionRow, QuestionPrompt, ResultHeadline, SessionCard } from "../../assignments/[id]/session-ui";
import { submitReviewStep } from "../actions";
import { Button, buttonVariants } from "@/components/ui/button";
import { Notice, Page, PageHeader } from "@/components/app/page";

type Progress = { question: number; total: number; prompt: string; context?: string | null };
type State =
  | ({ phase: "question" | "pronunciation" } & Progress)
  | ({ phase: "feedback"; answer: string; expected: string; audio: string | null; verdict: Verdict } & Progress)
  | { phase: "result"; correct: number; total: number; missed: MissedWord[] };

export default async function ReviewPage({ params, searchParams }: {
  params: Promise<{ id: string }>; searchParams: Promise<{ notice?: string }>;
}) {
  const { id } = await params;
  let rateLimited = (await searchParams).notice === RATE_LIMITED_NOTICE;
  if (!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id)) notFound();

  const client = await supabase(true);
  if (!(await currentAccount(client))) redirect("/");
  const { data, error } = await client.rpc("read_review_session", { target: id });
  if (error?.code === "42501") notFound();
  if (error) throw new Error("Review session lookup failed");
  const state = data as State;

  if (state.phase === "result") {
    return <Page>
      <PageHeader title="Результат повторения" back={{ href: "/account#review", label: "Кабинет", prefetch: false }} />
      <SessionCard>
        <ResultHeadline passed={state.correct === state.total} title="Повторение завершено" correct={state.correct} total={state.total}>
          Верных ответов
        </ResultHeadline>
        <MissedWords words={state.missed} />
        <ActionRow>
          <Link href="/account#review" prefetch={false} className={buttonVariants()}>Вернуться к очереди повторения</Link>
        </ActionRow>
      </SessionCard>
    </Page>;
  }

  // Restores attempts, issue state and reference audio after a reload (SPEC §8); the word is not passed on.
  let restored: PronunciationRestore | null = null;
  if (state.phase === "pronunciation") {
    const { data: ctx, error: ctxError } = await client.rpc("pronunciation_question_context", {
      session_kind: "review", session_id: id, round_number: 0, question: state.question,
    });
    // Over the limit the step would look like a first attempt: say why instead (SPEC §8, §12).
    if (isRateLimited(ctxError)) rateLimited = true;
    if (ctx) {
      const { attempts_used, max_attempts, issue_recorded, audio } = ctx as PronunciationRestore;
      restored = { attempts_used, max_attempts, issue_recorded, audio };
    }
  }
  const action = submitReviewStep.bind(null, id, state.question);
  return <Page>
    <FocusTracker sessionKind="review" sessionId={id} question={state.question} phase={state.phase} />
    <PageHeader title="Повторение слов" back={{ href: "/account#review", label: "Кабинет", prefetch: false }} />
    {rateLimited && <Notice tone="error">{RATE_LIMITED_MESSAGE}</Notice>}
    <SessionCard>
      <QuestionPrompt question={state.question} total={state.total} prompt={state.prompt} context={state.context} />
      {state.phase === "question" && (
        <WrittenAnswer
          key={state.question}
          action={action}
          sessionContext={{ sessionKind: "review", sessionId: id, roundNumber: 0, question: state.question }}
        />
      )}
      {state.phase === "pronunciation" && <PronunciationStep
        key={state.question} sessionKind="review" sessionId={id} question={state.question} fallbackAction={action}
        restored={restored}
        useWav={pronunciationNeedsWav()}
      />}
      {state.phase === "feedback" && <>
        <AnswerFeedback answer={state.answer} expected={state.expected} audio={state.audio} verdict={state.verdict} />
        <ActionRow>
          <form action={action}><Button name="step" value="next">
            {state.question === state.total ? "Показать результат" : "Следующее слово"}
          </Button></form>
        </ActionRow>
      </>}
    </SessionCard>
  </Page>;
}
