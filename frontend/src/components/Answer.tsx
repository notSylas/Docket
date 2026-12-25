import { useEffect, useState, type ReactNode } from 'react';
import { blocks, spans } from './markdown.ts';

const STEP = 40, MOST = 60; // a long answer does not take longer than this to appear

/** An answer; when it has just arrived its words fade in, and afterwards it is plain text again. */
export function Answer({ text, arriving, failed }: { text: string; arriving: boolean; failed?: boolean }) {
  const [fading, setFading] = useState(arriving);
  useEffect(() => {
    if (!fading) return;
    const timer = window.setTimeout(() => setFading(false), MOST * STEP + 500);
    return () => clearTimeout(timer);
  }, [fading]);
  let count = 0;
  // Words are wrapped only while they fade in.
  const words = (text: string): ReactNode => !fading ? text : text.split(/(\s+)/).map((part, i) => (i % 2 || !part ? part : <span className="word" key={i} style={{ animationDelay: `${Math.min(count++ / 2, MOST) * STEP}ms` }}>{part}</span>));
  const line = (text: string) => spans(text).map((s, i) => {
    const Mark = s.mark;
    return Mark ? <Mark key={i}>{words(s.text)}</Mark> : <span key={i}>{words(s.text)}</span>;
  });
  return (
    <div className={failed ? 'answer failed' : 'answer'} aria-live="polite">
      {blocks(text).map((b, i) => {
        switch (b.kind) {
          case 'text': return <p key={i}>{line(b.text)}</p>;
          case 'heading': return <h4 key={i}>{line(b.text)}</h4>;
          case 'quote': return <blockquote key={i}>{line(b.text)}</blockquote>;
          case 'code': return <pre key={i}>{b.text}</pre>;
          case 'list': return b.start === null
            ? <ul key={i}>{b.items.map((t, n) => <li key={n}>{line(t)}</li>)}</ul>
            : <ol key={i} start={b.start}>{b.items.map((t, n) => <li key={n}>{line(t)}</li>)}</ol>;
          case 'table': return (
            <div key={i} className="tablewrap"><table>
              <thead><tr>{b.head.map((c, n) => <th key={n}>{line(c)}</th>)}</tr></thead>
              <tbody>{b.rows.map((r, n) => <tr key={n}>{r.map((c, m) => <td key={m}>{line(c)}</td>)}</tr>)}</tbody>
            </table></div>
          );
        }
      })}
    </div>
  );
}
