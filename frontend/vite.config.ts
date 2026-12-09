import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: process.env.VITE_BACKEND_PROXY || "http://localhost:8080",
        changeOrigin: true,
      },
      "/lab-api": {
        target: process.env.VITE_LAB_PROXY || "http://localhost:8100",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/lab-api/, ""),
      },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
  },
});
