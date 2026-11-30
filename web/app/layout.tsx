import type { ReactNode } from "react";
import "./globals.css";

export const metadata = {
  title: "AI phone assistant demo",
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
