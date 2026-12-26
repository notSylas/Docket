import { useLayoutEffect, useRef, useState, type RefObject } from 'react';

/** The line from the found words of the answer to the highlighted sentence. It runs under the words (or, for long text,
 *  starts beside them), across the gap and into the margin of the page. Drawn only when both ends exist side by side. */
export function Thread({ desk }: { desk: RefObject<HTMLDivElement | null> }) {
  const [path, setPath] = useState<{ d: string; x1: number; y1: number; x2: number; y2: number } | null>(null);
  const last = useRef('');
  useLayoutEffect(() => {
    const el = desk.current;
    if (!el) return;
    const draw = () => {
      const fig = el.querySelector('.said-col .fig'), mark = el.querySelector('.paper mark');
      const said = el.querySelector('.said-col'), paper = mark?.closest('.paper'), proof = el.querySelector('.proof-col');
      let next = null;
      if (fig && mark && said && paper && proof) {
        const at = el.getBoundingClientRect(), a = [...fig.getClientRects()].at(-1), b = mark.getClientRects()[0];
        const left = said.getBoundingClientRect(), right = proof.getBoundingClientRect(), page = paper.getBoundingClientRect();
        if (a && b && right.left > left.right) {
          let x1 = a.left - at.left, y1 = a.bottom - at.top + 1, turn = left.right - at.left;
          const x2 = page.left - at.left + 12, y2 = b.top + b.height / 2 - at.top, mid = (turn + x2) / 2;
          // Small, dense text has no room for a line between its rows: the thread then starts at the edge of the column.
          if (said.querySelector('.said-answer.long')) { x1 = turn; y1 = a.top + a.height / 2 - at.top; }
          next = { d: `M${x1} ${y1} H${turn} C${mid} ${y1} ${mid} ${y2} ${x2} ${y2}`, x1, y1, x2, y2 };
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
      <circle cx={path.x1} cy={path.y1} r="3.5" /><circle cx={path.x2} cy={path.y2} r="3.5" />
    </svg>
  );
}
