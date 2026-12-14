import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  devIndicators: false,
  transpilePackages: ["@astryxdesign/core", "@astryxdesign/theme-neutral"],
};

export default nextConfig;
