// Test builds only (KIVON_SCRIPT): measure the real page's layout in the real window and leave the result in a hidden
// element that the harness reads through the accessibility tree.
(() => {
  const name = e => (e.getAttribute('aria-label') || e.getAttribute('title') || e.textContent || e.className || e.tagName).toString().trim().slice(0, 40);
  const hidden = e => { for (let n = e; n && n.nodeType === 1; n = n.parentElement) { const s = getComputedStyle(n); if (n.inert || s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0' || n.classList.contains('sr-only') || n.id === 'qa-audit') return true; } return false; };
  const scroller = (e, axis) => { for (let n = e.parentElement; n; n = n.parentElement) { const o = getComputedStyle(n)['overflow' + axis]; if ((o === 'auto' || o === 'scroll') && (axis === 'Y' ? n.scrollHeight > n.clientHeight + 1 : n.scrollWidth > n.clientWidth + 1)) return n; } return null; };
  function audit() {
    const W = innerWidth, H = innerHeight, problems = [], add = (kind, what) => { if (problems.length < 25) problems.push(kind + ': ' + what); };
    if (document.documentElement.scrollWidth > W + 1) add('page-overflow', document.documentElement.scrollWidth + '>' + W);
    const controls = [...document.querySelectorAll('button,input,select,textarea')].filter(e => !hidden(e));
    const boxes = [];
    for (const e of controls) {
      const r = e.getBoundingClientRect();
      if (r.width < 8 || r.height < 8) { add('zero-size', name(e)); continue; }
      if ((r.left < -1 || r.right > W + 1) && !scroller(e, 'X')) add('outside-horizontally', `${name(e)} ${Math.round(r.left)}..${Math.round(r.right)} of ${W}`);
      if ((r.top < -1 || r.bottom > H + 1) && !scroller(e, 'Y')) add('outside-vertically', `${name(e)} ${Math.round(r.top)}..${Math.round(r.bottom)} of ${H}`);
      // Visible part, clipped by scrolling ancestors.
      let box = { l: r.left, t: r.top, r: r.right, b: r.bottom };
      for (let n = e.parentElement; n; n = n.parentElement) { const s = getComputedStyle(n); if (s.overflowY !== 'visible' || s.overflowX !== 'visible') { const c = n.getBoundingClientRect(); box = { l: Math.max(box.l, c.left), t: Math.max(box.t, c.top), r: Math.min(box.r, c.right), b: Math.min(box.b, c.bottom) }; } }
      if (box.r - box.l < 4 || box.b - box.t < 4) continue;
      boxes.push([e, box]);
      const cx = (box.l + box.r) / 2, cy = (box.t + box.b) / 2;
      if (cx >= 0 && cx < W && cy >= 0 && cy < H && !e.disabled) { const at = document.elementFromPoint(cx, cy); if (at && !(e === at || e.contains(at) || at.contains(e))) add('covered', `${name(e)} by ${name(at)}`); }
    }
    for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
      const [a, p] = boxes[i], [b, q] = boxes[j];
      if (a.contains(b) || b.contains(a)) continue;
      const w = Math.min(p.r, q.r) - Math.max(p.l, q.l), h = Math.min(p.b, q.b) - Math.max(p.t, q.t);
      if (w > 2 && h > 2) add('overlap', `${name(a)} / ${name(b)} ${Math.round(w)}x${Math.round(h)}`);
    }
    for (const e of document.querySelectorAll('#app *')) {
      if (!e.clientWidth || hidden(e) || e.closest('svg,canvas,.orb,.orb-stage,select,input')) continue;
      if (![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
      const s = getComputedStyle(e), r = e.getBoundingClientRect();
      if (e.scrollWidth > e.clientWidth + 1 && s.overflowX !== 'visible' && s.textOverflow !== 'ellipsis') add('clipped-text', name(e));
      if (e.scrollHeight > e.clientHeight + 2 && (s.overflowY === 'hidden' || s.overflowY === 'clip')) add('clipped-text', name(e));
      if ((r.right > W + 1 || r.left < -1) && !scroller(e, 'X')) add('text-outside', `${name(e)} ${Math.round(r.left)}..${Math.round(r.right)} of ${W}`);
    }
    return { w: W, h: H, controls: controls.length, problems };
  }
  setInterval(() => {
    if (!document.body) return;
    let out = document.getElementById('qa-audit');
    if (!out) { out = document.createElement('div'); out.id = 'qa-audit'; out.setAttribute('role', 'note'); out.style.cssText = 'position:fixed;left:0;top:0;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap'; document.body.appendChild(out); }
    out.textContent = 'QA-AUDIT ' + JSON.stringify(audit());
  }, 500);
})();
