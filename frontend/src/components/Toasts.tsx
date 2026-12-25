// Short messages that appear wherever the person is. Hovering or tabbing to one keeps it.
import { useCallback, useEffect, useRef, useState } from 'react';
import { CloseIcon } from './icons.tsx';

export interface Toast { id: string; text: string; ms: number; action?: { label: string; run: () => void }; onExpire?: () => void }

export function useToasts() {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const show = useCallback((t: Toast) => setToasts(all => [...all.filter(x => x.id !== t.id), t]), []);
  const drop = useCallback((id: string) => setToasts(all => all.filter(x => x.id !== id)), []);
  return { toasts, show, drop };
}

function One({ toast, drop }: { toast: Toast; drop: (id: string) => void }) {
  const [held, setHeld] = useState(false);
  const latest = useRef(toast);
  latest.current = toast;
  useEffect(() => {
    if (held || !toast.ms) return;
    const timer = window.setTimeout(() => { drop(toast.id); latest.current.onExpire?.(); }, toast.ms);
    return () => clearTimeout(timer);
  }, [held, toast.id, toast.ms, drop]);
  return (
    <div className="toastline" onPointerEnter={() => setHeld(true)} onPointerLeave={() => setHeld(false)} onFocus={() => setHeld(true)} onBlur={() => setHeld(false)}>
      <span>{toast.text}</span>
      {toast.action && <button onClick={() => { drop(toast.id); toast.action!.run(); }}>{toast.action.label}</button>}
      <button aria-label="Dismiss" className="x" onClick={() => { drop(toast.id); toast.onExpire?.(); }}><CloseIcon /></button>
    </div>
  );
}

export function Toasts({ toasts, drop }: { toasts: Toast[]; drop: (id: string) => void }) {
  return <div className="toasts" role="status">{toasts.map(t => <One key={t.id} toast={t} drop={drop} />)}</div>;
}
