import { copyFileSync, existsSync, mkdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath, URL } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

/** GitHub Pages has no SPA fallback: ship the app shell again at spoilers/ so that URL loads. */
const spoilersPage = (): Plugin => {
  let outDir = "dist";
  return {
    name: "spoilers-page",
    apply: "build",
    configResolved(c) {
      outDir = c.build.outDir;
    },
    closeBundle() {
      // closeBundle also runs after a failed build; don't bury that error under ENOENT.
      if (!existsSync(join(outDir, "index.html"))) return;
      mkdirSync(join(outDir, "spoilers"), { recursive: true });
      copyFileSync(join(outDir, "index.html"), join(outDir, "spoilers", "index.html"));
    },
  };
};

// GitHub Pages project site: https://amaninderpreetsingh.github.io/gta6-tips/
export default defineConfig({
  base: "/gta6-tips/",
  plugins: [react(), tailwindcss(), spoilersPage()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
});
