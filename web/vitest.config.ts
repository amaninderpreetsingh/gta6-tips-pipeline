import { defineConfig, mergeConfig } from "vitest/config";
import viteConfig from "./vite.config";

// Inherits aliases and plugins from vite.config.ts; BASE_URL matches production.
export default mergeConfig(
  viteConfig,
  defineConfig({
    test: {
      include: ["src/**/*.test.{ts,tsx}", "scripts/**/*.test.{ts,js,mjs}"],
      environment: "node",
      allowOnly: false,
      // Vitest serves at "/" regardless of base; pin BASE_URL to the production value.
      env: { BASE_URL: viteConfig.base ?? "/" },
    },
  }),
);
