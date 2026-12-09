import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import Link from "next/link";
import { Onest } from "next/font/google";
import { cn } from "@/lib/utils";
import { PwaRegister } from "./pwa-register";
import "./globals.css";

// Onest covers Cyrillic and Latin, so Russian UI text and English words share one typeface.
const onest = Onest({ subsets: ["latin", "cyrillic"], variable: "--font-sans", display: "swap" });

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#234770" },
    { media: "(prefers-color-scheme: dark)", color: "#151c2b" },
  ],
};

export const metadata: Metadata = {
  title: "Stanford Vocabulary",
  description: "Изучение и интервальное повторение английской лексики",
  appleWebApp: {
    capable: true,
    title: "Stanford Vocabulary",
    statusBarStyle: "default",
  },
  icons: {
    icon: "/icon.svg",
    apple: "/icon.svg",
  },
};

export default function Layout({ children }: { children: ReactNode }) {
  return (
    <html lang="ru" className={cn(onest.variable)}>
      <body className="flex flex-col">
        <a
          className="fixed top-3 left-3 z-50 -translate-y-20 rounded-lg bg-primary px-4 py-3 text-primary-foreground focus:translate-y-0"
          href="#main-content"
        >
          Перейти к содержанию
        </a>
        <PwaRegister />
        <header className="sticky top-0 z-40 border-b bg-background/85 pt-[env(safe-area-inset-top)] backdrop-blur supports-[backdrop-filter]:bg-background/70">
          <div className="mx-auto flex h-14 w-full max-w-5xl items-center px-4 sm:px-6">
            <Link href="/account" className="flex min-h-11 items-center gap-2.5 rounded-lg font-semibold tracking-tight">
              <span aria-hidden="true" className="grid size-8 place-items-center rounded-lg bg-primary text-xs font-bold text-primary-foreground">SV</span>
              Stanford Vocabulary
            </Link>
          </div>
        </header>
        <main
          id="main-content"
          tabIndex={-1}
          className="flex-1 px-4 pt-6 pb-[max(2.5rem,env(safe-area-inset-bottom))] outline-none sm:px-6 sm:pt-10"
        >
          {children}
        </main>
      </body>
    </html>
  );
}
