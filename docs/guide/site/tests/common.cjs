// In docs/guide: node site/tests/name.cjs path/to/index.html [archive.html]
const fs = require('node:fs'),
  path = require('node:path')
const { pathToFileURL } = require('node:url'),
  assert = require('node:assert/strict')
const checkout = path.resolve(__dirname, '../../../..')
const app = path.resolve(checkout, 'frontend')
const { chromium } = require(path.join(app, 'node_modules/playwright'))
const boot = () =>
  chromium.launch({
    executablePath:
      process.env.V10_CHROME ||
      (process.platform === 'darwin'
        ? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
        : undefined),
    args: [
      '--disable-background-networking',
      '--disable-features=Translate',
      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost',
    ],
  })
const out = path.resolve(__dirname, '../qa')
fs.mkdirSync(out, { recursive: true })
const args = process.argv.slice(2)
const url = (file) => pathToFileURL(path.resolve(file)).href
const save = (name, data) => fs.writeFileSync(path.join(out, name + '.json'), JSON.stringify(data, null, 2))
async function exercise(run) {
  const b = await boot()
  try {
    for (const file of args) {
      const issues = []
      const p = await b.newPage({
        viewport: { width: 1440, height: 900 },
        serviceWorkers: 'block',
        acceptDownloads: true,
      })
      await p.route(/^https?:/, (r) => {
        issues.push('external ' + r.request().url().slice(0, 68))
        return r.abort()
      })
      p.on('pageerror', (e) => issues.push(e.message.slice(0, 130)))
      p.on('console', (msg) => {
        if (msg.type() === 'error') issues.push(msg.text().slice(0, 130))
      })
      p.setDefaultTimeout(7000)
      await p.addInitScript(() =>
        addEventListener('DOMContentLoaded', () => {
          for (const v of document.querySelectorAll('video')) v.muted = true
        }),
      )
      try {
        await run(p, url(file), file)
        assert.deepEqual(issues, [])
      } finally {
        if (issues.length) console.log(issues.slice(0, 5))
        await p.close()
      }
    }
  } finally {
    await b.close()
  }
}
module.exports = { boot, fs, path, out, args, url, save, exercise, assert }
