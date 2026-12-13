import type { Metadata } from "next";
import "./globals.css";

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
    <html lang="en">
      <body className="min-h-screen">{children}</body>
    </html>
  );
}
