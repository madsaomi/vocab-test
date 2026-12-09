import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import Link from "next/link";
import { headers } from "next/headers";
import { Literata, Onest } from "next/font/google";
import { cn } from "@/lib/utils";
import { HeaderNav, type HeaderNavItem } from "@/components/app/header-nav";
import { accountRoles, currentAccount, supabase } from "@/server/supabase";
import { PwaRegister } from "./pwa-register";
import "./globals.css";

// Onest covers Cyrillic and Latin, so Russian UI text and English words share one typeface.
const onest = Onest({ subsets: ["latin", "cyrillic"], variable: "--font-sans", display: "swap" });
// Literata, a book serif with Cyrillic, sets headings and the words themselves, like a dictionary entry.
const literata = Literata({ subsets: ["latin", "cyrillic"], variable: "--font-literata", display: "swap" });

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f8f6f1" },
    { media: "(prefers-color-scheme: dark)", color: "#141a26" },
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
    // iOS ignores SVG touch icons and would use a page screenshot instead.
    apple: { url: "/apple-icon.png", sizes: "180x180", type: "image/png" },
  },
};

async function loadHeaderSession(): Promise<{ userName: string; items: HeaderNavItem[] } | null> {
  try {
    const client = await supabase(true);
    const account = await currentAccount(client);
    if (!account) return null;
    const { data: roles } = await accountRoles(client, account.id);
    const set = new Set((roles ?? []).map((item) => item.role));
    const items: HeaderNavItem[] = [{ href: "/account", label: "Кабинет", exact: true }];
    if (set.has("teacher")) items.push({ href: "/teacher", label: "Группы" });
    if (set.has("manager")) items.push({ href: "/manager", label: "Менеджер" });
    if (set.has("admin")) {
      items.push(
        { href: "/admin/groups", label: "Уч. группы" },
        { href: "/admin/vocabulary", label: "Словарь" },
        { href: "/admin/review", label: "Настройки" },
      );
    }
    return { userName: account.display_name, items };
  } catch {
    return null;
  }
}

// Reading the request makes every page render per request, so each gets the nonce
// from its own Content-Security-Policy (src/proxy.ts); a prerendered page would not.
export default async function Layout({ children }: { children: ReactNode }) {
  await headers();
  const session = await loadHeaderSession();
  return (
    <html lang="ru" className={cn(onest.variable, literata.variable)}>
      <body className="flex flex-col">
        <a
          className="fixed top-3 left-3 z-50 -translate-y-20 rounded-lg bg-primary px-4 py-3 text-primary-foreground focus:translate-y-0"
          href="#main-content"
        >
          Перейти к содержанию
        </a>
        <PwaRegister />
        <header className="sticky top-0 z-40 px-3 pt-[calc(env(safe-area-inset-top)+0.5rem)] sm:px-6 sm:pt-[calc(env(safe-area-inset-top)+0.75rem)]">
          <div className="glass mx-auto flex h-14 w-full max-w-5xl items-center justify-between gap-3 rounded-2xl px-4">
            <Link href={session ? "/account" : "/"} className="flex min-h-11 shrink-0 items-baseline gap-1.5 rounded-lg">
              <span className="font-display text-xl font-semibold tracking-tight">Stanford</span>
              <span className="text-sm font-medium text-muted-foreground">Vocabulary</span>
            </Link>
            {session && <HeaderNav items={session.items} userName={session.userName} />}
          </div>
        </header>
        <main
          id="main-content"
          tabIndex={-1}
          className="flex-1 px-4 pt-8 pb-[max(2.5rem,env(safe-area-inset-bottom))] outline-none sm:px-6 sm:pt-12"
        >
          {children}
        </main>
      </body>
    </html>
  );
}
