import type { Metadata } from "next";
import "@astryxdesign/core/reset.css";
import "@astryxdesign/core/astryx.css";
import "@astryxdesign/theme-neutral/theme.css";
import "@astryxdesign/theme-neutral/fonts.css";
import "./globals.css";
import { AstryxThemeProvider } from "@/components/AstryxThemeProvider";

export const metadata: Metadata = {
  title: "AgentView — AI Agent Visual & Comprehension Auditor",
  description:
    "Audit web pages for vision-based AI agent legibility and generate /llms.txt, Markdown mirrors, and schema.org Product JSON-LD.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" data-theme="dark">
      <body>
        <AstryxThemeProvider>{children}</AstryxThemeProvider>
      </body>
    </html>
  );
}
