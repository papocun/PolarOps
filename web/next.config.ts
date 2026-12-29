import type { NextConfig } from "next";

// The browser only talks to this server; it forwards /api to the local Python process.
const config: NextConfig = {
  async rewrites() {
    if (process.env.VERCEL === "1") {
      const backend = process.env.POLAROPS_API_ORIGIN;
      return backend ? [{ source: "/api/:path*", destination: `${backend}/api/:path*` }] : [];
    }
    return [{ source: "/api/:path*", destination: "http://127.0.0.1:8000/api/:path*" }];
  },
  // A question can take close to a minute on the free tier.
  // The API accepts 20 MB; the proxy would cut the body at 10 MB.
  experimental: { proxyTimeout: 180_000, proxyClientMaxBodySize: "21mb" },
  devIndicators: false,
  poweredByHeader: false,
};

export default config;
