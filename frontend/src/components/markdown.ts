// The little Markdown that models write, split into parts. Text only: nothing here produces HTML or links.
export type Block =
  | { kind: 'text' | 'quote'; text: string }
  | { kind: 'code'; text: string }
  | { kind: 'heading'; text: string }
  | { kind: 'list'; start: number | null; items: string[] }
  | { kind: 'table'; head: string[]; rows: string[][] };

const ITEM = /^\s*(?:[-*•]|(\d{1,3})[.)])\s+(.*)$/;
const RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
const cells = (line: string) => line.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim());

export function blocks(source: string): Block[] {
  const lines = source.split('\n'), out: Block[] = [];
  let loose: string[] = [];
  const flush = () => { const text = loose.join('\n').trim(); if (text) out.push({ kind: 'text', text }); loose = []; };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const item = ITEM.exec(line), heading = /^\s*#{1,6}\s+(.*)$/.exec(line);
    if (/^\s*```/.test(line)) {
      flush();
      const code: string[] = [];
      while (++i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i]);
      out.push({ kind: 'code', text: code.join('\n') });
    } else if (line.includes('|') && RULE.test(lines[i + 1] ?? '') && (lines[i + 1] ?? '').includes('|')) {
      flush();
      const head = cells(line), rows: string[][] = [];
      for (i += 2; i < lines.length && lines[i].includes('|'); i++) rows.push(cells(lines[i]));
      i--;
      out.push({ kind: 'table', head, rows });
    } else if (heading) {
      flush();
      out.push({ kind: 'heading', text: heading[1] });
    } else if (item) {
      flush();
      const last = out.at(-1), numbered = item[1] !== undefined;
      if (last?.kind === 'list' && (last.start !== null) === numbered) last.items.push(item[2]);
      else out.push({ kind: 'list', start: numbered ? Number(item[1]) : null, items: [item[2]] });
    } else if (/^\s*>/.test(line)) {
      flush();
      const text = line.replace(/^\s*>\s?/, ''), last = out.at(-1);
      if (last?.kind === 'quote') last.text += `\n${text}`; else out.push({ kind: 'quote', text });
    } else if (line.trim() === '') flush();
    else loose.push(line);
  }
  flush();
  return out;
}

export interface Span { text: string; mark: '' | 'strong' | 'em' | 'code' }

/** Bold, italic and code inside a line. Underscores are left alone: file names are full of them. */
export function spans(text: string): Span[] {
  return text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*|(?<![\w*])\*[^\s*](?:[^*\n]*[^\s*])?\*(?![\w*]))/).map((part, i): Span => {
    if (i % 2 === 0) return { text: part, mark: '' };
    if (part.startsWith('`')) return { text: part.slice(1, -1), mark: 'code' };
    if (part.startsWith('**')) return { text: part.slice(2, -2), mark: 'strong' };
    return { text: part.slice(1, -1), mark: 'em' };
  }).filter(s => s.text !== '');
}
