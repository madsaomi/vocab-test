// Shared by the proxy and the Supabase clients; no "server-only" import so the proxy can load it.

const production = process.env.NODE_ENV === "production";

/**
 * Auth cookies: Secure in production so they never travel over plain HTTP.
 * @supabase/ssr already sets path=/ and SameSite=Lax; httpOnly stays off because
 * the library expects to manage the session cookie itself.
 */
export const authCookieOptions = { secure: production, sameSite: "lax" as const, path: "/" };

/**
 * Content-Security-Policy for one response. Scripts run only with this response's
 * nonce (Next.js adds it to its own scripts); 'strict-dynamic' lets them load chunks.
 * Images and audio come from admin-provided HTTPS links (SPEC §11), so https: is allowed
 * for those two only. The app has no browser-side Supabase client: fetches stay same-origin.
 */
export function contentSecurityPolicy(nonce: string) {
  return [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${production ? "" : " 'unsafe-eval'"}`,
    // Inline style attributes come from React (progress widths) and motion (number animation).
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' https: data: blob:",
    "media-src 'self' https: blob:",
    "font-src 'self'",
    "connect-src 'self'",
    "worker-src 'self'",
    "manifest-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    ...(production ? ["upgrade-insecure-requests"] : []),
  ].join("; ");
}
