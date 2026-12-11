import type { NextConfig } from "next";

// Local development: the browser calls /api/* on the web origin and Next.js forwards it to the
// FastAPI server, so cookies stay same-origin (Vercel does the same with a rewrite in Stage 1).
const apiOrigin = process.env.IB_API_ORIGIN ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  // Standalone output is only needed for the container image (Dockerfile sets IB_STANDALONE=1).
  // Vercel does not use it, and on Windows it needs symlink rights.
  output: process.env.IB_STANDALONE === "1" ? "standalone" : undefined,
  // The end-to-end tests run their own dev server; its own build folder keeps it from
  // clashing with a developer's server on .next.
  distDir: process.env.IB_NEXT_DIST_DIR || ".next",
  poweredByHeader: false,
  productionBrowserSourceMaps: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiOrigin}/api/:path*` }];
  },
};

export default nextConfig;
