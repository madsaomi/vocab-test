"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";

export type HeaderNavItem = {
  href: string;
  label: string;
  exact?: boolean;
};

export function HeaderNav({ items, userName }: { items: HeaderNavItem[]; userName: string }) {
  const pathname = usePathname();

  const isActive = (item: HeaderNavItem) => {
    if (item.exact) return pathname === item.href;
    return pathname === item.href || pathname.startsWith(`${item.href}/`);
  };

  return (
    <div className="flex min-w-0 flex-1 items-center justify-end gap-2 sm:gap-3">
      <nav aria-label="Основная навигация" className="flex min-w-0 items-center gap-1 overflow-x-auto">
        {items.map((item) => {
          const active = isActive(item);
          return (
            <Link
              key={item.href}
              href={item.href}
              prefetch={false}
              aria-current={active ? "page" : undefined}
              className={cn(
                "inline-flex min-h-9 shrink-0 items-center rounded-xl px-3 text-sm font-medium transition-colors",
                active
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground hover:bg-muted/80 hover:text-foreground",
              )}
            >
              {item.label}
            </Link>
          );
        })}
      </nav>
      <Link
        href="/account"
        prefetch={false}
        className="hidden max-w-44 truncate border-l border-border pl-3 text-sm font-medium text-foreground/85 hover:text-foreground md:inline-block"
        title={userName}
      >
        {userName}
      </Link>
    </div>
  );
}
