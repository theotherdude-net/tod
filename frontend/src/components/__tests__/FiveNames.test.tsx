// One name for each of five things, wherever a person reads it: the Settings index, the pages
// that own them, Connected services with its remote pollers, the smaller screens that mention
// them, page titles and the command palette.
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import addDevice from '@/components/fleet/AddDeviceForm.tsx?raw'
import bulkAdd from '@/components/fleet/BulkAddForm.tsx?raw'
import checks from '@/components/checks/ChecksPage.tsx?raw'
import credentialForm from '@/components/settings/CredentialProfileForm.tsx?raw'
import credentialsPage from '@/components/settings/CredentialProfilesPage.tsx?raw'
import overview from '@/components/fleet/Overview.tsx?raw'
import palette from '@/components/command-palette/CommandPalette.tsx?raw'
import providerConfig from '@/components/config-editor/ProviderConfig.tsx?raw'
import servicesPage from '@/components/fleet/IntegrationCenter.tsx?raw'
import pollerDialog from '@/components/fleet/RemotePollerDialog.tsx?raw'
import servicesPreview from '@/components/fleet/IntegrationPreview.tsx?raw'
import titles from '@/hooks/usePageTitle.ts?raw'
import downstream from '@/components/vpn/Downstream.tsx?raw'
import dudeReview from '@/components/fleet/DudeReview.tsx?raw'
import privacy from '@/routes/privacy.tsx?raw'
import routerHelp from '@/components/fleet/RouterSetupHelp.tsx?raw'
import snmpSection from '@/components/fleet/SNMPMetricsSection.tsx?raw'
import templateEditor from '@/components/settings/SNMPTemplateEditor.tsx?raw'
import testPanel from '@/components/settings/ProfileTestPanel.tsx?raw'
import unifiPorts from '@/components/fleet/UniFiPorts.tsx?raw'
import keysRoute from '@/routes/_authenticated/settings.api-keys.tsx?raw'
import credentialsRoute from '@/routes/_authenticated/settings.credentials.tsx?raw'
import templatesRoute from '@/routes/_authenticated/settings.snmp-profiles.tsx?raw'
import { api, type UserMe } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { IntegrationCenter } from '@/components/fleet/IntegrationCenter'
import { ApiKeysPage } from '@/components/settings/ApiKeysPage'
import { CredentialProfilesPage } from '@/components/settings/CredentialProfilesPage'
import { SettingsPage } from '@/components/settings/SettingsPage'
import { SNMPProfileEditorPage } from '@/components/settings/SNMPProfileEditorPage'

vi.hoisted(() => {
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} })
})
vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children }: { to: string; children: ReactNode }) => <a href={to}>{children}</a>,
  useNavigate: () => vi.fn(),
  useRouter: () => ({ navigate: vi.fn() }),
}))
vi.mock('@/components/fleet/IntegrationPreview', () => ({ IntegrationPreview: () => null }))

const services = servicesPage + pollerDialog

// The literal table. `old` is what a person could read before; `now` replaces it.
const names = [
  { thing: 'saved device logins', old: /credentials? profiles?/i, now: 'Device credentials' },
  { thing: 'OID and MIB sets', old: /SNMP (device |collection )?profiles?/i, now: 'SNMP collection templates' },
  { thing: 'keys for programs', old: /(?<!TOD |Network |Manager |SendGrid |read-only )API keys?/i, now: 'TOD API keys' },
  // The program keeps its name: "remote poller (the TOD agent program)" is said where it must be.
  { thing: 'agents', old: /(?<!the TOD )\bagents?\b/i, now: 'Remote pollers' },
  { thing: 'controllers and senders', old: /\bintegrations?\b/i, now: 'Connected services' },
]
// Never the bare word for one of the five: "profile", or "template" and "credential" alone.
const bare = /\bprofiles?\b|(?<!collection )\btemplates?\b|(?<!device )\bcredential\b/i
const oldNames = (text: string) =>
  names.flatMap(({ thing, old }) => {
    const hit = text.match(old)
    return hit ? [`${thing}: "${hit[0]}"`] : []
  })
// What a source file shows a person: its quoted sentences and the text between its tags.
// Imports, comments, words joined by punctuation, and the program's own command, file and
// folder names (tod-agent, agent.json) are left out.
const shown = (source: string) =>
  source
    .replace(/tod-agent|agent\.json/g, '')
    // a value put into a sentence is the operator's data, not the screen's words
    .replace(/\$\{[^}]*\}/g, '…')
    .split('\n')
    .filter((line) => !/^\s*(import |\/\/|\{\/\*|\*)/.test(line) && !/queryKey|aria-labelledby|htmlFor|\bid=/.test(line))
    .flatMap((line) => [
      ...[...line.matchAll(/'([^'\n]*)'|"([^"\n]*)"|`([^`\n]*)`/g)].map((m) => m[1] ?? m[2] ?? m[3]),
      ...[...line.matchAll(/>([^<>{}]+)</g)].map((m) => m[1]),
      /^\s*[A-Z][^<>{}=;]*$/.test(line) ? line : '',
    ])
    .filter((text) => / /.test(text.trim()) || /^[A-Z][a-z]+s?$/.test(text.trim()))
    .join('\n')

const person: UserMe = {
  id: 'user-1', email: 'person@example.com', name: 'Example Person', role: 'tenant_admin', tenant_id: 'org-1', auth_version: 1,
}
beforeEach(() => {
  useAuth.setState({ user: person, isAuthenticated: true, isLoading: false })
  // Every list is empty: the names looked for are the screens' own words, not data.
  vi.spyOn(api, 'get').mockImplementation(async (url: string) => ({
    data: url.includes('terminal') ? { keys: [] } : url.endsWith('/credential-profiles') ? { profiles: [] } : [],
  }))
})
afterEach(() => {
  cleanup()
  useAuth.setState(useAuth.getInitialState())
  vi.restoreAllMocks()
})
const show = (ui: ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      {ui}
    </QueryClientProvider>,
  ).container

describe.each<[string, ReactNode, string[]]>([
  ['Settings', <SettingsPage />, ['TOD API keys']],
  ['SNMP collection templates', <SNMPProfileEditorPage tenantId="org-1" />, ['SNMP collection templates']],
  ['TOD API keys', <ApiKeysPage tenantId="org-1" />, ['TOD API keys']],
  ['Device credentials', <CredentialProfilesPage tenantId="org-1" />, ['Device credentials', 'New device credential', 'Shared device credentials']],
  ['Connected services', <IntegrationCenter />, ['Connected services', 'Remote pollers', 'Enroll remote poller']],
])('%s', (_, ui, expected) => {
  it('shows the new names and no old one', async () => {
    const page = show(ui)
    // Wait for the names themselves, so an empty or failed render cannot pass.
    await waitFor(() => {
      for (const name of expected) expect(page.textContent).toContain(name)
    })
    expect(oldNames(page.textContent ?? '')).toEqual([])
    expect(page.textContent).not.toMatch(/\bprofiles?\b/i)
  })
})

it('lists three of the five on the Settings index, each in full with what it is for', async () => {
  const page = show(<SettingsPage />)
  await waitFor(() => expect(page.querySelectorAll('a').length).toBeGreaterThan(3))
  const entries = [...page.querySelectorAll('a')].map((a) => a.textContent)
  expect(entries).toEqual(
    expect.arrayContaining([
      'TOD API keysKeys that let a program or script use TOD',
      'Device credentialsSaved logins TOD uses to reach devices, and which devices use them',
      'SNMP collection templatesThe OIDs and MIBs TOD collects from a kind of SNMP device',
    ]),
  )
  expect(page.textContent).not.toMatch(bare)
})

it.each([
  ['the SNMP collection template page', '', SNMPProfileEditorPage],
])('never writes the bare word on %s', async (_, __, Page) => {
  const page = show(<Page tenantId="org-1" />)
  await waitFor(() => expect(page.querySelector('h1')).not.toBeNull())
  expect(page.textContent).not.toMatch(bare)
})

it.each([
  ['Add device', addDevice],
  ['the alert labels on Overview', overview],
  ['bulk add', bulkAdd],
  ['the device credentials page', credentialsPage],
  ['the device credential form', credentialForm],
  ['Connected services', services],
  ['the summary of connected services', servicesPreview],
  ['configuration of a device managed by a connected service', providerConfig],
  ['the Checks page', checks],
  ['VPN targets', downstream],
  ['the import review', dudeReview],
  ['the privacy page', privacy],
  ['router setup help', routerHelp],
  ['the SNMP section of a device', snmpSection],
  ['the SNMP collection template editor', templateEditor],
  ['the template test panel', testPanel],
  ['UniFi ports', unifiPorts],
  ['the TOD API keys route', keysRoute],
  ['the device credentials route', credentialsRoute],
  ['the SNMP collection templates route', templatesRoute],
])('writes no old name and no bare "profile" in %s', (_, source) => {
  expect(oldNames(shown(source))).toEqual([])
  expect(shown(source).match(/.*\bprofiles?\b.*/gi) ?? []).toEqual([])
})

it('says once, beside the command, that the remote poller is the TOD agent program', () => {
  expect(services.match(/remote poller \(the TOD agent program\)/g)).toHaveLength(1)
  expect(services).toContain('<code>tod-agent agent.json --pair</code>')
  expect(shown(services)).not.toMatch(/\bcredentials?\b/i)
})

it('titles the three settings pages and the services page with the new names', () => {
  const title = (path: string) => titles.match(new RegExp(`'${path}': '([^']+)'`))?.[1]
  expect({
    credentials: title('/settings/credentials'),
    templates: title('/settings/snmp-profiles'),
    keys: title('/settings/api-keys'),
    services: title('/integrations'),
  }).toEqual({
    credentials: 'Device credentials',
    templates: 'SNMP collection templates',
    keys: 'TOD API keys',
    services: 'Connected services',
  })
})

it('shows no old name in the command palette', () => {
  const read = [...palette.matchAll(/(?:label|description): '([^']+)'/g)].map((m) => m[1])
  expect(read.length).toBeGreaterThan(10)
  expect(read.filter((text) => oldNames(text).length)).toEqual([])
})

it('leaves the program\'s own names alone when it reads a source file', () => {
  const sample = ['  <code>tod-agent agent.json --pair</code>', '  Save this as agent.json on the host.', "  'Enroll agent'"].join('\n')
  expect(oldNames(shown(sample))).toEqual(['agents: "agent"'])
  expect(shown(sample)).not.toContain('json')
})

it('reads only text a person sees when it checks a source file', () => {
  const sample = [
    "import { credentialProfilesApi } from '@/lib/api'",
    "  queryKey: ['snmp-profiles', tenantId],",
    '  // An agent is mentioned in a comment',
    "  setError('Select a credential profile')",
    '  <Label>SNMP Profile</Label>',
    '            Use one agent per site.',
  ].join('\n')
  expect(oldNames(shown(sample))).toEqual([
    'saved device logins: "credential profile"',
    'OID and MIB sets: "SNMP Profile"',
    'agents: "agent"',
  ])
})
