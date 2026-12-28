import { UNVERIFIED_LABEL } from '../state/desk.ts';
import { unverified } from '../state/calc.ts';
import { Answer } from './Answer.tsx';

/** A calculation the checks did not pass: boxed and named as such, with the files' own sentences apart from it. */
export function Unverified({ text, arriving }: { text: string; arriving: boolean }) {
  const { draft, sources } = unverified(text, UNVERIFIED_LABEL);
  return (
    <>
      <section className="unverified" aria-label={UNVERIFIED_LABEL}>
        <h4>The AI’s working. Not checked.</h4>
        <Answer text={draft} arriving={arriving} />
      </section>
      {sources.length > 0 && (
        <div className="tablewrap" tabIndex={0} role="region" aria-label="From the files">
          <table className="data">
            <caption>From the files</caption>
            <thead><tr><th scope="col">Document</th><th scope="col">What it says</th></tr></thead>
            <tbody>{sources.map((s, i) => <tr key={i}><td>{s.file}</td><td>{s.says} <span className="src">{s.src}</span></td></tr>)}</tbody>
          </table>
        </div>
      )}
    </>
  );
}
