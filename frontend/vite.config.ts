import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig, loadEnv } from "vite"

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "TALENTSCOPE_")
  const target = env.TALENTSCOPE_API_TARGET || "http://127.0.0.1:8765"
  const proxy = { "/api": target, "/health": target }

  return {
    plugins: [react(), tailwindcss()],
    server: { proxy: mode === "vercel" ? undefined : proxy, strictPort: true },
    preview: { proxy, strictPort: true },
  }
})
