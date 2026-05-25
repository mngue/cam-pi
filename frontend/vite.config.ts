import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
    host: "0.0.0.0",
    allowedHosts: ["pi4cam"],
    proxy: {
      "/stream": "http://localhost:8000",
      "/status": "http://localhost:8000",
      "/recordings": "http://localhost:8000",
      "/snapshot": "http://localhost:8000",
      "/cameras": "http://localhost:8000",
      "/settings": "http://localhost:8000",
    },
  },
});
