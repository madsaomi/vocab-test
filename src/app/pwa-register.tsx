"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import { clearUserCacheAndDrafts, syncOfflineDrafts } from "@/lib/offline-drafts";

export function PwaRegister() {
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    if (typeof window !== "undefined" && "serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const isPasswordChanged =
      pathname === "/"
      && new URLSearchParams(window.location.search).get("status") === "changed";

    if (isPasswordChanged) {
      void clearUserCacheAndDrafts();
      return;
    }

    const syncNow = () => {
      if (!navigator.onLine) return;
      void syncOfflineDrafts().then((result) => {
        if (result.shouldRefresh) {
          router.refresh();
        }
      });
    };

    syncNow();
    window.addEventListener("online", syncNow);
    return () => {
      window.removeEventListener("online", syncNow);
    };
  }, [pathname, router]);

  return null;
}
