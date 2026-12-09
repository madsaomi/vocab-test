"use server";

import { supabase } from "../../server/supabase";

const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

export type GuardianLinkState = {
  code?: string;
  expiresAt?: string;
  error?: string;
} | null;

export async function createGuardianLink(
  _prev: GuardianLinkState,
  form: FormData,
): Promise<GuardianLinkState> {
  const studentId = form.get("student_id");
  const existingGuardianRaw = form.get("existing_guardian");
  const guardianName = form.get("guardian_name");
  const guardianPhone = form.get("guardian_phone");

  if (typeof studentId !== "string" || !uuid.test(studentId)) {
    return { error: "Выберите ученика." };
  }

  const existingGuardian = typeof existingGuardianRaw === "string" && existingGuardianRaw.trim().length > 0
    ? existingGuardianRaw.trim()
    : null;
  if (existingGuardian && !uuid.test(existingGuardian)) {
    return { error: "Выберите корректного родителя." };
  }

  const cleanName = typeof guardianName === "string" ? guardianName.trim() : "";
  if (!existingGuardian && (cleanName.length < 1 || cleanName.length > 120)) {
    return { error: "Укажите имя родителя (до 120 символов)." };
  }
  const cleanPhone = typeof guardianPhone === "string" ? guardianPhone.trim() || null : null;

  const client = await supabase();
  const { data, error } = await client.rpc("create_guardian_link_code", {
    target_student: studentId,
    guardian_name: existingGuardian ? "" : cleanName,
    guardian_phone: existingGuardian ? null : cleanPhone,
    existing_guardian: existingGuardian,
  });

  if (error?.code === "42501") return { error: "Нет прав для привязки этого ученика." };
  if (error?.code === "22023" && error.message.includes("guardian_already_linked")) {
    return { error: "Этот родитель уже привязан к ученику." };
  }
  if (error?.code === "22023") return { error: "Проверьте данные родителя и ученика." };
  if (error || !data) return { error: "Не удалось создать код привязки." };

  const result = data as { link_code: string; expires_at: string };
  return { code: result.link_code, expiresAt: result.expires_at };
}
