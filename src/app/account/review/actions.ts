"use server";

import { notFound, redirect } from "next/navigation";
import { isRateLimited, RATE_LIMITED_NOTICE } from "../../../server/rate-limit";
import { supabase } from "../../../server/supabase";

export async function startReview() {
  const client = await supabase();
  const { data: id, error } = await client.rpc("start_review_session");
  if (error?.code === "42501") notFound();
  if (isRateLimited(error)) redirect(`/account?notice=${RATE_LIMITED_NOTICE}`);
  if (error) throw new Error("Review session start failed");
  redirect(id ? `/account/review/${id}` : "/account");
}

export async function submitReviewStep(id: string, question: number, form: FormData) {
  const step = form.get("step");
  if (typeof step !== "string" || !["write", "skip", "unavailable", "next"].includes(step)) return;
  const answer = form.get("answer");
  const written = step === "skip" ? "" : typeof answer === "string" ? answer : null;
  const client = await supabase();
  const { error } = await client.rpc("advance_review_session", {
    target: id,
    question,
    step: step === "skip" ? "write" : step,
    written,
  });
  if (error?.code === "42501") notFound();
  if (isRateLimited(error)) redirect(`/account/review/${id}?notice=${RATE_LIMITED_NOTICE}`);
  if (error) throw new Error("Review session update failed");
  redirect(`/account/review/${id}`);
}
