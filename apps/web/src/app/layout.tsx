import type { Metadata } from "next";
import { IBM_Plex_Sans } from "next/font/google";
import { headers } from "next/headers";

import { Providers } from "@/app/providers";
import { cn } from "@/lib/utils";

import "./globals.css";

// The face of the whole app; the wordmark alone uses Maharlika (BrandMark). Downloaded at
// build time and served from IntelBook, so browsers never call Google.
const plexSans = IBM_Plex_Sans({
  subsets: ["latin"],
  weight: ["400", "500", "600"],
  variable: "--font-sans",
  display: "swap",
});

export const metadata: Metadata = {
  title: "IntelBook by Crest",
  description: "Crest internal portfolio data platform",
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
    <html lang="en-IN" className={cn("font-sans", plexSans.variable)}>
      <body className="antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
