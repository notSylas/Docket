import { useEffect, useState } from 'react';

const STEP = 40, MOST = 60; // a long answer does not take longer than this to appear

/** An answer; when it has just arrived its words fade in, and afterwards it is plain text again. */
export function Answer({ text, arriving }: { text: string; arriving: boolean }) {
  const [fading, setFading] = useState(arriving);
  useEffect(() => {
    if (!fading) return;
    const timer = window.setTimeout(() => setFading(false), MOST * STEP + 500);
    return () => clearTimeout(timer);
  }, [fading]);
  return (
    <div className="answer" aria-live="polite">
      {fading ? text.split(/(\s+)/).map((part, i) => (i % 2 ? part : <span className="word" key={i} style={{ animationDelay: `${Math.min(i / 2, MOST) * STEP}ms` }}>{part}</span>)) : text}
    </div>
  );
}
