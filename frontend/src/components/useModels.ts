import { useCallback, useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Models, Reasoning } from '../ipc/contract.ts';
import { modelTrouble } from '../state/model.ts';

/** The installed models as the service sees them now, read again often while something is wrong: a model downloaded or a
 *  server started in a terminal shows up by itself. */
export function useModels(ready: boolean) {
  const [state, setState] = useState<Models | null>(null);
  const [error, setError] = useState('');
  const [checking, setChecking] = useState(false);
  const refresh = useCallback(() => {
    setChecking(true);
    return bridge.models()
      .then(next => { setState(next); setError(''); }, e => setError(String(e)))
      .finally(() => setChecking(false));
  }, []);
  const trouble = ready ? modelTrouble(state) : null;
  const wrong = trouble !== null;
  useEffect(() => {
    if (!ready) return;
    void refresh();
    const again = () => { if (!document.hidden) void refresh(); };
    const timer = window.setInterval(again, wrong ? 5000 : 30000);
    window.addEventListener('focus', again);
    return () => { clearInterval(timer); window.removeEventListener('focus', again); };
  }, [ready, wrong, refresh]);
  /** Keeps a choice for the next start. Throws the reason if it could not be kept. */
  const save = useCallback(async (model: string, reasoning: Reasoning) => {
    const saved = await bridge.saveModel(model, reasoning);
    setState(s => s && { ...s, saved });
  }, []);
  return { state, error, checking, trouble, refresh, save };
}
export type ModelState = ReturnType<typeof useModels>;
