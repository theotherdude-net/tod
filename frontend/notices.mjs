// Vite identifies the modules actually bundled. Some npm packages omit LICENSE
// or use a nonstandard filename. Keep their upstream notices in the build.
import { copyFileSync, readFileSync, readdirSync, writeFileSync, unlinkSync } from 'node:fs'

const read = file => readFileSync(file, 'utf8').trim()
const notices = new Map()
function add(name, text) {
  if (!text?.trim()) throw new Error(`Missing license text for ${name}`)
  if (!notices.has(text)) notices.set(text, [])
  notices.get(text).push(name)
}

const packages = JSON.parse(read('dist/licenses.json'))
if (!packages.length) throw new Error('Missing dependency inventory')
// Vite builds the import worker separately from the page dependency inventory.
if (readdirSync('dist/assets').some(file => file.startsWith('dudeImport.worker-')) &&
    !packages.some(pkg => pkg.name === 'sql.js')) {
  const { name, version, license } = JSON.parse(read('node_modules/sql.js/package.json'))
  packages.push({ name, version, identifier: license, text: read('node_modules/sql.js/LICENSE') })
}
for (const { name, version, identifier, text } of packages) {
  let notice = text
  if (!notice && identifier === 'MIT' && name.startsWith('@radix-ui/')) {
    notice = read('notices/radix-ui.txt')
  } else if (name === 'leaflet.markercluster') {
    notice ||= read('node_modules/leaflet.markercluster/MIT-LICENCE.txt')
  } else if (name === 'victory-vendor') {
    notice ||= read('notices/victory-vendor.txt')
    const vendor = 'node_modules/victory-vendor/lib-vendor'
    for (const lib of readdirSync(vendor).sort()) {
      add(`victory-vendor/${lib}`, read(`${vendor}/${lib}/LICENSE`))
    }
  } else if (name === 'react-remove-scroll-bar') {
    notice ||= read('notices/react-remove-scroll-bar.txt')
  }
  add(`${name}@${version} (${identifier || 'see notice'})`, notice)
}
for (const file of readdirSync('src/assets/fonts').sort()) {
  if (file.endsWith('-LICENSE.txt')) add(file, read(`src/assets/fonts/${file}`))
}
const sections = Array.from(notices, ([text, names]) => names.join('\n') + '\n\n' + text)
writeFileSync('dist/third-party-licenses.txt', sections.join('\n\n--------\n\n') + '\n')
copyFileSync('../LICENSE', 'dist/LICENSE.txt')
unlinkSync('dist/licenses.json')
console.log(`Checked notices for ${packages.length} bundled packages`)
