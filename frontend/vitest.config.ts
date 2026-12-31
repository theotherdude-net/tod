import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import path from 'path'
import pkg from './package.json'

export default defineConfig({
  define: { __APP_VERSION__: JSON.stringify(process.env.VITE_BUILD_VERSION || pkg.version) },
  plugins: [react()],
  test: {
    environment: 'jsdom',
    // Let jsdom provide per-document storage when Node has its own localStorage getter.
    execArgv: process.allowedNodeEnvironmentFlags.has('--no-experimental-webstorage')
      ? ['--no-experimental-webstorage']
      : [],
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    // Bundle the comparison view as the build does, so its languages match.
    server: { deps: { inline: [/@git-diff-view/] } },
    include: ['src/**/*.test.{ts,tsx}'],
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
      lowlight: path.resolve(__dirname, './src/lib/routerosHighlighter.ts'),
    },
  },
})
