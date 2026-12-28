// Screenshot-window test builds only (KIVON_SCRIPT): measures the live page and leaves the result in a hidden element
// that the test reads through the accessibility tree. It changes nothing on screen.
(() => {
  const ctx = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  const rgba = c => { ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = '#000'; ctx.fillStyle = c; ctx.fillRect(0, 0, 1, 1); const d = ctx.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const over = (top, under) => [0, 1, 2].map(i => top[i] * top[3] + under[i] * (1 - top[3])).concat(1);
  const background = e => { const stack = []; for (let n = e; n; n = n.parentElement) { const shape = n.querySelector(':scope > svg .face'); const c = rgba(shape ? getComputedStyle(shape).fill : getComputedStyle(n).backgroundColor); if (c[3] > 0) { stack.push(c); if (c[3] >= 1) break; } } return stack.reverse().reduce((under, top) => over(top, under), [0, 0, 0, 1]); };
  const lum = c => { const f = v => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const name = e => (e.getAttribute('aria-label') || e.textContent || e.getAttribute('placeholder') || e.className || e.tagName).toString().trim().slice(0, 40);
  const opacity = e => { let o = 1; for (let n = e; n; n = n.parentElement) o *= Number(getComputedStyle(n).opacity); return o; };
  const hidden = e => { for (let n = e; n && n.nodeType === 1; n = n.parentElement) { const s = getComputedStyle(n); if (n.inert || s.display === 'none' || s.visibility === 'hidden' || n.classList.contains('sr-only') || n.id === 'qa-probe') return true; } return opacity(e) < 0.05; };
  const scroller = (e, axis) => { for (let n = e.parentElement; n; n = n.parentElement) { const o = getComputedStyle(n)['overflow' + axis]; if ((o === 'auto' || o === 'scroll') && (axis === 'Y' ? n.scrollHeight > n.clientHeight + 1 : n.scrollWidth > n.clientWidth + 1)) return n; } return null; };
  function measure() {
    const W = innerWidth, H = innerHeight, reach = [], low = [];
    let checked = 0, worst = 99;
    if (document.documentElement.scrollWidth > W + 1) reach.push('page scrolls sideways');
    for (const e of document.querySelectorAll('button,input,select,textarea,summary')) {
      if (hidden(e) || e.closest('.menu-at [role=group]')) continue;
      const r = e.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) continue;
      if ((r.left < -1 || r.right > W + 1) && !scroller(e, 'X')) reach.push(`${name(e)}: ${Math.round(r.left)}..${Math.round(r.right)} of ${W} wide`);
      if ((r.top < -1 || r.bottom > H + 1) && !scroller(e, 'Y') && !(document.scrollingElement.scrollHeight > H && getComputedStyle(document.body).overflowY !== 'hidden')) reach.push(`${name(e)}: ${Math.round(r.top)}..${Math.round(r.bottom)} of ${H} high`);
    }
    for (const e of document.querySelectorAll('#app *')) {
      const own = [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()) || e.matches('textarea[placeholder],input[placeholder]');
      if (!own || hidden(e) || e.closest('svg,[disabled],.sr-only,option')) continue;
      const s = getComputedStyle(e), placeholder = e.matches('textarea,input') && !e.value;
      const bg = background(e), fg = rgba(placeholder ? getComputedStyle(e, '::placeholder').color : s.color);
      fg[3] *= opacity(e);
      const got = ratio(over(fg, bg), bg), size = parseFloat(s.fontSize), large = size >= 24 || (size >= 18.66 && Number(s.fontWeight) >= 700);
      checked++; worst = Math.min(worst, got);
      if (got < (large ? 3 : 4.5) && low.length < 15) low.push(`${name(e)}: ${got.toFixed(2)} (needs ${large ? 3 : 4.5})`);
    }
    let focus = null;
    const f = document.activeElement;
    if (f && f !== document.body) {
      // The ring may be drawn by the control or by the box around it.
      let ring = null;
      for (let n = f, depth = 0; n && depth < 3 && !ring; n = n.parentElement, depth++) {
        const s = getComputedStyle(n);
        if (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 1) ring = { by: 'outline', colour: rgba(s.outlineColor), on: background(n.parentElement || n) };
        else if (s.boxShadow !== 'none') ring = { by: 'shadow', colour: rgba(s.boxShadow.match(/(rgba?|color|oklab|oklch)\([^)]*\)|#[0-9a-f]+/i)?.[0] ?? '#000'), on: background(n.parentElement || n) };
        else if (depth > 0 && n.matches(':focus-within') && parseFloat(s.borderTopWidth) >= 1) ring = { by: 'border', colour: rgba(s.borderTopColor), on: background(n.parentElement || n) };
      }
      focus = { name: name(f), tag: f.tagName, ring: ring?.by ?? null, ratio: ring ? Number(ratio(over(ring.colour, ring.on), ring.on).toFixed(2)) : 0 };
    }
    const app = document.getElementById('app');
    return { w: W, h: H, reach: reach.slice(0, 12), checked, worst: Number(worst.toFixed(2)), low, focus,
      reduced: !!app?.classList.contains('reduced'), moving: document.getAnimations().filter(a => a.playState === 'running' && (a.effect?.getComputedTiming().duration ?? 0) > 1).length,
      thread: document.querySelectorAll('svg.threadline path').length, marks: document.querySelectorAll('.paper mark').length };
  }
  let n = 0;
  setInterval(() => {
    if (!document.body) return;
    let out = document.getElementById('qa-probe');
    if (!out) { out = document.createElement('div'); out.id = 'qa-probe'; out.setAttribute('role', 'note'); out.style.cssText = 'position:fixed;left:0;top:0;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap'; document.body.appendChild(out); }
    out.textContent = 'QA-PROBE ' + JSON.stringify({ n: n++, ...measure() });
  }, 400);
})();
