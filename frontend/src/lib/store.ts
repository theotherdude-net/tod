import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { applyTheme, getInitialTheme } from './theme'

type UIScale = 100 | 110 | 125

interface UIState {
  selectedTenantId: string | null
  freshness: number
  setFreshness: (freshness: number) => void
  theme: 'dark' | 'light'
  uiScale: UIScale

  setSelectedTenantId: (id: string | null) => void
  setTheme: (theme: 'dark' | 'light') => void
  setUIScale: (scale: UIScale) => void
}

export const useUIStore = create<UIState>()(
  persist(
    (set) => ({
      selectedTenantId: null,
      freshness: 10,
      setFreshness: (freshness) => set({ freshness }),
      theme: getInitialTheme(),
      uiScale: 100,

      setSelectedTenantId: (id) => set({ selectedTenantId: id }),
      setTheme: (theme) => {
        applyTheme(theme)
        set({ theme })
      },
      setUIScale: (scale) => {
        document.documentElement.style.zoom = `${scale}%`
        set({ uiScale: scale })
      },
    }),
    {
      name: 'tod-ui-state',
      partialize: (state) => ({
        freshness: state.freshness,
        theme: state.theme,
        selectedTenantId: state.selectedTenantId,
        uiScale: state.uiScale,
      }),
    },
  ),
)
