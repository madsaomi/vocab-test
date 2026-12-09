import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { headers } from "next/headers";
import { Literata, Onest } from "next/font/google";
import { cn } from "@/lib/utils";
import { AppShell, type ShellNavItem, type ShellSession } from "@/components/app/app-shell";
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

const roleNames: Record<string, string> = {
  student: "Ученик",
  teacher: "Преподаватель",
  manager: "Менеджер",
  admin: "Администратор",
};

async function loadShellSession(): Promise<ShellSession | null> {
  try {
    const client = await supabase(true);
    const account = await currentAccount(client);
    if (!account) return null;
    const { data: roles } = await accountRoles(client, account.id);
    const list = (roles ?? []).map((item) => item.role);
    const set = new Set(list);
    const isStaff = set.has("manager") || set.has("teacher") || set.has("admin");

    const items: ShellNavItem[] = [];
    if (set.has("manager")) items.push({ href: "/manager", label: "Ученики и долги", icon: "manager" });
    if (set.has("teacher")) items.push({ href: "/teacher", label: "Мои группы", icon: "teacher" });
    if (set.has("admin")) {
      items.push(
        { href: "/admin/groups", label: "Учебные группы", icon: "groups" },
        { href: "/admin/vocabulary", label: "Импорт словаря", icon: "vocabulary" },
        { href: "/admin/review", label: "Настройки повторения", icon: "review" },
      );
    }
    if (set.has("student")) {
      items.unshift({ href: "/account", label: "Мой план", icon: "dashboard", exact: true });
    } else {
      items.push({ href: "/account", label: "Аккаунт и пароль", icon: "account", exact: true });
    }

    return {
      userName: account.display_name,
      roleSummary: list.map((r) => roleNames[r] ?? r).join(" · "),
      isStaff,
      items,
    };
  } catch {
    return null;
  }
}

// Reading the request makes every page render per request, so each gets the nonce
// from its own Content-Security-Policy (src/proxy.ts); a prerendered page would not.
export default async function Layout({ children }: { children: ReactNode }) {
  await headers();
  const session = await loadShellSession();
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
        <AppShell session={session}>{children}</AppShell>
      </body>
    </html>
  );
}
