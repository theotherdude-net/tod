export const pollerPlatforms = {
  'linux-x64': { label: 'Linux x64', file: 'TOD-Agent-V10-linux-x64.run' },
  'linux-arm64': {
    label: 'Linux ARM64',
    file: 'TOD-Agent-V10-linux-arm64.run',
  },
  'windows-x64': {
    label: 'Windows x64',
    file: 'TOD-Agent-V10-windows-x64.exe',
  },
} as const

export type PollerPlatform = keyof typeof pollerPlatforms
