"use server";

import { redirect } from "next/navigation";
import { accountRoles, currentAccount, supabase } from "../server/supabase";

export async function signIn(form: FormData) {
  const email = String(form.get("email") ?? "").trim();
  const password = String(form.get("password") ?? "");
  const client = await supabase();
  const { error } = await client.auth.signInWithPassword({ email, password });
  // Supabase Auth limits sign-in attempts ([auth.rate_limit] sign_in_sign_ups in supabase/config.toml).
  if (error?.status === 429) redirect("/?status=rate_limited");
  if (error) redirect("/?status=login");
  const account = await currentAccount(client);
  if (!account) {
    await client.auth.signOut({ scope: "local" });
    redirect("/?status=login");
  }
  const { data: roles } = await accountRoles(client, account.id);
  const set = new Set((roles ?? []).map((item) => item.role));
  if (set.has("student")) redirect("/account");
  if (set.has("manager")) redirect("/manager");
  if (set.has("teacher")) redirect("/teacher");
  if (set.has("admin")) redirect("/admin/groups");
  redirect("/account");
}

export async function resetPassword(form: FormData) {
  const email = String(form.get("email") ?? "").trim();
  const client = await supabase();
  await client.auth.resetPasswordForEmail(email);
  redirect("/?status=reset");
}

export async function changePassword(form: FormData) {
  const password = String(form.get("password") ?? "");
  if (password.length < 12 || password !== form.get("confirmation")) {
    redirect("/password?status=invalid");
  }
  const client = await supabase();
  if (!(await currentAccount(client))) redirect("/?status=login");
  const { error } = await client.auth.updateUser({ password });
  if (error) redirect("/password?status=invalid");
  const revoked = await client.auth.signOut({ scope: "global" });
  if (revoked.error) redirect("/password?status=revoke");
  redirect("/?status=changed");
}

export async function signOutLocal() {
  const client = await supabase();
  await client.auth.signOut({ scope: "local" });
  redirect("/");
}

export async function signOutEverywhere() {
  const client = await supabase();
  const { error } = await client.auth.signOut({ scope: "global" });
  if (error) redirect("/account?status=revoke");
  redirect("/");
}
