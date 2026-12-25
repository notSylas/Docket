import { useState } from 'react';
import { bridge } from '../ipc/bridge.ts';

// The service refuses a second confirmation straight after one closes, so the buttons wait that long.
const PAUSE = 2100;

/** Asks the native side to open its confirmation and reports what happened there. It cannot decide anything. */
export function useConfirmation(after: () => void) {
  const [open, setOpen] = useState<string | null>(null);
  const [note, setNote] = useState<{ id: string; text: string; n: number } | null>(null);
  const tell = (id: string, text: string) => setNote(last => ({ id, text, n: (last?.n ?? 0) + 1 }));
  const review = async (id: string) => {
    if (open) return;
    setOpen(id);
    try {
      const { decision } = await bridge.reviewAction(id);
      tell(id, decision === 'approve' ? 'Approved.' : decision === 'reject' ? 'Rejected.' : 'Nothing was decided.');
    } catch (e) {
      tell(id, String(e));
    } finally {
      window.setTimeout(() => setOpen(null), PAUSE);
      after();
    }
  };
  const reject = async (id: string) => {
    try { await bridge.rejectAction(id); tell(id, 'Rejected. Nothing was changed.'); } catch (e) { tell(id, String(e)); }
    after();
  };
  const confirm = async (id: string) => {
    if (open) return;
    setOpen(id);
    try {
      const { decision, message } = await bridge.reviewProposal(id);
      tell(id, decision === 'none' ? 'Nothing was decided.' : message ?? 'Done.');
    } catch (e) {
      tell(id, String(e));
    } finally {
      window.setTimeout(() => setOpen(null), PAUSE);
      after();
    }
  };
  const discard = async (id: string) => {
    try { await bridge.discardProposal(id); tell(id, 'Rejected. Nothing was saved.'); } catch (e) { tell(id, String(e)); }
    after();
  };
  return { open, note, review, reject, confirm, discard };
}
export type Confirmation = ReturnType<typeof useConfirmation>;
