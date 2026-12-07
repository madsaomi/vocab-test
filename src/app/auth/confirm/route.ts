import { NextRequest, NextResponse } from "next/server";
import { supabase } from "../../../server/supabase";

export async function GET(request: NextRequest) {
  const origin = process.env.APP_ORIGIN ?? request.nextUrl.origin;
  const type = request.nextUrl.searchParams.get("type");
  const token_hash = request.nextUrl.searchParams.get("token_hash");
  if (token_hash && (type === "invite" || type === "recovery")) {
    const client = await supabase();
    const { error } = await client.auth.verifyOtp({ type, token_hash });
    if (!error) return NextResponse.redirect(new URL("/password", origin));
  }
  return NextResponse.redirect(new URL("/?status=link", origin));
}
