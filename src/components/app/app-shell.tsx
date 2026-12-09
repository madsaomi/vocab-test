"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BookOpenIcon,
  GraduationCapIcon,
  LayoutDashboardIcon,
  LogOutIcon,
  SlidersHorizontalIcon,
  UserCircleIcon,
  UsersIcon,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { clearUserCacheAndDrafts } from "@/lib/offline-drafts";
import { signOutLocal } from "@/app/actions";

export type ShellNavIcon = "dashboard" | "teacher" | "manager" | "groups" | "vocabulary" | "review" | "account";

export type ShellNavItem = {
  href: string;
  label: string;
  icon: ShellNavIcon;
  exact?: boolean;
};

export type ShellSession = {
  userName: string;
  roleSummary: string;
  isStaff: boolean;
  items: ShellNavItem[];
};

const icons: Record<ShellNavIcon, typeof LayoutDashboardIcon> = {
  dashboard: LayoutDashboardIcon,
  teacher: GraduationCapIcon,
  manager: UsersIcon,
  groups: UsersIcon,
  vocabulary: BookOpenIcon,
  review: SlidersHorizontalIcon,
  account: UserCircleIcon,
};

function QuickSignOut({ compact = false }: { compact?: boolean }) {
  return (
    <form
      action={async () => {
        await clearUserCacheAndDrafts();
        await signOutLocal();
      }}
    >
      <button
        type="submit"
        data-slot="button"
        className={cn(
          "inline-flex items-center gap-2 rounded-xl text-sm font-medium text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive",
          compact ? "min-h-9 px-2.5" : "min-h-10 w-full px-3",
        )}
        title="Выйти из аккаунта"
      >
        <LogOutIcon className="size-4 shrink-0" aria-hidden="true" />
        <span>Выйти</span>
      </button>
    </form>
  );
}

export function AppShell({ session, children }: { session: ShellSession | null; children: ReactNode }) {
  const pathname = usePathname();

  const isActive = (item: ShellNavItem) => {
    if (item.exact) return pathname === item.href;
    return pathname === item.href || pathname.startsWith(`${item.href}/`);
  };

  // Unauthenticated or Student workspace: clean focused top bar, no sidebar clutter.
  if (!session || !session.isStaff) {
    return (
      <>
        <header className="sticky top-0 z-40 px-3 pt-[calc(env(safe-area-inset-top)+0.5rem)] sm:px-6 sm:pt-[calc(env(safe-area-inset-top)+0.75rem)]">
          <div className="glass mx-auto flex h-14 w-full max-w-5xl items-center justify-between gap-3 rounded-2xl px-4">
            <Link href={session ? "/account" : "/"} className="flex min-h-11 shrink-0 items-baseline gap-1.5 rounded-lg">
              <span className="font-display text-xl font-semibold tracking-tight">Stanford</span>
              <span className="text-sm font-medium text-muted-foreground">Vocabulary</span>
            </Link>
            {session && (
              <div className="flex items-center gap-2 sm:gap-3">
                <span className="hidden max-w-44 truncate text-sm font-medium text-foreground/85 sm:inline-block">
                  {session.userName}
                </span>
                <QuickSignOut compact />
              </div>
            )}
          </div>
        </header>
        <main
          id="main-content"
          tabIndex={-1}
          className="flex-1 px-4 pt-6 pb-[max(2.5rem,env(safe-area-inset-bottom))] outline-none sm:px-6 sm:pt-10"
        >
          {children}
        </main>
      </>
    );
  }

  // Staff workspace (Manager, Teacher, Admin): persistent left sidebar on desktop + compact top bar on mobile.
  return (
    <div className="flex min-h-dvh flex-col lg:flex-row">
      {/* Desktop Sidebar */}
      <aside className="hidden lg:sticky lg:top-0 lg:flex lg:h-dvh lg:w-56 lg:shrink-0 lg:flex-col lg:border-r lg:bg-card/85 lg:backdrop-blur-md">
        <div className="flex flex-col gap-0.5 border-b px-5 py-5">
          <Link href={session.items[0]?.href ?? "/account"} className="flex items-baseline gap-1.5">
            <span className="font-display text-xl font-semibold tracking-tight">Stanford</span>
            <span className="text-sm font-medium text-muted-foreground">Vocabulary</span>
          </Link>
          <span className="text-xs font-medium text-muted-foreground">{session.roleSummary}</span>
        </div>

        <nav aria-label="Разделы рабочей панели" className="flex flex-1 flex-col gap-1 overflow-y-auto p-3">
          {session.items.map((item) => {
            const active = isActive(item);
            const Icon = icons[item.icon];
            return (
              <Link
                key={item.href}
                href={item.href}
                prefetch={false}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex min-h-10 items-center gap-3 rounded-xl px-3 text-sm font-medium transition-colors",
                  active
                    ? "bg-primary text-primary-foreground shadow-xs"
                    : "text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                <Icon className="size-4 shrink-0" aria-hidden="true" />
                <span className="truncate">{item.label}</span>
              </Link>
            );
          })}
        </nav>

        <div className="flex flex-col gap-2 border-t p-3">
          <div className="px-3 py-1">
            <p className="truncate text-sm font-semibold text-foreground">{session.userName}</p>
            <p className="truncate text-xs text-muted-foreground">{session.roleSummary}</p>
          </div>
          <QuickSignOut />
        </div>
      </aside>

      {/* Mobile Staff Top Bar */}
      <header className="sticky top-0 z-40 border-b bg-card/90 px-3 py-2 backdrop-blur-md lg:hidden">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-2">
          <Link href={session.items[0]?.href ?? "/account"} className="flex items-baseline gap-1.5">
            <span className="font-display text-lg font-semibold tracking-tight">Stanford</span>
            <span className="text-xs font-medium text-muted-foreground">Vocabulary</span>
          </Link>
          <QuickSignOut compact />
        </div>
        <nav aria-label="Разделы рабочей панели" className="mx-auto mt-2 flex max-w-5xl gap-1 overflow-x-auto pb-0.5">
          {session.items.map((item) => {
            const active = isActive(item);
            const Icon = icons[item.icon];
            return (
              <Link
                key={item.href}
                href={item.href}
                prefetch={false}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-xl px-3 text-xs font-medium transition-colors",
                  active
                    ? "bg-primary text-primary-foreground"
                    : "bg-muted/60 text-muted-foreground hover:text-foreground",
                )}
              >
                <Icon className="size-3.5 shrink-0" aria-hidden="true" />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>
      </header>

      {/* Main Workspace */}
      <main
        id="main-content"
        tabIndex={-1}
        className="min-w-0 flex-1 px-4 pt-6 pb-[max(2.5rem,env(safe-area-inset-bottom))] outline-none sm:px-8 sm:pt-8"
      >
        {children}
      </main>
    </div>
  );
}
