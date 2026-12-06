/** @type {import('next').NextConfig} */
const API = process.env.API_URL || "http://web:8000";

module.exports = {
  reactStrictMode: true,
  experimental: {
    // Tailoring is one synchronous LLM call and a PDF render; on a slow model
    // that runs minutes, while Next's rewrite proxy gives up at 30s and returns
    // a bare 500 the UI can only report as "backend unreachable". 5 minutes is
    // above the worst provider we've measured.
    proxyTimeout: 300_000,
  },
  // Proxy /api/* to the FastAPI service so the browser stays same-origin (no CORS).
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${API}/api/:path*` },
      { source: "/resume/:path*", destination: `${API}/resume/:path*` },
    ];
  },
};
