/** @type {import('next').NextConfig} */
const API = process.env.API_URL || "http://web:8000";

module.exports = {
  reactStrictMode: true,
  // Proxy /api/* to the FastAPI service so the browser stays same-origin (no CORS).
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${API}/api/:path*` },
      { source: "/resume/:path*", destination: `${API}/resume/:path*` },
    ];
  },
};
