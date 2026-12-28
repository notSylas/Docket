import { useCallback, useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { MailStatus } from '../ipc/contract.ts';
import { gmailState } from '../state/connections.ts';

const POLL_MS = 1500;

/** The Gmail connection as the service holds it, shared by the Plugins page and the message box. `look` changes when it
 *  is worth reading again. */
export function useMail(ready: boolean, look: unknown) {
  const [status, setStatus] = useState<MailStatus | null>(null);
  const [unread, setUnread] = useState('');
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => bridge.mail().then(
    s => { setStatus(s); setUnread(''); },
    e => setUnread(String(e)),
  ), []);
  useEffect(() => { if (ready) void load(); }, [ready, look, load]);
  const state = gmailState(status, unread);
  // Anything that changes without the window doing something: a sign-in in the browser, a restore, its later attempts.
  const waiting = state === 'connecting' || state === 'restoring' || (state === 'error' && !!status?.gmail_connection?.remembered);
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => clearInterval(timer);
  }, [waiting, load]);
  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setProblem('');
    try { await work(); } catch (e) { setProblem(String(e)); }
    await load();
    setBusy(false);
  };
  return {
    state, unread, problem, busy, load, gmail: status?.gmail_connection,
    connect: () => run(() => bridge.connectGmail()),
    cancel: () => run(async () => setStatus(await bridge.cancelGmail())),
    disconnect: () => run(async () => setStatus(await bridge.disconnectGmail())),
  };
}
export type Mail = ReturnType<typeof useMail>;
