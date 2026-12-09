import type { NextConfig } from "next";

// HSTS only in production: on localhost it would pin the browser to HTTPS. No "preload":
// that is hard to undo and should be the owner's decision once the domain is final.
const hsts = process.env.NODE_ENV === "production"
  ? [{ key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains" }]
  : [];

// Content-Security-Policy is set per response with a nonce in src/proxy.ts.
const config: NextConfig = {
  agentRules: false,
  experimental: { agentUpgrade: false, serverActions: { bodySizeLimit: "3mb" } },
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "camera=(), geolocation=(), microphone=(self)" },
          ...hsts,
        ],
      },
    ];
  },
};

export default config;
