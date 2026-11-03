import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const backend = "http://127.0.0.1:8000";
// Local development only. Preserve the backend's Origin+CSRF boundary; never accept
// an arbitrary caller Origin through the development proxy.
function proxy() {
  return {
    "/api": {
      target: backend,
      changeOrigin: false,
      configure(server: import("vite").ProxyServer) {
        server.on("proxyReq", (outgoing, incoming) => {
          if (
            [
              "http://localhost:4173",
              "http://127.0.0.1:4173",
              "http://localhost:5173",
              "http://127.0.0.1:5173",
            ].includes(String(incoming.headers.origin))
          ) {
            outgoing.setHeader("Origin", "http://localhost:8000");
          }
        });
      },
    },
  };
}
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { host: "127.0.0.1", cors: false, proxy: proxy() },
  preview: { host: "127.0.0.1", cors: false, proxy: proxy() },
  build: {
    sourcemap: false,
    rollupOptions: {
      // Legal pages are separate static documents so they survive API outages.
      input: ["index.html", "privacy.html", "terms.html", "credits.html"],
    },
  },
});
