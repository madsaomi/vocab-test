"use server";

import { redirect } from "next/navigation";
import { supabase } from "../../../../../server/supabase";

export async function changeCalendar(groupId: string, from: string, form: FormData) {
  const client = await supabase();
  const mode = form.get("mode");
  const result = mode === "settings"
    ? await client.rpc("configure_group_calendar", {
      target: groupId, word_count: Number(form.get("words")), weekdays: form.getAll("weekdays").map(Number),
    })
    : mode === "pause"
      ? await client.rpc("schedule_group_pause", {
        target: groupId, first_day: form.get("first"), last_day: form.get("last"), reason: form.get("reason"),
      })
      : await client.rpc("cancel_group_pause", { target: groupId, pause_id: form.get("pause") });
  const query = new URLSearchParams({ from, status: result.error ? "error" : "saved" });
  redirect(`/admin/groups/${groupId}/calendar?${query}`);
}
