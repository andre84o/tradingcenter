import type { Metadata } from "next";
import "./globals.css";
import { Geist, Space_Grotesk, Crete_Round } from "next/font/google";
import { cn } from "@/lib/utils";

const geist = Geist({subsets:['latin'],variable:'--font-sans'});
const spaceGrotesk = Space_Grotesk({ subsets: ['latin'], variable: '--font-space' });
const creteRound = Crete_Round({ subsets: ['latin'], weight: '400', variable: '--font-crete' });

export const metadata: Metadata = {
  title: "TradingCenter",
  description: "Autonomous AI trading colony control center",
  icons: { icon: "/icon.png" },
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" className={cn("font-sans", geist.variable, spaceGrotesk.variable, creteRound.variable)}>
      <body>{children}</body>
    </html>
  );
}
