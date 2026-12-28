import type { ReactNode } from 'react';
import { isAmount } from '../state/calc.ts';
import { blocks, spans } from './markdown.ts';

/** An answer. `quote` is the words of it that were found in a source: they are underlined, and the thread starts there.
 *  Source names in brackets are set quietly; nothing is removed or reworded. */
export function Answer({ text, arriving, failed, quote }: { text: string; arriving: boolean; failed?: boolean; quote?: string }) {
  let marked = false;
  const words = (piece: string): ReactNode => piece.split(/(\[[^\]\n]+\])/).map((part, i) => {
    if (i % 2) return <span className="src" key={i}>{part}</span>;
    // Not inside a longer number: "30" is not the end of "130".
    const at = !marked && quote ? part.search(new RegExp(`(?<![\\p{N}]|\\p{N}[,.])${quote.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?![,.]?\\p{N})`, 'u')) : -1;
    if (at < 0) return part;
    marked = true;
    return <span key={i}>{part.slice(0, at)}<span className="fig">{quote}</span>{part.slice(at + quote!.length)}</span>;
  });
  const line = (text: string) => spans(text).map((s, i) => {
    const Mark = s.mark;
    return Mark ? <Mark key={i}>{words(s.text)}</Mark> : <span key={i}>{words(s.text)}</span>;
  });
  return (
    <div className={`answer${failed ? ' failed' : ''}${arriving ? ' arriving' : ''}`}>
      {blocks(text).map((b, i) => {
        switch (b.kind) {
          case 'text': return <p key={i}>{line(b.text)}</p>;
          case 'heading': return <h4 key={i}>{line(b.text)}</h4>;
          case 'quote': return <blockquote key={i}>{line(b.text)}</blockquote>;
          case 'code': return <pre key={i}>{b.text}</pre>;
          case 'list': return b.start === null
            ? <ul key={i}>{b.items.map((t, n) => <li key={n}>{line(t)}</li>)}</ul>
            : <ol key={i} start={b.start}>{b.items.map((t, n) => <li key={n}>{line(t)}</li>)}</ol>;
          case 'table': {
            const amounts = b.head.map((_, n) => b.rows.some(r => r[n]) && b.rows.every(r => !r[n] || isAmount(r[n])));
            const at = (n: number) => (amounts[n] ? 'num' : undefined);
            return (
              <div key={i} className="tablewrap" tabIndex={0} role="region" aria-label="Table"><table className="data">
                <thead><tr>{b.head.map((c, n) => <th key={n} scope="col" className={at(n)}>{line(c)}</th>)}</tr></thead>
                <tbody>{b.rows.map((r, n) => <tr key={n}>{r.map((c, m) => <td key={m} className={at(m)}>{line(c)}</td>)}</tr>)}</tbody>
              </table></div>
            );
          }
        }
      })}
    </div>
  );
}
