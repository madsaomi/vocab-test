"use server";

import { redirect } from "next/navigation";
import { supabase } from "../../../server/supabase";
import { reviewFields, type ReviewSettings } from "./settings";

export async function saveReviewSettings(form: FormData) {
  const values = {} as ReviewSettings;
  for (const { name, min, max } of reviewFields) {
    const raw = form.get(name);
    if (typeof raw !== "string" || !/^\d+$/.test(raw)) redirect("/admin/review?status=invalid");
    const value = Number(raw);
    if (value < min || value > max) redirect("/admin/review?status=invalid");
    values[name] = value;
  }
  if (values.day_two >= values.day_week || values.day_week >= values.day_month || values.day_month >= values.day_extended) {
    redirect("/admin/review?status=invalid");
  }

  const client = await supabase();
  const { error } = await client.rpc("update_review_settings", values);
  if (error?.code === "42501") redirect("/account");
  if (error?.code === "22023" || error?.code === "23514") redirect("/admin/review?status=invalid");
  if (error) redirect("/admin/review?status=error");
  redirect("/admin/review?status=saved");
}
