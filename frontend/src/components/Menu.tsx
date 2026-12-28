import { useEffect, useRef, useState, type ReactNode } from 'react';

/** A button and the short list of choices it opens. Escape, a choice or leaving it closes it. */
export function Menu({ label, className, button, up, panel, children }: { label: string; className: string; button: ReactNode; up?: boolean; panel?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { if (open) box.current?.querySelector<HTMLButtonElement>('[role=group] button:not(:disabled)')?.focus(); }, [open]);
  const close = () => { setOpen(false); box.current?.querySelector('button')?.focus(); };
  return (
    <div className="menu-at" ref={box}
      onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOpen(false); }}
      onKeyDown={e => { if (open && e.key === 'Escape') { e.stopPropagation(); close(); } }}>
      <button type="button" className={className} aria-label={label} aria-expanded={open} onClick={() => setOpen(o => !o)}>{button}</button>
      {open && <div className={`${panel ?? 'menu'}${up ? ' up' : ''}`} role="group" aria-label={label} onMouseDown={e => e.preventDefault()} onClick={() => setOpen(false)}>{children}</div>}
    </div>
  );
}
