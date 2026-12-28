import { UNVERIFIED_LABEL } from '../state/desk.ts';
import { unverified } from '../state/calc.ts';
import { Answer } from './Answer.tsx';

/** A calculation the checks did not pass: the model's words, plainly marked as unchecked, and the files' own sentences
 *  apart from them. Nothing here is highlighted or tied to a page by the thread. */
export function Unverified({ text, arriving, files, shown, onShow }: { text: string; arriving: boolean; files: string[]; shown: string; onShow: (file: string) => void }) {
  const { draft, sources } = unverified(text, UNVERIFIED_LABEL);
  return (
    <div className="estimate">
      <Answer text={draft} arriving={arriving} />
      <p className="status">Kivon has not checked this. Compare it with what the files say before you use it.</p>
      {sources.length > 0 && (
        <>
          <h4>What it read</h4>
          <ul className="readrows">
            {sources.map((s, i) => (
              <li key={i} className={s.file === shown && i === sources.findIndex(x => x.file === shown) ? 'on' : undefined}>
                <span><strong>{s.file}</strong><small>{s.says}</small></span>
                {files.includes(s.file) && <button type="button" className="link" aria-label={`Show ${s.file}`} onClick={() => onShow(s.file)}>Show</button>}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
