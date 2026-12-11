import path from "node:path";
import { fileURLToPath } from "node:url";

const FASTAPI_URL = process.env.FASTAPI_URL || "http://127.0.0.1:8000";

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // This app lives in frontend/ inside a larger repo; pin the tracing
  // root here so builds don't infer a parent workspace/lockfile.
  outputFileTracingRoot: path.dirname(fileURLToPath(import.meta.url)),
  eslint: { ignoreDuringBuilds: true },
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${FASTAPI_URL}/api/:path*` },
    ];
  },
};

export default nextConfig;
