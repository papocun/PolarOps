import "@fontsource/ibm-plex-sans/400.css";
import "@fontsource/ibm-plex-sans/500.css";
import "@fontsource/ibm-plex-sans/600.css";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "./globals.css";
import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Shell } from "@/components/shell";

export const metadata: Metadata = {
  title: "PolarOps",
  description: "Cold-chain operations, incidents and evidence.",
  icons: {
    icon: "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 22 22' fill='none'><rect width='22' height='22' fill='%230a1110'/><path d='M1 5.5h20M1 16.5h20' stroke='%2393a8a3' stroke-width='1.5'/><path d='M1.5 13 6 11l4 2 4.5-11L17 11h4' stroke='%235cc8b5' stroke-width='2'/></svg>",
  },
};

export default function Layout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <Shell>{children}</Shell>
      </body>
    </html>
  );
}
