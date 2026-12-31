import type { NotificationChannel } from '@/lib/alertsApi'

export const CHANNEL_KIND: Record<NotificationChannel['channel_type'], string> = { email: 'Email', webhook: 'Webhook', slack: 'Slack' }

/** Where a channel sends. A web address shows its host only: the rest of it is a secret. */
export function sendsTo(channel: NotificationChannel) {
  if (channel.channel_type === 'email') return channel.to_address ?? 'no address'
  const url = channel.channel_type === 'slack' ? channel.slack_webhook_url : channel.webhook_url
  return url?.match(/^https?:\/\/([^/@]*@)?([^/?#]+)/)?.[2] ?? 'no address'
}
