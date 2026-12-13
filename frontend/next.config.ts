import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  transpilePackages: ["@astryxdesign/core", "@astryxdesign/theme-neutral"],
};

export default nextConfig;
