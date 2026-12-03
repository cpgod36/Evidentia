// The reviewer screens. `npm run dev` serves them on 127.0.0.1:5173 and passes /api to the trial server on
// 127.0.0.1:8000; `npm run build` writes static files to dist/, which the trial server serves itself.
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    proxy: { "/api": { target: "http://127.0.0.1:8000", changeOrigin: false } },
  },
  // the city's drawing is one large fixed file
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false, chunkSizeWarningLimit: 1600 },
});
