"use server";

import { redirect } from "next/navigation";
import { supabase } from "../../../server/supabase";
import { cefrLevels, levelMaxLength, reviewFields, type LevelMapping, type ReviewSettings } from "./settings";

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

export async function saveLevelMapping(form: FormData) {
  const levels = form.getAll("level");
  const values = form.getAll("cefr");
  if (levels.length !== values.length) redirect("/admin/review?status=mapping_invalid");
  const mapping: LevelMapping = [];
  const seen = new Set<string>();
  for (let index = 0; index < levels.length; index++) {
    const rawLevel = levels[index];
    const rawCefr = values[index];
    if (typeof rawLevel !== "string" || typeof rawCefr !== "string") redirect("/admin/review?status=mapping_invalid");
    const level = rawLevel.trim();
    if (!level && !rawCefr) continue;
    if (!level || level.length > levelMaxLength) redirect("/admin/review?status=mapping_invalid");
    if (!rawCefr) continue;
    const cefr = cefrLevels.find((value) => value === rawCefr);
    if (!cefr) redirect("/admin/review?status=mapping_invalid");
    const key = level.toLowerCase();
    if (seen.has(key)) redirect("/admin/review?status=mapping_invalid");
    seen.add(key);
    mapping.push({ level, cefr });
  }

  const client = await supabase();
  const { error } = await client.rpc("update_review_level_mapping", { mapping });
  if (error?.code === "42501") redirect("/account");
  if (error?.code === "22023" || error?.code === "23514") redirect("/admin/review?status=mapping_invalid");
  if (error) redirect("/admin/review?status=error");
  redirect("/admin/review?status=mapping_saved");
}
