// Which of the Gmail connection's states to show, from what the service reported and nothing else.
import type { GmailConnection, MailStatus } from '../ipc/contract.ts';

export type GmailState = 'checking' | 'unavailable' | 'not_set_up' | 'not_connected' | 'connecting' | 'connected' | 'error';

export function gmailState(status: MailStatus | null, failed: string): GmailState {
  const g: GmailConnection | undefined = status?.gmail_connection;
  if (!status) return failed ? 'unavailable' : 'checking';
  if (!g) return 'unavailable';
  if (g.connected) return 'connected';
  if (!g.configured) return 'not_set_up';
  if (g.connecting) return 'connecting';
  return g.error ? 'error' : 'not_connected';
}

export const GMAIL_LABEL: Record<GmailState, string> = {
  checking: 'Checking…', unavailable: 'Unavailable', not_set_up: 'Not set up', not_connected: 'Not connected',
  connecting: 'Waiting for sign-in', connected: 'Connected', error: 'Needs attention',
};
