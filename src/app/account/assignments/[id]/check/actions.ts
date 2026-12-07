"use server";

import { notFound, redirect } from "next/navigation";
import { isRateLimited, RATE_LIMITED_NOTICE } from "../../../../../server/rate-limit";
import { supabase } from "../../../../../server/supabase";

export async function submitCheckStep(id: string, question: number, form: FormData) {
  const step = form.get("step");
  const answer = form.get("answer");
  if (typeof step !== "string" || !["start", "write", "skip", "unavailable", "next"].includes(step)) return;
  const written = step === "skip" ? "" : typeof answer === "string" ? answer : null;
  const client = await supabase();
  const { error } = await client.rpc("advance_assignment_check", {
    target: id,
    question,
    step: step === "skip" ? "write" : step,
    written,
  });
  if (error?.code === "42501") notFound();
  if (isRateLimited(error)) redirect(`/account/assignments/${id}/check?notice=${RATE_LIMITED_NOTICE}`);
  if (error) throw new Error("Assignment check update failed");
  redirect(`/account/assignments/${id}/check`);
}
