import type { NextConfig } from "next";

// STATIC_EXPORT=true builds plain files into out/, for a static host or a
// subfolder of another site (BASE_PATH=/leasebuddy). Only the API needs a server.
const isStaticExport = process.env.STATIC_EXPORT === "true";

const nextConfig: NextConfig = {
  output: isStaticExport ? "export" : "standalone",
  basePath: process.env.BASE_PATH || "",
  trailingSlash: isStaticExport,
  devIndicators: false,
};

export default nextConfig;
