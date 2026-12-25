// The light along the bottom of the window. It drifts slowly at rest and rises only with a measured level, so a silent
// microphone never looks like it is hearing something.
import { useEffect, useRef } from 'react';
import { levels } from '../state/levels.ts';
import type { OrbState } from '../state/store.ts';
import { amplitude } from '../state/voice.ts';

const REST: Record<OrbState, number> = { idle: 0.2, listening: 0.22, hearing: 0.22, transcribing: 0.32, thinking: 0.32, speaking: 0.22, interrupted: 0.14, error: 0.14, unavailable: 0.1, connecting: 0.14, starting: 0.24 };
const AUDIBLE: OrbState[] = ['listening', 'hearing', 'speaking'];
const BUSY: OrbState[] = ['transcribing', 'thinking', 'connecting', 'starting'];
const BANDS = ['#2563eb', '#7c3aed', '#db2777', '#0891b2'];

export function Aurora({ mode, reduced, suspended, low, onSlow }: { mode: OrbState; reduced: boolean; suspended: boolean; low: boolean; onSlow: () => void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const live = useRef({ mode, reduced, low, onSlow });
  live.current = { mode, reduced, low, onSlow };

  useEffect(() => {
    if (suspended) return;
    const started = performance.now();
    const el = canvas.current!, g = el.getContext('2d')!;
    let t = 0, rise = REST[live.current.mode], frame = 0, last = performance.now(), slow = 0, still = '';
    const draw = (now: number) => {
      // Idle for a while, the light holds still: it costs power and says nothing new.
      if (live.current.mode === 'idle' && now - started > 20000) return;
      frame = requestAnimationFrame(draw);
      const { mode, reduced, low } = live.current;
      const audible = AUDIBLE.includes(mode), interval = low || mode === 'idle' ? 1000 / 30 : 0, gap = now - last;
      if (gap < interval - 2) return;
      last = now;
      if (!low && interval === 0) {
        slow = gap > 34 && gap < 500 ? slow + 1 : Math.max(0, slow - 1);
        if (slow > 45) live.current.onSlow();
      }
      // Drawn small and blurred by the style sheet: the shapes are soft, so detail would be wasted.
      const w = Math.round(el.clientWidth / 3), h = Math.round(el.clientHeight / 3), key = `${mode}:${w}x${h}`;
      // Nothing changes when motion is reduced, so draw once per state and size.
      if (reduced && key === still) return;
      still = key;
      const step = Math.min(gap, 100) / (1000 / 60);
      if (!reduced) t += (BUSY.includes(mode) ? 0.04 : 0.012) * step;
      const loud = audible ? amplitude(mode === 'speaking' ? levels.out : levels.in) : 0;
      rise = reduced ? REST[mode] : rise + (REST[mode] + loud * 0.75 - rise) * Math.min(1, (audible ? 0.25 : 0.06) * step);
      // The rim of the text box follows the same level.
      const amp = String(reduced ? 0 : Math.round(loud * 20) / 20), app = el.closest<HTMLElement>('#app');
      if (app && app.style.getPropertyValue('--amp') !== amp) app.style.setProperty('--amp', amp);
      if (el.width !== w || el.height !== h) { el.width = w; el.height = h; }
      g.clearRect(0, 0, w, h);
      g.globalCompositeOperation = 'screen'; // the colours mix instead of the last band covering the rest
      BANDS.forEach((color, i) => {
        g.beginPath();
        g.moveTo(0, h);
        for (let x = 0; x <= w + 8; x += 8) {
          const arch = Math.sin(Math.PI * Math.min(x / w, 1)), wave = 0.52 + 0.28 * Math.sin(x / (47 + i * 17) + t * (1.1 + i * 0.35) + i * 2);
          g.lineTo(x, h - 6 - arch * rise * h * wave);
        }
        g.lineTo(w, h);
        g.fillStyle = `${color}99`;
        g.fill();
      });
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [suspended, mode === 'idle', reduced, low]);

  return <canvas className="aurora" ref={canvas} aria-hidden="true" />;
}
