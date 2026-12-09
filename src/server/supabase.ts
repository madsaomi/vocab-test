import "server-only";
import { createServerClient } from "@supabase/ssr";
import { cookies } from "next/headers";
import { authCookieOptions } from "./security-headers";

// Called from route handlers and server actions, where cookies are writable.
export async function supabase(readOnly = false) {
  const jar = await cookies();
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
  if (!url || !key) throw new Error("Configure the local Supabase connection");

  return createServerClient(url, key, {
    cookieOptions: authCookieOptions,
    cookies: {
      getAll: () => jar.getAll(),
      setAll: (values) => {
        if (readOnly) return;
        for (const { name, value, options } of values) jar.set(name, value, options);
      },
    },
  });
}

export async function accountRoles(client: Awaited<ReturnType<typeof supabase>>, id: string) {
  return client.from("user_roles").select("role").eq("user_id", id);
}

export async function currentAccount(client: Awaited<ReturnType<typeof supabase>>) {
  const { data: { user } } = await client.auth.getUser();
  if (!user) return null;

  const { data, error } = await client.from("profiles")
    .select("id, display_name").eq("id", user.id).maybeSingle();
  if (error) throw new Error("Account lookup failed");
  return data;
}
