import { useLayoutEffect, useRef, useState, type RefObject } from 'react';

/** Where the line of text at height `y` ends. */
function lineEnd(text: Element, y: number): number {
  const range = document.createRange(), walk = document.createTreeWalker(text, NodeFilter.SHOW_TEXT);
  let end = 0;
  for (let node = walk.nextNode(); node; node = walk.nextNode()) {
    range.selectNodeContents(node);
    for (const r of range.getClientRects()) if (r.top < y && r.bottom > y) end = Math.max(end, r.right);
  }
  return end;
}

/** How far a column may be moved down to bring the two ends level. Past this the line bends instead. */
const SHIFT = 240;

/** The line from the underlined words of the answer to the highlighted sentence. The page or the answer is moved down
 *  until both ends are at one height, and the line runs straight between them. It starts after the last word on its line,
 *  so that it never runs through text. Drawn only when both ends exist side by side. */
export function Thread({ desk }: { desk: RefObject<HTMLDivElement | null> }) {
  const [path, setPath] = useState<{ d: string; x1: number; y1: number; x2: number; y2: number } | null>(null);
  const last = useRef('');
  useLayoutEffect(() => {
    const el = desk.current;
    if (!el) return;
    const draw = () => {
      const fig = el.querySelector('.said-col .fig'), mark = el.querySelector('.paper mark');
      const said = el.querySelector<HTMLElement>('.said-col'), paper = mark?.closest('.paper'), proof = el.querySelector<HTMLElement>('.proof-col');
      if (said) said.style.paddingTop = '';
      if (proof) proof.style.marginTop = '';
      let next = null;
      if (fig && mark && said && paper && proof && proof.getBoundingClientRect().left > said.getBoundingClientRect().right) {
        const height = (r: DOMRect) => r.top + r.height / 2;
        const ends = () => ({ a: [...fig.getClientRects()].at(-1), b: mark.getClientRects()[0] });
        let { a, b } = ends();
        if (a && b) {
          const apart = height(a) - height(b);
          if (apart > 0 && apart <= SHIFT) proof.style.marginTop = `${apart}px`;
          if (apart < 0 && -apart <= SHIFT) said.style.paddingTop = `${-apart}px`;
          ({ a, b } = ends());
          const at = el.getBoundingClientRect(), left = said.getBoundingClientRect(), page = paper.getBoundingClientRect();
          const turn = left.right - at.left, y1 = height(a!) - at.top, y2 = height(b!) - at.top;
          const x1 = Math.min(turn, Math.max(a!.right, lineEnd(said.querySelector('.said-answer') ?? said, height(a!))) + 10 - at.left);
          // A sentence that begins mid-line is reached through the page's margin, not across the words before it.
          const x2 = b!.left - page.left > 48 ? page.left - at.left + 12 : b!.left - at.left - 8;
          const mid = (turn + x2) / 2;
          next = { d: Math.abs(y1 - y2) < 1 ? `M${x1} ${y1} H${x2}` : `M${x1} ${y1} H${turn} C${mid} ${y1} ${mid} ${y2} ${x2} ${y2}`, x1, y1, x2, y2: Math.abs(y1 - y2) < 1 ? y1 : y2 };
        }
      }
      const key = next?.d ?? '';
      if (key !== last.current) { last.current = key; setPath(next); }
    };
    draw();
    const sizes = new ResizeObserver(draw), changes = new MutationObserver(draw);
    sizes.observe(el);
    changes.observe(el, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['open', 'class'] });
    // Where text ends up is only known once the fonts are in.
    void document.fonts?.ready.then(draw);
    return () => { sizes.disconnect(); changes.disconnect(); };
  });
  if (!path) return null;
  return (
    <svg className="threadline" aria-hidden="true">
      <path d={path.d} />
      <circle cx={path.x1} cy={path.y1} r="4" /><circle cx={path.x2} cy={path.y2} r="4" />
    </svg>
  );
}
