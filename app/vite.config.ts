import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [tailwindcss()],
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  resolve: { alias: { "@": fileURLToPath(new URL(".", import.meta.url)) } },
  build: {
    lib: {
      entry: fileURLToPath(new URL("./dashboard.tsx", import.meta.url)),
      name: "FundOrFlagHero",
      formats: ["iife"],
      fileName: () => "velaris.js",
      cssFileName: "velaris",
    },
  },
});
