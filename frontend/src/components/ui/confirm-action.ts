import { create } from 'zustand'

export interface Request {
  message: string
  name?: string
  action: string
  finish: (accepted: boolean) => void
}

export const useRequest = create<{ current: Request | null }>(() => ({ current: null }))

// Reject concurrent prompts. Never carry an approval into another page.
export function confirmAction(message: string, name?: string, action = message.split(' ')[0]) {
  if (useRequest.getState().current) return Promise.resolve(false)
  return new Promise<boolean>((resolve) => {
    function finish(accepted: boolean) {
      if (useRequest.getState().current?.finish !== finish) return
      useRequest.setState({ current: null })
      resolve(accepted)
    }
    useRequest.setState({ current: { message, name, action, finish } })
  })
}
