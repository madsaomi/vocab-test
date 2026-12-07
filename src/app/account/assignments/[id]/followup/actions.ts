"use server";

import { notFound, redirect } from "next/navigation";
import { isRateLimited, RATE_LIMITED_NOTICE } from "../../../../../server/rate-limit";
import { supabase } from "../../../../../server/supabase";

const steps = [
  "start_correction", "resume_after_break", "correction_write", "correction_skip", "correction_next",
  "start_retake", "write", "skip", "unavailable", "next",
];

export async function submitFollowupStep(id: string, round: number, question: number, form: FormData) {
  const step = form.get("step");
  if (typeof step !== "string" || !steps.includes(step)) return;

  const answer = form.get("answer");
  const skip = step === "skip" || step === "correction_skip";
  const written = skip ? "" : typeof answer === "string" ? answer : null;
  const client = await supabase();
  const { error } = await client.rpc("advance_assignment_followup", {
    target: id,
    round_number: round,
    question,
    step: step === "skip" ? "write" : step === "correction_skip" ? "correction_write" : step,
    written,
  });
  if (error?.code === "42501") notFound();
  if (isRateLimited(error)) redirect(`/account/assignments/${id}/followup?notice=${RATE_LIMITED_NOTICE}`);
  if (error && error.code !== "55000") throw new Error("Assignment followup update failed");
  redirect(`/account/assignments/${id}/followup`);
}
