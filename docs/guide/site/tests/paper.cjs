// Exercise screen, print and screen again with a checklist already open.
const { exercise, assert, path, fs } = require('./common.cjs')
const link = 'https://theotherdude.net/agents/'
async function paper(page, scope, prompt, install = true) {
  const address = link + (install ? '#install' : '')
  const note = scope.locator('.on-paper a')
  assert.ok(await prompt.isVisible())
  assert.ok(!(await note.isVisible()))
  await page.emulateMedia({ media: 'print' })
  assert.ok(!(await prompt.isVisible()), 'Do not print an expanded agent prompt')
  assert.ok(await note.isVisible())
  assert.equal(await note.getAttribute('href'), address)
  assert.equal(await note.innerText(), address.slice('https://'.length))
  if (install) {
    const text = await scope.innerText()
    assert.match(text, /administrator email/)
    assert.match(text, /Emergency Kit/)
    assert.match(text, /Check readiness and HTTPS/)
    assert.doesNotMatch(text, /Review and copy|Prepare The Other Dude V10/)
  }
  await page.emulateMedia({ media: 'screen' })
  assert.ok(await prompt.isVisible())
  assert.ok(!(await note.isVisible()))
}
exercise(async (page, url, file) => {
  await page.goto(url + '#manual/credentials')
  const related = page.locator('#topic-credentials .related a').first()
  const chevron = () => related.evaluate((el) => getComputedStyle(el, '::after').content)
  assert.ok(await related.isVisible())
  assert.equal(await chevron(), '""')
  await page.emulateMedia({ media: 'print' })
  assert.equal(await chevron(), 'none', 'Printed page numbers need no arrow or trailing border')
  await page.emulateMedia({ media: 'screen' })
  await page.goto(url + '#manual/agent-install')
  const topic = page.locator('#topic-agent-install')
  await topic.locator('summary').click()
  await paper(page, topic, topic.locator('pre code'))
  assert.ok(await topic.locator('.copy').isVisible())
  if (path.basename(file) === 'index.html') {
    const text = fs.readFileSync(path.join(path.dirname(file), 'llms-full.txt'), 'utf8')
    assert.ok(text.includes('Prepare The Other Dude V10 on the approved'))
    assert.ok(!text.includes('theotherdude.net/agents/#install'))
    await page.goto(new URL('agents/index.html#install', url).href)
    await paper(page, page.locator('main'), page.locator('#install-prompt'), false)
    const plain = await page.context().browser().newPage({ javaScriptEnabled: false, offline: true })
    try {
      await plain.goto(new URL('docs/agent-install.html', url).href)
      await plain.locator('details summary').click()
      await paper(plain, plain.locator('main'), plain.locator('pre code'))
    } finally {
      await plain.close()
    }
  }
  console.log(path.basename(file), 'online prompts and paper instructions verified')
}).catch((e) => {
  console.error(e.stack.slice(0, 800))
  process.exitCode = 1
})
