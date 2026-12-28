// The right-hand side of the desk: what an answer was taken from. A passage is highlighted only where `locate` found the
// answer's own words in it.
import { Fragment, useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Citation, Evidence, Passage } from '../ipc/contract.ts';
import { locate, threadFor, type Found } from '../state/desk.ts';
import { citationNames, type Turn } from '../state/store.ts';
import { present, tableRows } from './passage.ts';
import { isAmount } from '../state/calc.ts';
import { CopyButton } from './ConversationWorkspace.tsx';
import { Folder } from './Folder.tsx';

/** Text with the located sentences marked. */
export function Marked({ text, found }: { text: string; found: Found | null }) {
  if (!found) return <>{text}</>;
  let end = 0;
  return <>{found.spans.map(s => {
    const before = text.slice(end, s.from);
    end = s.to;
    return <Fragment key={s.from}>{before}<mark>{text.slice(s.from, s.to)}</mark></Fragment>;
  })}{text.slice(end)}</>;
}

/** One stored passage: rows of cells as a table, anything else as written. A row the answer was found in is marked. */
function Text({ text, found }: { text: string; found: Found | null }) {
  const rows = tableRows(text);
  if (!rows) return <p className="passage"><Marked text={text} found={found} /></p>;
  const [head, ...body] = rows;
  const amounts = head.cells.map((_, n) => body.every(r => !r.cells[n] || isAmount(r.cells[n])));
  const at = (n: number) => (amounts[n] ? 'num' : undefined);
  return (
    <div className="tablewrap" tabIndex={0} role="region" aria-label="Rows of the table"><table>
      <thead><tr>{head.cells.map((c, n) => <th key={n} scope="col" className={at(n)}>{c}</th>)}</tr></thead>
      <tbody>{body.map(r => {
        const hit = found?.spans.some(s => s.from < r.to && s.to > r.from);
        return <tr key={r.from}>{r.cells.map((c, n) => <td key={n} className={at(n)}>{hit && c ? <mark>{c}</mark> : c}</td>)}</tr>;
      })}</tbody>
    </table></div>
  );
}

/** Which source to show first: the first one that holds the answer's words. */
export const firstProof = (t: Pick<Turn, 'answer' | 'question' | 'citations'>) =>
  Math.max(0, t.citations.findIndex(c => c.excerpt && locate(t.answer, t.question, c.excerpt)));

function Page({ citation, name, turn, live, mark, onOpen, onFound }: { citation: Citation; name: string; turn: Turn; live: boolean; mark: boolean; onOpen?: () => void; onFound?: (quote: string) => void }) {
  const [evidence, setEvidence] = useState<Evidence | null>(null);
  const taskId = turn.taskId;
  useEffect(() => {
    setEvidence(null);
    if (!live || !taskId) return;
    let here = true;
    // The passage the answer was given with is already on screen; this adds its place in the file and what is around it.
    bridge.evidence(taskId, citation.chunk_id).then(e => here && setEvidence(e), () => {});
    return () => { here = false; };
  }, [taskId, citation.chunk_id, live]);
  const passage = evidence?.passage;
  // A source that can no longer be read is not shown from the stored copy.
  const gone = evidence && !passage && (evidence.message || evidence.status);
  const text = passage?.text ?? citation.excerpt ?? '';
  // The heading is already the title of the page. Words are looked for only in what is drawn below it, so that nothing
  // is underlined in the answer without its highlight being there.
  const parts = present(text, citation.source_display_name, [passage?.heading]).filter(p => !(p.heading && p.text === passage?.heading));
  const found = parts.map(p => (mark && !gone && !p.heading ? locate(turn.answer, turn.question, p.text) : null));
  // A thread only when one sentence on the whole page is marked.
  const marked = found.flatMap(f => (f ? f.spans.map(() => f.quote) : []));
  const quote = threadFor(turn, marked.length === 1 ? marked[0] : '');
  useEffect(() => { onFound?.(quote); }, [quote]);
  // The service words a location with the label and the file name in front, which are already on the page.
  const where = passage?.page_start ? `Page ${passage.page_start}` : passage?.location?.replace(/^Location:\s*/, '').replace(`${citation.source_display_name} > `, '');
  const around = [...(evidence?.context_before ?? []), ...(evidence?.context_after ?? [])];
  const context = (p: Passage) => <p key={p.chunk_id}>{p.text}</p>;
  const address = turn.grounding === 'web' ? /https?:\/\/\S+/.exec(citation.source_display_name)?.[0] : undefined;
  return (
    <div className="sheet">
    <div className="ftab"><Folder /><span>{name}</span></div>
    <article className="paper" aria-label={`Passage from ${name}`}>
      {passage?.heading && <h3>{passage.heading}</h3>}
      {where && <div className="from">{where}</div>}
      {gone ? <p role="alert">{evidence.message ?? 'The passage is no longer available.'}</p>
        : text ? parts.map((p, i) => (p.heading ? <h4 key={i}>{p.text}</h4> : <Text key={i} text={p.text} found={found[i]} />))
          : <p>The service returned no text for this source.</p>}
      {citation.note && <p className="warning">{citation.note}</p>}
      {!gone && around.length > 0 && <details><summary>Show the text around it</summary>{around.map(context)}</details>}
      <div className="paper-acts">
        {onOpen && <button type="button" onClick={onOpen}>Open the source</button>}
        {address && <CopyButton text={address} label="Copy address">Copy address</CopyButton>}
      </div>
    </article>
    </div>
  );
}

/** `pick` is which source is shown; `stack` shows them side by side in one column, for sources that disagree. */
export function Proof({ turn, pick, onPick, stack, mark, label, onEvidence, onFound }: {
  turn: Turn; pick: number; onPick: (i: number) => void; stack: boolean; mark: boolean; label: string;
  onEvidence: (taskId: string, chunkId: string, chunks: string[]) => void; onFound: (quote: string) => void;
}) {
  const names = citationNames(turn.citations);
  const web = turn.grounding === 'web';
  // Only an answer that was given carries the right to read its sources again.
  const live = !web && turn.status === 'answered' && !!turn.taskId;
  const page = (i: number, found?: (quote: string) => void) => (
    <Page key={`${turn.requestId}:${i}`} citation={turn.citations[i]} name={names[i]} turn={turn} live={live} mark={mark} onFound={found}
      onOpen={live ? () => onEvidence(turn.taskId!, turn.citations[i].chunk_id, turn.citations.map(c => c.chunk_id)) : undefined} />
  );
  const shown = Math.min(pick, turn.citations.length - 1);
  return (
    <>
      <h2 className={`proof-label${label === 'Source' && (stack || names.length === 1) ? ' sr-only' : ''}`}>{label}{!stack && names.length > 1 ? `: ${shown + 1} of ${names.length}` : ''}</h2>
      {!stack && names.length > 1 && (
        <div className="sources" role="group" aria-label="Sources">
          {names.map((name, i) => <button key={i} type="button" aria-pressed={i === shown} onClick={() => onPick(i)}><b>{i + 1}</b>{name}</button>)}
        </div>
      )}
      {stack ? names.map((_, i) => page(i)) : page(shown, onFound)}
    </>
  );
}
