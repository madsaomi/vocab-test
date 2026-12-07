import { currentAccount, supabase } from "../../../../../../server/supabase";
import { defaultStart, isDate } from "../../../../../teacher/report";

const uuid = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const datePattern = /^\d{4}-\d{2}-\d{2}$/;
const validStatuses = ["open", "overdue", "completed"];
const tashkentDate = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Tashkent", year: "numeric", month: "2-digit", day: "2-digit",
});

export async function GET(request: Request, context: { params: Promise<{ id: string }> }) {
  const client = await supabase();
  if (!await currentAccount(client)) return Response.json({ error: "unauthorized" }, { status: 401 });
  const { id } = await context.params;
  const query = new URL(request.url).searchParams;
  const to = query.get("to") || tashkentDate.format(new Date());
  const from = query.get("from") || (isDate(to) ? defaultStart(to) : to);
  const learner = query.get("learner") || null;
  const status = query.get("status") || null;
  if (!uuid.test(id) || !datePattern.test(from) || !datePattern.test(to) || from > to
    || (learner && !uuid.test(learner)) || (status && !validStatuses.includes(status))) {
    return Response.json({ error: "invalid_filters" }, { status: 400 });
  }
  const { data, error } = await client.rpc("teacher_group_report", {
    target: id, from_day: from, to_day: to, learner,
    unit_name: query.get("unit") || null, assignment_status: status,
  });
  if (error?.code === "42501") return Response.json({ error: "not_found" }, { status: 404 });
  if (error && ["22007", "22008", "22023"].includes(error.code)) {
    return Response.json({ error: "invalid_filters" }, { status: 400 });
  }
  if (error) return Response.json({ error: "report_unavailable" }, { status: 500 });
  return Response.json(data, { headers: { "Cache-Control": "private, no-store" } });
}
