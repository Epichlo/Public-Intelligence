import type { Metadata } from "next";
import localFont from "next/font/local";
import { SiteHeader } from "@/components/site-header";
import "./globals.css";

// Fonts are vendored in ./fonts (SIL OFL 1.1, licences alongside) and loaded with
// next/font/local, so `next build` never fetches anything: with the Google loader
// an offline build failed, and the gate runs a real build. src/fonts-are-vendored.test.ts
// keeps it that way.

const geist = localFont({
  src: "./fonts/geist-latin.woff2",
  variable: "--font-geist",
  weight: "100 900",
  display: "swap",
});

// Authoritative display serif for the manifesto voice.
const cormorant = localFont({
  src: [
    { path: "./fonts/cormorant-latin.woff2", weight: "400 700", style: "normal" },
    { path: "./fonts/cormorant-italic-latin.woff2", weight: "400 700", style: "italic" },
  ],
  variable: "--font-cormorant",
  display: "swap",
  adjustFontFallback: "Times New Roman",
});

// Ultra-clean monospace for CLI, telemetry, and stamped labels.
const jetbrainsMono = localFont({
  src: "./fonts/jetbrains-mono-latin.woff2",
  variable: "--font-jetbrains",
  weight: "100 800",
  display: "swap",
});

export const metadata: Metadata = {
  title: "Public Intelligence — The machine stays in the room",
  description:
    "A self-hosted, OpenAI-compatible control plane for AI inference on hardware you own. Not a service. Not a network. Yours.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${geist.variable} ${cormorant.variable} ${jetbrainsMono.variable} dark h-full antialiased`}
    >
      <body className="min-h-full">
        <SiteHeader />
        {children}
      </body>
    </html>
  );
}
