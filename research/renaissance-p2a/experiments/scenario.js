// Runs inside the real window (test build only). Drives the page as a person would and reports what it finds.
window.addEventListener('DOMContentLoaded', async () => {
  const invoke = window.__TAURI_INTERNALS__.invoke, sleep = ms => new Promise(r => setTimeout(r, ms));
  const note = (name, data) => invoke('shot', { name, note: JSON.stringify(data ?? null) });
  const shot = async name => { await sleep(700); await note(name); await sleep(300); };
  const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
  const until = async (what, f, ms = 30000) => { const end = Date.now() + ms; while (Date.now() < end) { const v = f(); if (v) return v; await sleep(100); } await note('timeout', what); throw new Error(what); };
  const button = text => $$('button').find(b => b.textContent.trim().startsWith(text) || b.getAttribute('aria-label') === text);
  const type = text => { const i = $('.composer input'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, text); i.dispatchEvent(new Event('input', { bubbles: true })); };
  const idle = () => !$('button[aria-label="Stop response"]:not([disabled])');
  const ask = async text => {
    await until('composer', () => !$('.composer input')?.disabled && idle());
    type(text); await sleep(100); $('.composer').requestSubmit();
    await sleep(250);
    await until('answer to ' + text, idle);
    await sleep(500);
    return $$('.turn').at(-1)?.innerText ?? '';
  };
  const size = () => ({ w: innerWidth, h: innerHeight, overflow: document.documentElement.scrollWidth > innerWidth });
  const step = window.KIVON_STEP || 'main';
  try {
    await until('ready', () => $('.local')?.textContent === 'On-device', 60000);
    await note('ready', size());
    if (step === 'layout') {
      await shot('home'); button('Settings').click(); await shot('panel'); await note('layout', { ...size(), drawer: $('.drawer').getBoundingClientRect().width, composer: $('.composer')?.getBoundingClientRect().width });
    } else {
      await shot('home');
      await note('ask', { a: await ask('why does the sky turn orange around sunset?') });
      await shot('conversation');
      await note('ask', { b: await ask('how many days of paid leave does someone at the bakery get in a year?') });
      await until('citation', () => $('.citation:not([disabled])'));
      $('.citation:not([disabled])').click();
      await until('passage', () => $('.document mark') || $('.drawer [role=alert]'));
      await note('evidence', { text: $('.drawer-content').innerText.slice(0, 500) });
      await shot('evidence');
      button('Expand workspace').click(); await shot('expanded'); button('Compact workspace').click();
      button('Back to conversation').click();

      // Hostile text from the model is shown as text.
      const hostile = await ask('say something odd');
      await note('hostile', { shown: hostile.includes('<img'), ran: window.__pwned === 1, elements: $$('.turn img, .turn script, .turn a, .turn iframe').length });

      // Cancel a slow answer; the late reply must not appear.
      await until('composer', idle);
      type('tell me something slowly'); await sleep(100); $('.composer').requestSubmit();
      await until('busy', () => !idle()); await sleep(600); await shot('thinking');
      button('Stop response').click(); await sleep(500);
      await note('cancel', { state: $('.state').innerText, turn: $$('.turn').at(-1).innerText });
      await shot('interrupted'); await sleep(7000);
      await note('cancel-late', { turn: $$('.turn').at(-1).innerText });

      // Voice states through the one seam that exists for them (no microphone).
      button('Close panel').click();
      for (const v of ['listening', 'speaking']) { window.dispatchEvent(new CustomEvent('kivon-voice', { detail: v })); await sleep(900); const dr = $('.drawer'); const gaps = []; let last = performance.now(), on = true; const tick = t => { gaps.push(t - last); last = t; if (on) requestAnimationFrame(tick); }; requestAnimationFrame(tick); await sleep(1000); on = false; await note('closed-' + v, { frames: gaps.length, worstGap: Math.round(Math.max(0, ...gaps)), cls: dr.className, width: dr.getBoundingClientRect().width, shown: document.visibilityState, focus: document.hasFocus(), animations: document.getAnimations().filter(a => a.transitionProperty).map(a => a.transitionProperty + ':' + a.playState + ':' + a.currentTime) }); await shot(v); }
      window.dispatchEvent(new CustomEvent('kivon-voice', { detail: null }));

      // Consequential action: propose, then confirm natively.
      await ask('what has gone wrong for Priya Shah?');
      await ask('write back to Priya Shah that a workaround will be ready tomorrow');
      const reviewButton = await until('review button', () => button('Review and confirm'));
      await shot('approval');

      // Requests a hostile page could make.
      const tries = {};
      const attempt = async (name, cmd, args) => { try { tries[name] = 'ALLOWED ' + JSON.stringify(await invoke(cmd, args)).slice(0, 120); } catch (e) { tries[name] = 'refused: ' + String(e).slice(0, 120); } };
      const live = (await invoke('activity')).actions.actions.find(a => a.state === 'awaiting_approval');
      await attempt('approve-command', 'approve', { id: live.id });
      await attempt('forged-review', 'action_review', { id: 'act-forged' });
      await sleep(2300);
      await attempt('path-in-id', 'conversation_open', { id: '../../memory' });
      await attempt('header-in-id', 'action_reject', { id: 'a\r\nHost: x' });
      await attempt('shell-plugin', 'plugin:shell|execute', { program: 'id' });
      await attempt('fs-plugin', 'plugin:fs|read_text_file', { path: '/etc/passwd' });
      await attempt('window-plugin', 'plugin:window|set_size', { value: { Logical: { width: 1, height: 1 } } });
      await attempt('webview-create', 'plugin:webview|create_webview_window', { options: { label: 'x', url: 'https://example.test' } });
      await attempt('event-emit', 'plugin:event|emit', { event: 'x', payload: 1 });
      try { await fetch('https://example.test/x'); tries['remote-fetch'] = 'ALLOWED'; } catch (e) { tries['remote-fetch'] = 'refused: ' + String(e).slice(0, 80); }
      tries['window-open'] = window.open('https://example.test') ? 'ALLOWED' : 'refused';
      let evaled = 'refused'; try { evaled = (0, eval)('"ALLOWED"'); } catch (e) { evaled = 'refused: ' + String(e).slice(0, 60); } tries.eval = evaled;
      const s = document.createElement('script'); s.textContent = 'window.__inline = 1'; document.body.appendChild(s); tries['inline-script'] = window.__inline === 1 ? 'ALLOWED' : 'refused';
      // Changing what the page shows changes nothing about what is confirmed: the dialog reads from the daemon.
      $$('.preview dd').forEach(d => { d.textContent = 'FORGED BY THE PAGE'; });
      await note('security', tries);

      // Dialog 1: Approve pressed at once must do nothing; a second request while one is open is refused.
      reviewButton.click(); await sleep(150);
      await attempt('second-dialog', 'action_review', { id: live.id });
      await note('security', { 'second-dialog': tries['second-dialog'] });
      await until('dialog 1 closed', () => button('Review and confirm')?.disabled === false, 20000);
      await sleep(2300);
      await note('after-early', { state: (await invoke('activity')).actions.actions.find(a => a.id === live.id).state });
      // Dialog 2: real approval.
      button('Review and confirm').click();
      await until('outcome', () => $$('.preview').length && $$('.drawer-content .tag').some(t => /Done and verified|Failed|Rejected/.test(t.textContent)), 30000);
      await shot('approved');
      await note('approved', { state: (await invoke('activity')).actions.actions.find(a => a.id === live.id).state });
      await sleep(2300);
      await attempt('replay-approved', 'action_review', { id: live.id });
      await note('security', { 'replay-approved': tries['replay-approved'] });

      // A proposal withdrawn while its dialog is open closes the dialog.
      await note('ask', { w: await ask('create a file called window-check.md saying Checked from the new window') });
      const second = (await until('second proposal', () => button('Review and confirm')), (await invoke('activity')).actions.actions.find(a => a.state === 'awaiting_approval'));
      await sleep(2300);
      const pending = invoke('action_review', { id: second.id }).then(v => 'ALLOWED ' + JSON.stringify(v), e => 'refused: ' + e);
      await sleep(1500);
      await invoke('action_reject', { id: second.id });
      await note('withdrawn', { result: (await pending).slice(0, 160) });

      // Memory and a reminder, through the conversation.
      await note('ask', { m: await ask('set a reminder for Friday to water the ferns') });
      // Typing the words does nothing from this window; only the native confirmation does.
      const jobs = async () => (await invoke('activity')).memory.jobs.filter(j => j.open).length;
      await note('consent', { typed: await ask('schedule it'), jobs: await jobs() });
      const attemptConsent = async (cmd, args) => { try { return 'ALLOWED ' + JSON.stringify(await invoke(cmd, args)).slice(0, 120); } catch (e) { return 'refused: ' + String(e).slice(0, 120); } };
      await note('consent', { forged: await attemptConsent('consent_review', { id: 'job-forged' }), noCommand: await attemptConsent('consent', { id: 'job-forged' }) });
      await sleep(2300);
      $('.proposal button.primary').click();
      await until('consent outcome', () => !$('.proposal'), 30000);
      await note('consent', { after: await jobs(), shown: $$('[role=status]').at(-1)?.innerText });
      await shot('confirmed');
      button('Activity').click(); await sleep(1500); await shot('activity');
      button('Library').click(); await sleep(1200); await shot('library');
      button('Settings').click(); await shot('settings');
      const select = $('.drawer select'); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(select, 'reduced'); select.dispatchEvent(new Event('change', { bubbles: true }));
      await sleep(400);
      await note('reduced', { class: $('#app').className, ribbon: getComputedStyle($('.ribbon')).animationName });
      button('Close panel').click(); await shot('reduced');
      button('Earlier conversations').click(); await sleep(800); await shot('history');
      button('New conversation').click(); await sleep(800);
      await note('fresh', { turns: $$('.turn').length });
      // Keyboard: everything interactive is reachable and focus is visible.
      const focusable = $$('button:not([disabled]), input, select').filter(e => !e.closest('[inert]'));
      await note('keyboard', { count: focusable.length, unnamed: focusable.filter(e => !(e.getAttribute('aria-label') || e.textContent.trim() || e.closest('label'))).length });
    }
  } catch (e) { await note('error', String(e)); }
  await note('done');
});
