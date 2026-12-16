import type { Metadata } from "next";
import { headers } from "next/headers";

import { Providers } from "@/app/providers";
import { plexLatin, plexLatinExt } from "@/lib/fonts";
import { cn } from "@/lib/utils";

import "./globals.css";

export const metadata: Metadata = {
  title: "IntelBook by CREST",
  description: "CREST internal portfolio data platform",
  robots: { index: false, follow: false },
};

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  // Reading the request makes every page render per request, so Next.js can put the
  // middleware's CSP nonce on its scripts (PLAN.md §19.8).
  await headers();
  return (
    <html lang="en-IN" className={cn("font-sans", plexLatin.variable, plexLatinExt.variable)}>
      <body className="antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
