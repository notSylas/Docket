import { useState } from 'react';
import { bridge } from '../ipc/bridge.ts';

/** Asks the native side to open its confirmation and reports what happened there. It cannot decide anything. */
export function useConfirmation(after: () => void) {
  const [open, setOpen] = useState<string | null>(null);
  const [note, setNote] = useState<{ id: string; text: string } | null>(null);
  const review = async (id: string) => {
    if (open) return;
    setOpen(id);
    setNote(null);
    try {
      const { decision } = await bridge.reviewAction(id);
      setNote({ id, text: decision === 'approve' ? 'Approved in the confirmation window.' : decision === 'reject' ? 'Rejected.' : 'Nothing was decided.' });
    } catch (e) {
      setNote({ id, text: String(e) });
    } finally {
      setOpen(null);
      after();
    }
  };
  const reject = async (id: string) => {
    try { await bridge.rejectAction(id); } catch (e) { setNote({ id, text: String(e) }); }
    after();
  };
  const confirm = async (id: string) => {
    if (open) return;
    setOpen(id);
    setNote(null);
    try {
      const { decision, message } = await bridge.reviewProposal(id);
      setNote({ id, text: decision === 'none' ? 'Nothing was decided.' : message ?? 'Done.' });
    } catch (e) {
      setNote({ id, text: String(e) });
    } finally {
      setOpen(null);
      after();
    }
  };
  const discard = async (id: string) => {
    try { await bridge.discardProposal(id); setNote({ id, text: 'Discarded.' }); } catch (e) { setNote({ id, text: String(e) }); }
    after();
  };
  return { open, note, review, reject, confirm, discard };
}
export type Confirmation = ReturnType<typeof useConfirmation>;
