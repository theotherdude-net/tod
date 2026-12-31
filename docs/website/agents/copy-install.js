const button = document.getElementById('copy-install')
const promptText = document.getElementById('install-prompt')
const feedback = document.getElementById('copy-status')

if (navigator.clipboard?.writeText) {
  button.hidden = false
  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(promptText.textContent)
      feedback.textContent = 'Copied. Paste into your agent.'
    } catch {
      window.getSelection().selectAllChildren(promptText)
      feedback.textContent = 'Text selected. Press Command+C on Mac or Ctrl+C on Windows or Linux.'
    }
  })
}
