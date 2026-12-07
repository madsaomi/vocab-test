import { currentAccount, supabase } from "../../../../server/supabase";

export async function GET(_: Request, context: { params: Promise<{ id: string }> }) {
  const client = await supabase();
  if (!(await currentAccount(client))) return Response.json({ error: "unauthorized" }, { status: 401 });
  const { id } = await context.params;
  if (!/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id)) {
    return Response.json({ error: "invalid_id" }, { status: 400 });
  }
  const { data, error } = await client.from("groups").select("id, name, level, starts_on").eq("id", id).maybeSingle();
  if (error) return Response.json({ error: "lookup_failed" }, { status: 500 });
  return Response.json(data ?? { error: "not_found" }, {
    status: data ? 200 : 404, headers: { "Cache-Control": "private, no-store" },
  });
}
