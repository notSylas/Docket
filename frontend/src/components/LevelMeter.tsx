import { useEffect, useRef } from 'react';
import { levels } from '../state/levels.ts';
import { amplitude } from '../state/voice.ts';

/** A meter drawn from measured levels. With nothing measured it is empty: it never moves by itself. */
export function LevelMeter({ source, label }: { source: 'in' | 'out'; label: string }) {
  const bar = useRef<HTMLDivElement>(null);
  const text = useRef<HTMLSpanElement>(null);
  const track = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let frame = 0, shown = -1;
    const draw = () => {
      frame = requestAnimationFrame(draw);
      const db = levels[source], width = Math.round(amplitude(db) * 100);
      if (width === shown) return;
      shown = width;
      bar.current!.style.width = `${width}%`;
      text.current!.textContent = db === undefined ? 'no sound' : width < 15 ? 'quiet' : 'hearing you';
      track.current!.setAttribute('aria-valuenow', String(width));
    };
    draw();
    return () => cancelAnimationFrame(frame);
  }, [source]);
  return (
    <div className="level">
      <div className="row small"><span>{label}</span><span ref={text} /></div>
      <div className="bartrack" ref={track} role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={0}><div ref={bar} className="fill" /></div>
    </div>
  );
}
