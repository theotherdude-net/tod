/**
 * The names a template prints or tests, in the order they appear. It reads the common forms;
 * a rarer one can be added by hand, and the server refuses to print a value it was not given.
 */
export function usedValues(content: string): string[] {
  const own = new Set(['device', 'loop', 'not', 'true', 'false', 'none'])
  for (const [, first, second] of content.matchAll(/\{%-?\s*(?:set|for)\s+(\w+)(?:\s*,\s*(\w+))?/g)) {
    own.add(first)
    if (second) own.add(second)
  }
  const found = new Set<string>()
  for (const [, name] of content.matchAll(/(?:\{\{-?|\{%-?\s*(?:el)?if)\s*(?:not\s+)?([a-zA-Z_]\w*)\b(?!\s*\()/g)) {
    if (!own.has(name)) found.add(name)
  }
  return [...found]
}
