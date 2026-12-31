import { RouterProvider, createRouter } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { routeTree } from './routeTree.gen'
import { useAuth } from './lib/auth'
import { LoadingText } from './components/ui/skeleton'

const router = createRouter({
  routeTree,
  defaultPreload: 'intent',
})

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}

function AppInner() {
  const [startup, setStartup] = useState<{ error: string | null } | null>(null)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    void useAuth.getState().checkAuth().then(() => {
      if (active) setStartup({ error: useAuth.getState().error })
    })
    return () => { active = false }
  }, [attempt])

  if (startup?.error) {
    return (
      <main className="flex min-h-screen flex-col items-center justify-center gap-3 bg-background p-4">
        <p role="alert">{startup.error}</p>
        <button
          className="text-accent underline"
          onClick={() => {
            setStartup(null)
            setAttempt((value) => value + 1)
          }}
        >
          Retry
        </button>
      </main>
    )
  }

  // Only show loading text during initial auth check -- NOT on subsequent isLoading changes.
  // Reacting to isLoading here would unmount the entire router tree (including LoginPage)
  // every time an auth action sets isLoading, destroying all component local state.
  if (!startup) {
    return (
      <div className="flex items-center justify-center min-h-screen bg-background">
        <LoadingText />
      </div>
    )
  }

  return <RouterProvider router={router} />
}

export default AppInner
