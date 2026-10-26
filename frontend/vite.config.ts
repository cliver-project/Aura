import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { readFileSync } from "node:fs";
import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";

function envFileValue(key: string): string | undefined {
  try {
    const contents = readFileSync(fileURLToPath(new URL("../.env", import.meta.url)), "utf8");
    const line = contents
      .split(/\r?\n/)
      .reverse()
      .find((candidate) => new RegExp(`^(?:export\\s+)?${key}\\s*=`).test(candidate.trim()));
    if (!line) return undefined;
    const value = line.slice(line.indexOf("=") + 1).split("#")[0].trim();
    return value.replace(/^["']|["']$/g, "");
  } catch {
    return undefined;
  }
}

function positivePort(value: string | undefined, fallback: number): number {
  const parsed = Number.parseInt(value ?? "", 10);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : fallback;
}

const rawOffset = Number.parseInt(
  process.env.AURA_PORT_OFFSET ?? envFileValue("AURA_PORT_OFFSET") ?? "",
  10,
);
const portOffset = Number.isInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 100;
const backendPort = positivePort(process.env.AURA_BACKEND_PORT, 8000 + portOffset);
const frontendPort = positivePort(process.env.AURA_FRONTEND_PORT, 5173 + portOffset);
const backend = `http://127.0.0.1:${backendPort}`;

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  server: {
    host: "127.0.0.1",
    port: frontendPort,
    strictPort: true,
    proxy: {
      "/api": {
        target: backend,
        changeOrigin: true,
        ws: true,
      },
    },
  },
});
