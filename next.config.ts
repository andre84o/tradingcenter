import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  output: process.env.TAURI_BUILD ? "standalone" : undefined,
};

export default nextConfig;
