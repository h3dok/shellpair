import type { NextConfig } from "next";

const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  // `next dev` opened at an IP address instead of localhost, e.g. through the VPN at ShellPair's
  // address there (whatever subnet was picked in Settings → WG Server). `*` is one label of the name.
  allowedDevOrigins: ["*.*.*.*"],
  experimental: {
    agentUpgrade: "security",
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  // Django routes end with "/"; let it handle slashes instead of Next redirecting.
  skipTrailingSlashRedirect: true,
  // The HTTP API is proxied to Django so the browser sees a single origin (session cookie, CSRF).
  // WebSockets can't go through Next — the client connects to NEXT_PUBLIC_WS_URL directly.
  async rewrites() {
    // `:path*` drops the trailing slash, so match it explicitly to avoid Django's APPEND_SLASH 301.
    return [
      { source: "/api/:path*/", destination: `${backendUrl}/api/:path*/` },
      { source: "/api/:path*", destination: `${backendUrl}/api/:path*` },
    ];
  },
};

export default nextConfig;
