import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { initializeTheme } from './lib/theme'
import './index.css'
import App from './App.tsx'
import { Verification } from './components/auth/Verification'

// Apply theme class before first paint to prevent flash
initializeTheme()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
    <Verification />
  </StrictMode>,
)

if (import.meta.env.PROD && location.protocol === 'https:' && 'serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    void navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' }).catch(() => {
      // A restricted browser can still use the online app.
      console.warn('TOD could not enable the offline connection screen.')
    })
  }, { once: true })
}
