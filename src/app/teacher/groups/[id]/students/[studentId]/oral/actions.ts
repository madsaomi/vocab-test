"use server";

import { notFound, redirect } from "next/navigation";
import { supabase } from "../../../../../../../server/supabase";

function oralPath(group: string, student: string) {
  return `/teacher/groups/${group}/students/${student}/oral`;
}

export async function startOralCheck(group: string, student: string) {
  const client = await supabase();
  const { data, error } = await client.rpc("start_oral_check", { target_group: group, target_student: student });
  if (error?.code === "42501") notFound();
  if (error) throw new Error("Oral check start failed");
  const path = oralPath(group, student);
  redirect(data ? `${path}?check=${data}` : `${path}?status=empty`);
}

export async function finishOralCheck(group: string, student: string, check: string, positions: number[], form: FormData) {
  const results = positions.map((position) => ({
    position,
    result: String(form.get(`result-${position}`) ?? ""),
    pronunciation: String(form.get(`pronunciation-${position}`) ?? "not_checked"),
    spelling: String(form.get(`spelling-${position}`) ?? "not_checked"),
    note: String(form.get(`note-${position}`) ?? ""),
  }));
  const client = await supabase();
  const { error } = await client.rpc("finish_oral_check", { target: check, results });
  if (error?.code === "42501") notFound();
  const path = `${oralPath(group, student)}?check=${check}`;
  if (error?.code === "22023") redirect(`${path}&status=invalid`);
  if (error) throw new Error("Oral check save failed");
  redirect(`${path}&status=saved`);
}
