import { createServerClient } from "@supabase/ssr";
import { NextRequest, NextResponse } from "next/server";
import { authCookieOptions, contentSecurityPolicy } from "./server/security-headers";

// Signed-in areas: refresh the Supabase session here and never cache the response.
const PROTECTED = /^\/(?:account|password|admin|teacher|manager)(?:\/|$)/;

export async function proxy(request: NextRequest) {
  // A fresh nonce per response; Next.js reads it from the request's CSP header.
  const nonce = btoa(crypto.randomUUID());
  const csp = contentSecurityPolicy(nonce);
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("Content-Security-Policy", csp);
  requestHeaders.set("x-nonce", nonce);
  const next = () => NextResponse.next({ request: { headers: requestHeaders } });

  let response = next();
  if (PROTECTED.test(request.nextUrl.pathname)) {
    const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
    const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
    if (!url || !key) throw new Error("Configure the local Supabase connection");
    const client = createServerClient(url, key, {
      cookieOptions: authCookieOptions,
      cookies: {
        getAll: () => request.cookies.getAll(),
        setAll: (values, headers) => {
          for (const { name, value } of values) request.cookies.set(name, value);
          // Keep the refreshed cookies visible to the page being rendered.
          requestHeaders.set("cookie", request.cookies.toString());
          response = next();
          for (const { name, value, options } of values) response.cookies.set(name, value, options);
          for (const [name, value] of Object.entries(headers ?? {})) response.headers.set(name, value);
        },
      },
    });
    const { data: { user } } = await client.auth.getUser();
    // Second line of defence: every signed-in page also checks the account itself,
    // but a page that forgets to will still never render for an anonymous visitor.
    if (!user) {
      const redirect = NextResponse.redirect(new URL("/", request.url));
      for (const cookie of response.cookies.getAll()) redirect.cookies.set(cookie);
      redirect.headers.set("Content-Security-Policy", csp);
      redirect.headers.set("Cache-Control", "private, no-store");
      return redirect;
    }
    response.headers.set("Cache-Control", "private, no-store");
  }
  response.headers.set("Content-Security-Policy", csp);
  return response;
}

// Every page, but not static files, images or the service worker.
export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|icon.svg|icon-192.png|icon-512.png|apple-icon.png|sw.js|manifest.webmanifest|vocabulary-template.xlsx).*)"],
};
