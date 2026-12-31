// The comparison view asks lowlight for all its languages, about a megabyte.
// Router exports need one. vite.config.ts points `lowlight` at this file.
import routeros from 'highlight.js/lib/languages/routeros'

export { createLowlight } from '../../node_modules/lowlight/lib/index.js'
export const all = { routeros }
