const BLOCKED_COMMAND_PREFIXES = [
  '/system/reset-configuration',
  '/system/shutdown',
  '/system/reboot',
  '/system/backup',
  '/system/license',
  '/radius',
  '/export',
  '/import',
  '/user',
  '/password',
  '/certificate',
]

export function checkCommandBlocked(command: string): string | null {
  const normalized =
    '/' +
    command
      .trim()
      .toLowerCase()
      .replace(/^[/]+/, '')
      .replace(/[\s/]+/g, '/')
  for (const blocked of BLOCKED_COMMAND_PREFIXES) {
    if (normalized.startsWith(blocked)) {
      return `Command matches dangerous prefix "${blocked}". This operation is blocked for safety.`
    }
  }
  return null
}
