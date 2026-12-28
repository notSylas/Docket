// The service words a table calculation as lines of text it wrote itself (no model). This lays those lines out as a table.
// It only splits them: every value shown is a piece of the answer as returned, every line is kept, nothing is worked out here.

export interface Row { cells: string[]; src: string }
export type Part =
  | { kind: 'table'; caption: string; head: string[]; rows: Row[] }
  | { kind: 'result'; label: string; value: string; src: string }
  | { kind: 'line'; text: string; src: string }
  | { kind: 'note'; text: string; src: string };

/** Whether a cell is an amount, so that it is set to the right with the others. */
export const isAmount = (v: string) =>
  /^[-−+]?\s?(?:[£$€₹¥]|[A-Z]{3} )?\s?[-−+]?\(?\d[\d,.]*\)?\s?(?:%|[\p{Ll}/.]{1,12}(?: [\p{Ll}]{1,12})?|\p{Lu}{2,4})?(?: \(.*\))?$/u.test(v.trim());

const tagged = (line: string) => {
  const m = /^(.*?)((?:\s*\[[^\]\n]+\])*)\s*$/.exec(line)!;
  return { text: m[1], src: m[2].trim() };
};
/** "label: value", cut at the last colon. */
const pair = (text: string): [string, string] | null => {
  const at = text.lastIndexOf(': ');
  return at > 0 ? [text.slice(0, at), text.slice(at + 2)] : null;
};

export const isCalculation = (answer: string) => /^(?:Computed by Docket from the table|Two separate table calculations|Separate table calculations)/m.test(answer);

export function calculation(answer: string, grounding: string): Part[] | null {
  if (grounding !== 'computed' || !isCalculation(answer)) return null;
  const out: Part[] = [];
  let caption = '';
  // The columns of the listing being read: a row that does not have them means the lines were not split as written.
  let columns = '';
  const add = (head: string[], row: Row) => {
    const last = out.at(-1);
    if (!caption && last?.kind === 'table' && last.head.join('\n') === head.join('\n')) last.rows.push(row);
    else out.push({ kind: 'table', caption, head, rows: [row] });
    caption = '';
  };
  const flush = () => { if (caption) out.push({ kind: 'line', text: caption, src: '' }); caption = ''; };
  for (const raw of answer.split('\n')) {
    if (!raw.trim()) continue;
    const bullet = /^\s*(?:- |(\d{1,3})\. )(.*)$/.exec(raw);
    const { text, src } = tagged(bullet ? bullet[2] : raw.trim());
    if (bullet) {
      const pieces = text.split(/; (?=[^;:()]+: )/).map(pair);
      // Several "column: value" pieces on one line are one row of a listing, under those column names.
      const listed = !bullet[1] && pieces.length > 1;
      const head = listed ? pieces.map(p => p?.[0] ?? '').join('\n') : '';
      if (listed ? pieces.some(p => !p) || (!caption && columns && columns !== head) : columns && !caption) return null;
      columns = head;
      if (listed) { add(pieces.map(p => p![0]), { cells: pieces.map(p => p![1]), src }); continue; }
      const one = pair(text);
      if (one) { add(['Item', 'Value'], { cells: [bullet[1] ? `${bullet[1]}. ${one[0]}` : one[0], one[1]], src }); continue; }
      flush();
      out.push({ kind: 'line', text: bullet[1] ? `${bullet[1]}. ${text}` : text, src });
      continue;
    }
    flush();
    columns = '';
    if (/^(?:Note:|Not verified|Computed by Docket|Row label as stored|Only the first passages|Compared across|Column headings|\(\d+ further rows)/.test(text)) out.push({ kind: 'note', text, src });
    else if (text.endsWith(':') && !src) caption = text.slice(0, -1);
    else {
      const one = pair(text);
      if (one && /^[^\p{L}]{0,3}\d/u.test(one[1])) out.push({ kind: 'result', label: one[0], value: one[1], src });
      else out.push({ kind: 'line', text, src });
    }
  }
  flush();
  return out;
}

export interface Draft { draft: string; sources: { file: string; says: string; src: string }[] }

/** An unverified calculation as the service writes it: its label, the model's working, then what the files say. */
export function unverified(answer: string, label: string): Draft {
  const body = answer.startsWith(label) ? answer.slice(label.length).replace(/^[\s:.]+/, '') : answer;
  const [draft, rest, ...more] = body.split(/^From the files:\s*$/m);
  const sources: Draft['sources'] = [];
  for (const line of (rest ?? '').split('\n')) {
    if (!line.trim()) continue;
    const m = /^- (.+?): "(.*)"((?:\s*\[[^\]\n]+\])*)\s*$/.exec(line);
    if (!m) return { draft: body.trim(), sources: [] }; // not the shape expected: show it all as written
    sources.push({ file: m[1], says: m[2], src: m[3].trim() });
  }
  return more.length ? { draft: body.trim(), sources: [] } : { draft: draft.trim(), sources };
}
