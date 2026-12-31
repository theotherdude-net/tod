export const ROLE_LABELS: Record<string, string> = {
  super_admin: 'Super admin',
  tenant_admin: 'Administrator',
  operator: 'Operator',
  viewer: 'Viewer',
}

/** What each role someone can be given may do. */
export const ROLE_ABOUT: Record<string, string> = {
  tenant_admin: 'Everything in this organization, users included.',
  operator: 'Changes configuration and handles alerts. No users.',
  viewer: 'Sees devices and alerts. Changes nothing.',
}
