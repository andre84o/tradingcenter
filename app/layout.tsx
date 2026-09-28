import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "TradingCenter",
  description: "Autonomous AI trading colony control center",
  icons: { icon: "/icon.png" },
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
