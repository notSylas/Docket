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

/** What Gmail can be asked, each one a request the service answers from mail by quoting it: what needs attention, the
 *  dates stated, what a sender asks, a thread in order. An entry ending in a space is finished by the person. Nothing here
 *  writes, sends or sorts: access is read only, and attachment files are not downloaded. */
export const GMAIL_EXAMPLES = [
  'What emails need my attention?',
  'What deadlines are in my email?',
  'What are they asking me for in the email about ',
  'Show me the whole email thread about ',
];

/** The words by which the service recognises that a request is about mail (`about_mail` in the daemon). Choosing Gmail in
 *  the message box cannot direct a request there, so the box says so when none of them is present. */
export const mentionsMail = (text: string) => /\b(?:e-?mails?|inbox|mail|mailbox|sender)\b/i.test(text);
