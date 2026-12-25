// The running import. The service keeps it going; the window keeps watching whichever page is open.
import { useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { ImportStatus } from '../ipc/contract.ts';

export const ENDED = ['succeeded', 'partial', 'failed', 'cancelled'];
export const ENDINGS: Record<string, string> = { succeeded: 'Documents added.', partial: 'Some files were not added.', failed: 'Nothing was added.', cancelled: 'Stopped adding documents.' };

export function useImport(onEnd: (status: ImportStatus) => void, onDropFailed: (message: string) => void) {
  const [dragging, setDragging] = useState(false);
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

  const follow = (started: { import_id?: string }) => {
    if (!started.import_id) return;
    sessionStorage.setItem('docket.import', started.import_id);
    setProgress(null);
    setId(started.import_id);
  };
  const add = async (folder = false) => {
    setChoosing(true);
    setProblem('');
    try { follow(await (folder ? bridge.importFolder() : bridge.importChoose())); } catch (e) { setProblem(String(e)); }
    setChoosing(false);
  };
  // Files and folders dragged onto the window are added by the window program, which says how it went.
  useEffect(() => {
    bridge.watchDrops(e => {
      setDragging(e.event === 'over');
      if (e.event === 'started') { setProblem(''); follow(e.import); }
      if (e.event === 'failed') { setProblem(e.message); onDropFailed(e.message); }
    }).catch(e => setProblem(String(e)));
  }, []);
  const stop = () => { if (id) bridge.importCancel(id).catch(e => setProblem(String(e))); };
  const dismiss = () => { setId(null); setProgress(null); };
  const running = id !== null && !(progress && ENDED.includes(progress.state));
  return { id, progress, choosing, running, dragging, problem, setProblem, add, stop, dismiss };
}
export type Import = ReturnType<typeof useImport>;
