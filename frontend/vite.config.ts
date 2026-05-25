import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const BACKEND = "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
    host: "0.0.0.0",
    allowedHosts: ["pi4cam"],
    proxy: {
      "/stream":     { target: BACKEND, changeOrigin: true },
      "/status":     { target: BACKEND, changeOrigin: true },
      "/recordings": { target: BACKEND, changeOrigin: true },
      "/snapshot":   { target: BACKEND, changeOrigin: true },
      "/cameras":    { target: BACKEND, changeOrigin: true },
      "/settings":   { target: BACKEND, changeOrigin: true },
    },
  },
});
