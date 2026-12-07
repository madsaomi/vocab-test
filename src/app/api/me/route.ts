import { accountRoles, currentAccount, supabase } from "../../../server/supabase";

export async function GET() {
  const client = await supabase();
  const account = await currentAccount(client);
  if (!account) return Response.json({ error: "unauthorized" }, { status: 401 });
  const { data, error } = await accountRoles(client, account.id);
  if (error) return Response.json({ error: "lookup_failed" }, { status: 500 });
  return Response.json({ ...account, roles: data.map(({ role }) => role) }, {
    headers: { "Cache-Control": "private, no-store" },
  });
}
