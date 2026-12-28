import { isAmount, type Part } from '../state/calc.ts';

const Source = ({ src }: { src: string }) => (src ? <span className="src">{src}</span> : null);

/** A table calculation: what went in, as a table, then what came out, as the service worded it. */
export function Calculation({ parts }: { parts: Part[] }) {
  return (
    <div className="calc">
      {parts.map((p, i) => {
        switch (p.kind) {
          case 'table': {
            const amounts = p.head.map((_, c) => p.rows.every(r => isAmount(r.cells[c] ?? '') || /^empty /.test(r.cells[c] ?? '')) && p.rows.some(r => isAmount(r.cells[c] ?? '')));
            // One source for every row is said once under the table rather than on each line.
            const shared = p.rows.every(r => r.src === p.rows[0].src) ? p.rows[0].src : '';
            const sourced = !shared && p.rows.some(r => r.src);
            return (
              <div key={i} className="tablewrap" tabIndex={0} role="region" aria-label={p.caption || 'Values used'}>
                <table className="data">
                  {p.caption && <caption>{p.caption}</caption>}
                  <thead><tr>{p.head.map((h, c) => <th key={c} scope="col" className={amounts[c] ? 'num' : undefined}>{h}</th>)}{sourced && <th scope="col">Source</th>}</tr></thead>
                  <tbody>{p.rows.map((r, n) => (
                    <tr key={n}>{p.head.map((_, c) => <td key={c} className={amounts[c] ? 'num' : undefined}>{r.cells[c]}</td>)}{sourced && <td><Source src={r.src} /></td>}</tr>
                  ))}</tbody>
                </table>
                {shared && <p className="note">Source <Source src={shared} /></p>}
              </div>
            );
          }
          case 'result': return <dl key={i} className="result"><dt>{p.label}</dt><dd className={isAmount(p.value) ? 'num' : undefined}>{p.value}</dd><Source src={p.src} /></dl>;
          case 'line': return <p key={i}>{p.text} <Source src={p.src} /></p>;
          case 'note': return <p key={i} className="note">{p.text} <Source src={p.src} /></p>;
        }
      })}
    </div>
  );
}
