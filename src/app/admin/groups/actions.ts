"use server";

import { redirect } from "next/navigation";
import { supabase } from "../../../server/supabase";

const uuid = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export async function saveGroup(form: FormData) {
  const target = String(form.get("id") ?? "");
  const creating = form.get("mode") === "create";
  const teacher = String(form.get("teacher") ?? "");
  const manager = String(form.get("manager") ?? "");
  const students = form.getAll("students").map(String);
  const start_date = String(form.get("start") ?? "");
  const group_name = String(form.get("name") ?? "").trim();
  const group_level = String(form.get("level") ?? "").trim();
  const page = creating || !uuid.test(target) ? "/admin/groups" : `/admin/groups?edit=${target}`;
  const statusUrl = (status: string) => `${page}${page.includes("?") ? "&" : "?"}status=${status}`;

  if (![target, teacher, manager, ...students].every((id) => uuid.test(id))
    || !/^\d{4}-\d{2}-\d{2}$/.test(start_date)
    || !group_name || group_name.length > 120 || !group_level || group_level.length > 60) {
    redirect(statusUrl("invalid"));
  }

  const client = await supabase();
  const { error } = await client.rpc("save_group", {
    target, creating, group_name, group_level, start_date, teacher, manager, students,
  });

  if (error?.code === "42501") redirect("/account");
  if (error?.code === "23505" && creating) redirect(statusUrl("duplicate"));
  if (error?.code === "22023" || error?.code === "22008") redirect(statusUrl("invalid"));
  if (error) redirect(statusUrl("error"));
  redirect("/admin/groups?status=saved");
}
