/** What a recorded action was, in words. One that is not listed shows its own name, tidied. */
const WORDS: Record<string, string> = {
  login: 'Signed in', login_srp: 'Signed in', login_upgrade: 'Signed in and upgraded the account', logout: 'Signed out',
  password_change: 'Changed a password', password_reset: 'Reset a password', account_deleted: 'Deleted an account', data_export: 'Exported account data',
  api_key_create: 'Created an API key', api_key_revoke: 'Revoked an API key',
  device_create: 'Added a device', device_bulk_add: 'Added several devices', device_adopt: 'Adopted a device', device_update: 'Changed a device',
  device_delete: 'Deleted a device', device_bulk_tag: 'Tagged devices', device_identity_accept: 'Accepted a new device identity', device_tls_downgrade: 'Lowered a device’s connection security',
  'site.created': 'Created a site', 'site.updated': 'Changed a site', 'site.deleted': 'Deleted a site',
  'credential_profile.create': 'Created a credential profile', 'credential_profile.update': 'Changed a credential profile', 'credential_profile.delete': 'Deleted a credential profile',
  config_browse: 'Read configuration', config_add: 'Added a configuration entry', config_set: 'Changed a configuration entry', config_remove: 'Removed a configuration entry', config_execute: 'Ran a command',
  config_backup_manual_trigger: 'Started a backup', config_snapshot_created: 'Stored a configuration snapshot', config_diff_generated: 'Recorded a configuration change', config_snapshot_skipped_duplicate: 'Skipped an unchanged snapshot',
  firmware_upgrade: 'Firmware upgrade', maintenance_create: 'Planned maintenance', maintenance_update: 'Changed maintenance', maintenance_delete: 'Deleted maintenance',
  alert_rule_create: 'Created an alert rule', alert_rule_update: 'Changed an alert rule', alert_rule_delete: 'Deleted an alert rule',
  check_created: 'Created a check', check_changed: 'Changed a check', check_deleted: 'Deleted a check',
  ca_create: 'Created the certificate authority', cert_sign: 'Signed a certificate', cert_deploy: 'Installed a certificate', cert_bulk_deploy: 'Installed several certificates', cert_rotate: 'Renewed a certificate', cert_revoke: 'Revoked a certificate',
  ssh_session_open: 'Opened SSH', ssh_session_end: 'Closed SSH', terminal_enroll: 'Registered a terminal',
  winbox_tunnel_open: 'Opened WinBox', winbox_tunnel_close: 'Closed WinBox', winbox_remote_session_create: 'Opened WinBox in the browser', winbox_remote_session_terminate: 'Ended WinBox session',
  agent_registered: 'Registered a remote poller', agent_revoked: 'Revoked a remote poller', agent_assigned: 'Assigned a remote poller', agent_device_added: 'Added a device to a remote poller',
  subnet_scan: 'Scanned a network', 'incident_note.add': 'Added an incident note', 'incident_note.remove': 'Removed an incident note', incident_context: 'Read an incident', resolution_search: 'Searched past resolutions', evidence_read: 'Read evidence',
  flows_read: 'Read traffic flows', telemetry_events_read: 'Read logs', telemetry_binding_created: 'Assigned a sender', telemetry_binding_removed: 'Removed a sender', telemetry_retention_changed: 'Changed how long data is kept',
  bulk_success: 'Bulk command ran', bulk_unknown: 'Bulk command with an unknown outcome',
}
export function actionWords(action: string) {
  if (Object.hasOwn(WORDS, action)) return WORDS[action]
  const tidy = action.replace(/[_.]/g, ' ')
  return tidy.charAt(0).toUpperCase() + tidy.slice(1)
}
