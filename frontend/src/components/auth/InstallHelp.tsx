/** Native installation menus work without camera access or an app store. */
export function InstallHelp() {
  return (
    <details className="install-help text-sm">
      <summary className="cursor-pointer font-medium text-accent">Add TOD to your home screen</summary>
      <div className="space-y-2 pb-3 text-text-secondary">
        <p><strong>iPhone</strong> · In Safari, tap Share → Add to Home Screen. Turn on Open as Web App if offered, then tap Add.</p>
        <p><strong>Android</strong> · In Chrome’s menu, choose Install and create shortcut → Install. Some versions call this Add to Home screen.</p>
        <p>Open TOD from its new icon. If it asks you to sign in, tap Use desktop to get a code.</p>
      </div>
    </details>
  )
}
