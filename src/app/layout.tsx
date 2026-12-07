import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { PwaRegister } from "./pwa-register";
import "./style.css";

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#234770",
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
    <html lang="ru">
      <body>
        <a className="skip-link" href="#main-content">Перейти к содержанию</a>
        <PwaRegister />
        <main id="main-content"><header>Stanford Vocabulary</header>{children}</main>
      </body>
    </html>
  );
}
