"use server";

import { createHash } from "node:crypto";
import { accountRoles, currentAccount, supabase } from "../../../server/supabase";
import { readVocabulary } from "../../../server/vocabulary-xlsx";
import type { VocabularyRow } from "../../../server/vocabulary-xlsx";

export type ImportState = {
  errors?: string[];
  id?: string;
  rows?: VocabularyRow[];
  changed?: number;
};

export async function previewVocabulary(_: ImportState, form: FormData): Promise<ImportState> {
  const client = await supabase();
  const account = await currentAccount(client);
  if (!account) return { errors: ["Войдите в аккаунт администратора."] };
  const roles = await accountRoles(client, account.id);
  if (!roles.data?.some(({ role }) => role === "admin")) return { errors: ["Доступно администратору."] };
  const file = form.get("file");
  if (!(file instanceof File) || !/\.xlsx$/i.test(file.name)) return { errors: ["Выберите файл .xlsx."] };

  const bytes = Buffer.from(await file.arrayBuffer());
  let parsed;
  try {
    parsed = await readVocabulary(bytes);
  } catch {
    return { errors: ["Не удалось прочитать XLSX. Проверьте формат, ограничения файла и отсутствие макросов или внешних подключений."] };
  }
  if (parsed.errors.length) return { errors: parsed.errors, rows: parsed.rows };

  const { data, error } = await client.rpc("stage_vocabulary", {
    file_hash: createHash("sha256").update(bytes).digest("hex"),
    payload: parsed.rows,
  });
  if (error) return { errors: ["Предпросмотр не сохранён. Проверьте объём строк и повторите загрузку."], rows: parsed.rows };
  const status = await client.from("vocabulary_imports").select("changed_count, committed_at").eq("id", data).single();
  if (status.data?.committed_at) return { rows: parsed.rows, changed: status.data.changed_count };
  return { id: data, rows: parsed.rows };
}

export async function publishVocabulary(_: ImportState, form: FormData): Promise<ImportState> {
  const id = String(form.get("id") ?? "");
  if (!/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id)) return { errors: ["Загрузите файл снова."] };
  const client = await supabase();
  const { data, error } = await client.rpc("commit_vocabulary", { target: id });
  if (error) return { errors: [error.code === "22023" ? error.message : "Импорт не подтверждён. Проверьте права и повторите загрузку."] };
  return { changed: data };
}
