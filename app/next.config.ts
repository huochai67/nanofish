import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Smaller production image for Docker (node server.js)
  output: "standalone",
  serverExternalPackages: ["playwright-core"],
  outputFileTracingIncludes: {
    "/api/render/*": ["./node_modules/playwright-core/**/*"],
  },
  // Hide the bottom-left Next.js dev tools overlay in screenshots
  devIndicators: false,
  async headers() {
    return [
      {
        source: "/fonts/:path*",
        headers: [
          {
            key: "Cache-Control",
            value: "public, max-age=604800",
          },
        ],
      },
    ];
  },
};

export default nextConfig;
