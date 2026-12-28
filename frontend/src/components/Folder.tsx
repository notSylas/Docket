import { useLayoutEffect, useRef, useState } from 'react';

/** The one folder silhouette: an 8px top-left corner, a straight left side and a 16px curved right shoulder. It is used for
 *  the pages along the top and for the file name on a sheet, and nowhere else. It draws behind the element it is put in,
 *  which keeps its own rectangle for clicks and for the focus ring. */
const path = (w: number, h: number) => `M0 ${h} V8 Q0 0 8 0 H${w} C${w + 9} 0 ${w + 7} ${h} ${w + 16} ${h} Z`;

export function Folder() {
  const at = useRef<SVGSVGElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const box = at.current!.parentElement!;
    const read = () => setSize(s => (s.w === box.offsetWidth && s.h === box.offsetHeight ? s : { w: box.offsetWidth, h: box.offsetHeight }));
    read();
    const watch = new ResizeObserver(read);
    watch.observe(box);
    return () => watch.disconnect();
  }, []);
  return (
    <svg ref={at} className="folder" width={size.w} height={size.h} aria-hidden="true" focusable="false">
      {size.w > 0 && <><path className="edge" d={path(size.w, size.h)} /><path className="face" d={path(size.w, size.h - 2)} transform="translate(0 2)" /></>}
    </svg>
  );
}
