// Runs inside the real window (test build only): asks real questions through the real daemon and reports what the page shows.
window.addEventListener('DOMContentLoaded', async () => {
  const invoke = window.__TAURI_INTERNALS__.invoke, sleep = ms => new Promise(r => setTimeout(r, ms));
  const note = (name, data) => invoke('shot', { name, note: JSON.stringify(data ?? null) });
  const shot = async name => { await sleep(700); await note(name); await sleep(300); };
  const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
  const until = async (what, f, ms = 30000) => { const end = Date.now() + ms; while (Date.now() < end) { const v = f(); if (v) return v; await sleep(100); } await note('timeout', what); throw new Error(what); };
  const button = text => $$('button').find(b => b.textContent.trim().startsWith(text) || b.getAttribute('aria-label') === text);
  const type = text => { const i = $('.composer input'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, text); i.dispatchEvent(new Event('input', { bubbles: true })); };
  const idle = () => !$('button[aria-label="Stop response"]:not([disabled])');
  const label = () => { const t = $$('.turn').at(-1); const s = t?.querySelector('[role=status][data-outcome]'); return { outcome: s?.getAttribute('data-outcome') ?? null, label: s?.innerText ?? null, text: (t?.innerText ?? '').slice(0, 300) }; };
  const ask = async (text) => {
    await until('composer', () => !$('.composer input')?.disabled && idle());
    type(text); await sleep(100); $('.composer').requestSubmit();
    await sleep(300);
    await until('answer to ' + text, idle);
    await sleep(500);
    return label();
  };
  try {
    await until('ready', () => $('.composer input'), 60000);
    await note('ready', { w: innerWidth, h: innerHeight });
    await shot('home');
    await note('turn-complete', await ask('What was expenditure in March?'));
    await shot('answer-complete');
    await note('turn-partial', await ask('What was revenue in January?'));
    await shot('answer-partial');
    await note('turn-abstained', await ask('What is the notice period for the studio?'));
    await shot('answer-abstained');
    await note('turn-general', await ask('Why is pottery glazed?'));
    // Cancel a slow turn: the late scripted reply must never appear.
    await until('composer', idle);
    type('tell me something slowly'); await sleep(100); $('.composer').requestSubmit();
    await until('busy', () => !idle()); await sleep(600); await shot('thinking');
    button('Stop response').click(); await sleep(600);
    await note('turn-cancelled', label());
    await shot('cancelled');
    await sleep(9000);
    await note('cancelled-late', label());
    // The next turn works after a cancel.
    await note('turn-after-cancel', await ask('What was expenditure in April?'));
  } catch (e) { await note('error', String(e)); }
  await note('done');
});
