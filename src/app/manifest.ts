import type { MetadataRoute } from "next";

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "Stanford Vocabulary",
    short_name: "Vocabulary",
    description: "Изучение и интервальное повторение английской лексики",
    // Opens the cabinet; the proxy sends a signed-out visitor to the login page.
    start_url: "/account",
    display: "standalone",
    background_color: "#f8f6f1",
    theme_color: "#234770",
    lang: "ru",
    // Android Chrome needs raster 192 and 512 icons to offer installation (SPEC §12).
    icons: [
      { src: "/icon-192.png", sizes: "192x192", type: "image/png" },
      { src: "/icon-512.png", sizes: "512x512", type: "image/png" },
      { src: "/icon.svg", sizes: "any", type: "image/svg+xml" },
    ],
  };
}
