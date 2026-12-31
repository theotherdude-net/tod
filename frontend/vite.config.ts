import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { TanStackRouterVite } from '@tanstack/router-plugin/vite'
import { sri } from 'vite-plugin-sri3'
import path from 'path'
import fs from 'fs'
import { packages } from './build/pollerPackages'

// Read version from package.json for global define
const pkg = JSON.parse(fs.readFileSync(path.resolve(__dirname, 'package.json'), 'utf-8'))

let installers: ReturnType<typeof packages> = []

// https://vite.dev/config/
export default defineConfig({
  define: {
    __APP_VERSION__: JSON.stringify(process.env.VITE_BUILD_VERSION || pkg.version),
  },
  plugins: [
    TanStackRouterVite({ target: 'react', autoCodeSplitting: true }),
    react(),
    {
      name: 'tod-poller-installers',
      apply: 'build',
      config() {
        installers = packages(
          process.env.TOD_AGENT_INSTALLERS || path.resolve(__dirname, 'agent-installers'),
        )
        const links = installers.map(({ platform, file, sha256 }) => [
          platform,
          { url: '/' + file, sha256 },
        ])
        return { define: { __POLLERS__: JSON.stringify(Object.fromEntries(links)) } }
      },
      generateBundle() {
        for (const { file, bytes } of installers) {
          this.emitFile({ type: 'asset', fileName: file, source: bytes })
        }
      },
    },
    sri(), // SRI hashes on production builds only (apply: 'build' by default)
  ],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
      lowlight: path.resolve(__dirname, './src/lib/routerosHighlighter.ts'),
    },
  },
  build: {
    license: { fileName: 'licenses.json' },
    // Let Rollup split at dynamic imports. Grouping entire feature directories
    // pulled their shared dependencies and the diff viewer into the entry page.
    chunkSizeWarningLimit: 1800,
  },
  server: {
    host: '0.0.0.0',
    // HTTPS required for Web Crypto API (crypto.subtle) on non-localhost origins.
    // Self-signed cert — click through browser warning once.
    https: fs.existsSync(path.resolve(__dirname, 'certs/dev-key.pem'))
      ? {
          key: fs.readFileSync(path.resolve(__dirname, 'certs/dev-key.pem')),
          cert: fs.readFileSync(path.resolve(__dirname, 'certs/dev-cert.pem')),
        }
      : undefined,
    proxy: {
      '/api': {
        target: process.env.VITE_API_URL || 'http://localhost:8001',
        changeOrigin: true,
        secure: false,
      },
    },
  },
})
