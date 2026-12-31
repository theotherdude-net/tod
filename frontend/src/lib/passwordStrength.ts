import type { ZxcvbnResult } from '@zxcvbn-ts/core'

export type PasswordCheck = (password: string) => Pick<ZxcvbnResult, 'score' | 'feedback'>

/**
 * Fetch the password check. Its lists of common passwords, names and words are
 * over a megabyte, so only a form that needs them loads them. The server never
 * sees a new password, which makes this the only strength check: keep the lists whole.
 */
export async function loadPasswordCheck(): Promise<PasswordCheck> {
  const [{ zxcvbn, zxcvbnOptions }, common, english] = await Promise.all([
    import('@zxcvbn-ts/core'),
    import('@zxcvbn-ts/language-common'),
    import('@zxcvbn-ts/language-en'),
  ])
  zxcvbnOptions.setOptions({
    graphs: common.adjacencyGraphs,
    dictionary: { ...common.dictionary, ...english.dictionary },
    translations: english.translations,
  })
  return password => zxcvbn(password)
}
