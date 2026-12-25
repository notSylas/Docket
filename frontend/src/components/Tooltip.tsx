import { useEffect, useRef } from 'react';

/** One tooltip that travels between the controls that carry `data-tip`. */
export function Tooltip() {
  const tip = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const show = (e: Event) => {
      const el = tip.current!, on = (e.target as Element).closest?.<HTMLElement>('[data-tip]');
      if (!on) return el.classList.remove('shown');
      el.textContent = on.dataset.tip!;
      const r = on.getBoundingClientRect(), half = el.offsetWidth / 2;
      el.style.left = `${Math.min(innerWidth - half - 8, Math.max(half + 8, r.left + r.width / 2))}px`;
      el.style.top = `${r.top > innerHeight / 2 ? r.top - el.offsetHeight - 8 : r.bottom + 8}px`;
      el.classList.add('shown');
    };
    const hide = () => tip.current?.classList.remove('shown');
    document.addEventListener('pointerover', show);
    document.addEventListener('focusin', show);
    document.addEventListener('pointerdown', hide);
    document.addEventListener('focusout', hide);
    return () => {
      document.removeEventListener('pointerover', show);
      document.removeEventListener('focusin', show);
      document.removeEventListener('pointerdown', hide);
      document.removeEventListener('focusout', hide);
    };
  }, []);
  return <div ref={tip} className="tip" role="presentation" />;
}
