// The waves on the ask line. They are drawn only from a measured level: with silence the line is flat and still, so a
// microphone that hears nothing never looks like it hears something.
import { useEffect, useRef } from 'react';
import { levels } from '../state/levels.ts';
import { amplitude } from '../state/voice.ts';

export function Waves({ source }: { source: 'in' | 'out' }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const el = canvas.current!, g = el.getContext('2d')!;
    let frame = 0, phase = 0, rise = 0, last = performance.now(), drawn = '';
    const draw = (now: number) => {
      frame = requestAnimationFrame(draw);
      const step = Math.min(now - last, 100) / (1000 / 60);
      last = now;
      const loud = amplitude(levels[source]);
      rise += (loud - rise) * Math.min(1, 0.3 * step);
      if (rise < 0.005) rise = 0;
      if (rise > 0) phase += 0.09 * step;
      const ratio = window.devicePixelRatio || 1, w = el.clientWidth, h = el.clientHeight;
      const key = `${w}x${h}@${ratio}:${rise === 0 ? 'still' : now}`;
      if (key === drawn) return;
      drawn = key;
      if (el.width !== Math.round(w * ratio)) { el.width = Math.round(w * ratio); el.height = Math.round(h * ratio); }
      g.setTransform(ratio, 0, 0, ratio, 0, 0);
      g.clearRect(0, 0, w, h);
      for (let n = 0; n < 3; n++) {
        g.beginPath();
        for (let x = 0; x <= w; x += 3) g.lineTo(x, h / 2 + Math.sin(Math.PI * x / w) ** 2 * rise * (h / 2 - 2) * (1 - n * 0.3) * Math.sin(x / (15 + n * 5) - phase * (2 + n * 0.4) + n));
        g.strokeStyle = n ? '#d8cdbc66' : '#ede7da';
        g.lineWidth = n ? 1 : 1.8;
        g.stroke();
      }
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [source]);
  return <canvas className="waves" ref={canvas} aria-hidden="true" />;
}
