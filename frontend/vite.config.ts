import path from 'node:path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// https://vite.dev/config/
// `npm run tunnel` serves the app and its API from one origin, so a public tunnel
// (cloudflared) to port 5173 is enough for a live demo. The backend stays on loopback.
export default defineConfig(({ mode }) => {
  const tunnel = mode === 'tunnel'
  return {
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: {
        '@': path.resolve(import.meta.dirname, './src'),
      },
    },
    // Same-origin API calls (/api/...) instead of http://localhost:8001.
    define: tunnel ? { 'import.meta.env.VITE_API_URL': JSON.stringify('') } : {},
    server: {
      port: 5173,
      allowedHosts: tunnel ? ['.trycloudflare.com'] : undefined,
      proxy: tunnel
        ? {
            '/api': {
              target: 'http://127.0.0.1:8001',
              configure: (proxy) => {
                proxy.on('proxyReq', (proxyReq, req) => {
                  // cloudflared adds the visitor's IP; Uvicorn trusts it from a loopback proxy and the backend's
                  // local mode then refuses the request (403). The tunnel itself is the access boundary here.
                  for (const header of ['x-forwarded-for', 'forwarded', 'x-real-ip', 'cf-connecting-ip']) {
                    proxyReq.removeHeader(header)
                  }
                  // A page served through the tunnel calling its own /api is same-origin. Present it as the
                  // configured local origin; requests from any other site keep their Origin and are refused.
                  const origin = req.headers.origin
                  if (origin && new URL(origin).host === req.headers.host) {
                    proxyReq.setHeader('origin', 'http://localhost:5173')
                  }
                })
              },
            },
          }
        : undefined,
    },
  }
})
