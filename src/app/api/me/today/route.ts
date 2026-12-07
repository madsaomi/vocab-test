import { isRateLimited, rateLimitedResponse } from "../../../../server/rate-limit";
import { currentAccount, supabase } from "../../../../server/supabase";

export async function GET() {
  const client = await supabase();
  if (!await currentAccount(client)) return Response.json({ error: "unauthorized" }, { status: 401 });
  const { data, error } = await client.rpc("my_daily_work");
  if (isRateLimited(error)) return rateLimitedResponse(error);
  if (error) return Response.json({ error: "daily_work_unavailable" }, { status: error.code === "42501" ? 403 : 500 });
  return Response.json(data, { headers: { "Cache-Control": "private, no-store" } });
}
