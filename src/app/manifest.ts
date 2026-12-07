import type { MetadataRoute } from "next";

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "Stanford Vocabulary",
    short_name: "Vocabulary",
    description: "Изучение и интервальное повторение английской лексики",
    start_url: "/",
    display: "standalone",
    background_color: "#eef2f6",
    theme_color: "#234770",
    lang: "ru",
    icons: [
      {
        src: "/icon.svg",
        sizes: "any",
        type: "image/svg+xml",
      },
    ],
  };
}
