/**
 * What to say for each outcome of a connection test, and the one thing to check next.
 * `words` states what the test observed. `next` is a place to look, not a diagnosis.
 * A reason that is not listed is shown with the server's own message only.
 */
export const CONNECTION_REASONS: Record<string, { words: string; next: string }> = {
  ok: {
    words: 'The router answered, accepted the login and answered a query.',
    next: 'Nothing to fix. The poller reaches it on its next round.',
  },
  unreachable: {
    words: 'Nothing answered at this address and port.',
    next: 'Check the IP address and API port, and that the router allows API connections from the poller.',
  },
  timeout: {
    words: 'The connection attempt ran out of time.',
    next: 'Check the route to the router and any firewall on the way that drops packets without answering.',
  },
  tls_cipher_mismatch: {
    words: 'The router and the poller found no TLS cipher they both accept.',
    next: 'Check that the api-ssl service on the router has a certificate, or choose another API connection for this device.',
  },
  tls_cert_untrusted: {
    words: 'The router presented a certificate that TOD does not trust.',
    next: 'Check which authority signed the certificate and whether TOD is configured with it.',
  },
  tls_cert_changed: {
    words: 'The router presented a different certificate from the one pinned for it.',
    next: 'Open the device and compare the new certificate before accepting it.',
  },
  tls_error: {
    words: 'The TLS handshake did not complete.',
    next: 'Check that the TLS API port is the api-ssl service and that its certificate is valid today.',
  },
  auth_failed: {
    words: 'The router refused the saved credentials.',
    next: 'Check the username and password, and that this user may use the API from the poller.',
  },
  protocol_error: {
    words: 'Something answered, but not as a RouterOS API service.',
    next: 'Check that the port is the API service and not WinBox, SSH or the web interface.',
  },
  unknown: {
    words: 'The test failed in a way TOD has no name for.',
    next: 'Read the message from the test, then test again.',
  },
  probe_unavailable: {
    words: 'The test did not run because the poller did not answer TOD.',
    next: 'This says nothing about the router. Check that the poller is running, then test again.',
  },
}

/** How far a connection test got, in words. */
export const CONNECTION_STAGES: Record<string, string> = {
  tcp: 'connecting',
  tls: 'TLS handshake',
  login: 'login',
  query: 'first query',
  done: 'finished',
}
