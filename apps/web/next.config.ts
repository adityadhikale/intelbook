import type { NextConfig } from "next";

// /api/* is forwarded to the FastAPI server by src/middleware.ts (IB_API_ORIGIN), which also
// adds the proxy secret.

const nextConfig: NextConfig = {
  // Standalone output is only needed for a container image (Stage 2 Dockerfile sets IB_STANDALONE=1).
  // Vercel does not use it, and on Windows it needs symlink rights.
  output: process.env.IB_STANDALONE === "1" ? "standalone" : undefined,
  // The end-to-end tests build and run their own server; its own build folder keeps it from
  // clashing with a developer's server on .next.
  distDir: process.env.IB_NEXT_DIST_DIR || ".next",
  poweredByHeader: false,
  productionBrowserSourceMaps: false,
};

export default nextConfig;
