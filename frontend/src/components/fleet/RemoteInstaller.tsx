import { Button } from '@/components/ui/button'
import { NativeSelect } from '@/components/ui/native-select'
import { pollerPlatforms, type PollerPlatform } from '@/lib/pollerPlatforms'

declare const __POLLERS__: Partial<Record<PollerPlatform, { url: string; sha256: string }>>

export function RemoteInstaller({
  platform,
  change,
}: {
  platform: PollerPlatform
  change: (p: PollerPlatform) => void
}) {
  const { label, file } = pollerPlatforms[platform]
  const available = typeof __POLLERS__ === 'undefined' ? undefined : __POLLERS__[platform]
  return (
    <div className="space-y-2 rounded-lg bg-elevated p-3">
      <label className="block">
        Remote host
        <NativeSelect
          className="mt-1 block h-9 w-full"
          value={platform}
          onChange={(e) => change(e.target.value as PollerPlatform)}
        >
          {Object.entries(pollerPlatforms).map(([id, option]) => (
            <option key={id} value={id}>
              {option.label}
            </option>
          ))}
        </NativeSelect>
      </label>
      {available ? (
        <div className="space-y-2">
          <Button asChild variant="secondary" size="sm">
            <a href={available.url} download={file}>
              Download {label} installer
            </a>
          </Button>
          <details>
            <summary className="cursor-pointer text-text-secondary">SHA-256 checksum</summary>
            <code className="block break-all pt-1 text-xs">{available.sha256}</code>
          </details>
        </div>
      ) : (
        <p className="text-text-secondary">
          No {label} installer on this server. Use the V10 manual’s{' '}
          <strong>Build from source</strong> instructions.
        </p>
      )}
      <details>
        <summary className="cursor-pointer font-medium">Before you generate the code</summary>
        <p className="mt-2">
          Use a host at the site with HTTPS access to TOD.{' '}
          {platform === 'windows-x64'
            ? 'Open setup as an administrator and wait at Browse.'
            : 'Use a Linux host with systemd and sudo. Run uname -m to check the CPU. x86_64 means x64. aarch64 means ARM64.'}
        </p>
        <p className="mt-1">The code lasts 10 minutes. You can assign devices after pairing.</p>
      </details>
    </div>
  )
}

export function InstallStep({ platform }: { platform: PollerPlatform }) {
  const windows = platform === 'windows-x64'
  return (
    <div className="space-y-2">
      <h3 className="font-semibold">2. Install on {pollerPlatforms[platform].label}</h3>
      {windows ? (
        <p>
          In setup, choose <strong>Browse</strong>, open <code>agent.json</code> and confirm the
          address. Paste the code and choose <strong>Install and pair</strong>.
        </p>
      ) : (
        <>
          <p>Put both files in the same folder on the host. From there run</p>
          <code className="block break-all select-all">
            sudo sh ./{pollerPlatforms[platform].file} ./agent.json
          </code>
          <p>Check the address, confirm, then paste the code at the hidden prompt.</p>
        </>
      )}
    </div>
  )
}
