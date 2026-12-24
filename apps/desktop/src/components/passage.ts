// How a stored passage is shown. Document text is parsed to Markdown before it is stored, and chunking may have put it on
// one line, so heading markers show up as "## Heading" in the middle of the text. This only decides what to draw: the
// result is plain strings (never markup), and nothing is sent back or compared.
export interface Part { heading: boolean; text: string }

const MARKDOWN = /\.(pdf|docx?|odt|rtf|md|markdown|html?|pptx?)$/i;

export function present(text: string, name: string, headings: (string | undefined)[] = []): Part[] {
  if (!MARKDOWN.test(name)) return [{ heading: false, text }];
  const known = headings.filter((h): h is string => !!h);
  const parts: Part[] = [];
  // "##" and deeper anywhere at a word boundary; a single "#" only where a line starts.
  const pieces = text.split(/(^#[ \t]+|\n#[ \t]+|(?:^|(?<=\s))#{2,6}[ \t]+)/);
  pieces.forEach((piece, i) => {
    if (i % 2) return;
    const marked = i > 0;
    const body = piece.trim();
    if (!body) return;
    const title = marked ? known.find(h => body === h || body.startsWith(`${h} `) || body.startsWith(`${h}\n`)) : undefined;
    if (title) {
      parts.push({ heading: true, text: title });
      const rest = body.slice(title.length).trim();
      if (rest) parts.push({ heading: false, text: rest });
      return;
    }
    // A heading still on its own line is recognisable; on a flattened line its end is unknown, so it stays a paragraph.
    const line = marked ? body.indexOf('\n') : -1;
    if (line > 0) {
      parts.push({ heading: true, text: body.slice(0, line).trim() });
      parts.push({ heading: false, text: body.slice(line).trim() });
    } else parts.push({ heading: false, text: body });
  });
  return parts.length ? parts : [{ heading: false, text }];
}
