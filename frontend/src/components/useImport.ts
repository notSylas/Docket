// The running import. The service keeps it going; the window keeps watching whichever page is open.
import { useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { ImportStatus } from '../ipc/contract.ts';

export const ENDED = ['succeeded', 'partial', 'failed', 'cancelled'];
export const ENDINGS: Record<string, string> = { succeeded: 'Documents added.', partial: 'Some files were not added.', failed: 'Nothing was added.', cancelled: 'Stopped adding documents.' };

export function useImport(onEnd: (status: ImportStatus) => void) {
  const [id, setId] = useState(() => sessionStorage.getItem('docket.import'));
  const [progress, setProgress] = useState<ImportStatus | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [problem, setProblem] = useState('');

  useEffect(() => {
    if (!id) return;
    let timer = 0, live = true;
    const poll = async () => {
      try {
        const next = await bridge.importStatus(id);
        if (!live) return;
        setProgress(next);
        if (ENDED.includes(next.state)) { sessionStorage.removeItem('docket.import'); onEnd(next); return; }
        timer = window.setTimeout(poll, 700);
      } catch (e) {
        if (!live) return;
        sessionStorage.removeItem('docket.import');
        setId(null);
        setProblem(String(e));
      }
    };
    poll();
    return () => { live = false; clearTimeout(timer); };
  }, [id]);

  const add = async () => {
    setChoosing(true);
    setProblem('');
    try {
      const started = await bridge.importChoose();
      if (started.import_id) {
        sessionStorage.setItem('docket.import', started.import_id);
        setProgress(null);
        setId(started.import_id);
      }
    } catch (e) { setProblem(String(e)); }
    setChoosing(false);
  };
  const stop = () => { if (id) bridge.importCancel(id).catch(e => setProblem(String(e))); };
  const dismiss = () => { setId(null); setProgress(null); };
  const running = id !== null && !(progress && ENDED.includes(progress.state));
  return { id, progress, choosing, running, problem, setProblem, add, stop, dismiss };
}
export type Import = ReturnType<typeof useImport>;
