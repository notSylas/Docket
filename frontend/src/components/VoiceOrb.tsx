// The approved orb: the same two SVG ribbons, CSS layers and canvas waveform. No shaders.
import { useEffect, useRef } from 'react';
import { levels } from '../state/levels.ts';
import type { OrbState } from '../state/store.ts';
import { amplitude } from '../state/voice.ts';

// How lively the orb is at rest in each state. While listening, hearing or speaking the rest comes from the measured level,
// so a silent microphone leaves it still.
const ENERGY: Record<OrbState, number> = { idle: 0.06, listening: 0.08, hearing: 0.16, transcribing: 0.2, thinking: 0.22, speaking: 0.1, interrupted: 0, error: 0, unavailable: 0 };
const AUDIBLE: OrbState[] = ['listening', 'hearing', 'speaking'];

export function VoiceOrb({ mode, reduced, suspended, low, onSlow }: { mode: OrbState; reduced: boolean; suspended: boolean; low: boolean; onSlow: () => void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const live = useRef({ mode, reduced, low, onSlow });
  live.current = { mode, reduced, low, onSlow };

  useEffect(() => {
    if (suspended) return;
    const el = canvas.current!, g = el.getContext('2d')!;
    let t = 0, energy = ENERGY[live.current.mode], frame = 0, last = performance.now(), slow = 0, still = '';
    const draw = (now: number) => {
      frame = requestAnimationFrame(draw);
      const { mode, reduced, low } = live.current;
      // Standby and low quality are drawn less often; an active state gets every frame.
      const interval = low ? 1000 / 30 : mode === 'idle' ? 1000 / 30 : 0;
      const gap = now - last;
      if (gap < interval - 2) return;
      last = now;
      if (!low && interval === 0) {
        slow = gap > 34 && gap < 500 ? slow + 1 : Math.max(0, slow - 1);
        if (slow > 45) live.current.onSlow();
      }
      const w = el.clientWidth, h = el.clientHeight, d = Math.min(devicePixelRatio || 1, 2);
      const key = `${mode}:${w}x${h}`;
      // Nothing changes when motion is reduced, so draw once per state and size.
      if (reduced && key === still) return;
      still = key;
      if (el.width !== Math.round(w * d) || el.height !== Math.round(h * d)) { el.width = Math.round(w * d); el.height = Math.round(h * d); }
      g.setTransform(d, 0, 0, d, 0, 0);
      g.clearRect(0, 0, w, h);
      const step = Math.min(gap, 100) / (1000 / 60);
      if (!reduced) t += 0.015 * step;
      const loud = AUDIBLE.includes(mode) ? amplitude(mode === 'speaking' ? levels.out : levels.in) : 0;
      const target = ENERGY[mode] + loud * 0.9;
      energy = reduced ? ENERGY[mode] : energy + (target - energy) * Math.min(1, (AUDIBLE.includes(mode) ? 0.3 : 0.08) * step);
      // The orb and the composer's rim both follow this.
      const amp = String(reduced ? 0 : Math.round(loud * 20) / 20), app = el.closest<HTMLElement>('#app');
      if (app && app.style.getPropertyValue('--amp') !== amp) app.style.setProperty('--amp', amp);
      const color = getComputedStyle(el).getPropertyValue('--glow').trim(), x = w / 2, y = h / 2, R = Math.min(h * 0.39, 120);
      for (let k = 0; k < 2; k++) {
        g.beginPath();
        g.arc(x, y, R + 19 + k * 25 + (reduced ? 0 : Math.sin(t * 1.3 + k) * energy * 5), 0, Math.PI * 2);
        g.strokeStyle = `rgba(${color},${0.1 - k * 0.035 + energy * 0.09})`;
        g.lineWidth = 0.8;
        g.stroke();
      }
      const max = Math.min(w * 0.46, 290), from = R + 16;
      if (max < from) return;
      g.lineWidth = 1.5;
      g.lineCap = 'round';
      for (const side of [-1, 1]) for (let j = 0; j < 22; j++) {
        const f = j / 21, dist = from + (max - from) * f, level = (1 - f) ** 1.5;
        const height = 2 + energy * 34 * level * (0.18 + 0.82 * Math.abs(Math.sin(t * 5 + j * 0.63)));
        g.beginPath();
        g.moveTo(x + side * dist, y - height / 2);
        g.lineTo(x + side * dist, y + height / 2);
        g.strokeStyle = `rgba(${color},${(0.16 + energy * 0.55) * level + 0.05})`;
        g.stroke();
      }
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [suspended]);

  return (
    <div className="orb-stage">
      <canvas ref={canvas} aria-hidden="true" />
      <div className="orb" aria-hidden="true">
        <svg className="ribbon" viewBox="0 0 240 240">
          <defs>
            <linearGradient id="r1" x1="0" y1="0" x2=".8" y2="1"><stop stopColor="#b5d1ff" stopOpacity=".2" /><stop offset=".53" stopColor="#e0ebff" stopOpacity=".75" /><stop offset="1" stopColor="#778aa9" stopOpacity=".08" /></linearGradient>
            <linearGradient id="r2" x1="0" y1="1" x2="1" y2="0"><stop stopColor="#8baad9" stopOpacity=".1" /><stop offset=".5" stopColor="#faf5e7" stopOpacity=".85" /><stop offset="1" stopColor="#d3e6ff" stopOpacity=".15" /></linearGradient>
          </defs>
          <path d="M-10 112 C55 34 86 170 142 112 S205 57 250 108 L250 172 C180 99 149 203 92 159 S25 94 -10 163Z" fill="url(#r1)" stroke="#b2c9ef" strokeOpacity=".45" strokeWidth=".7" />
          <path d="M-10 135 C61 195 92 44 158 108 S205 185 250 132 L250 175 C184 219 145 101 99 160 S23 209 -10 169Z" fill="url(#r2)" stroke="#e9edf4" strokeOpacity=".55" strokeWidth=".7" />
        </svg>
        <svg className="ribbon second" viewBox="0 0 240 240"><path d="M-10 119 C70 10 108 200 176 100 S217 65 250 110 L250 139 C175 76 149 215 72 160 S22 95 -10 153Z" fill="url(#r1)" stroke="#d2e1ff" strokeOpacity=".35" /></svg>
      </div>
    </div>
  );
}
