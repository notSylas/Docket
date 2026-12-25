import { useState, type ReactNode } from 'react';
import type { Activity } from '../ipc/contract.ts';
import { bridge } from '../ipc/bridge.ts';
import { friendlyWhen, jobRequest } from '../state/when.ts';
import { ActionPreview } from './ActionPreview.tsx';
import { ProposalCard } from './ProposalCard.tsx';
import type { Confirmation } from './SecureConfirmationBridge.ts';

const FINISHED = ['completed', 'cancelled', 'failed'];
const EXAMPLES = ['Remind me to call the bank tomorrow at 10', 'Remember that my project code is A-17'];

/** `onAsk` puts words in the message box; the person sends them, and the service handles them like anything typed. */
export function ActivityDrawer({ activity, error, confirmation, refresh, onAsk }: { activity: Activity | null; error: string; confirmation: Confirmation; refresh: () => void; onAsk: (text: string) => void }) {
  const [failed, setFailed] = useState('');
  const [sure, setSure] = useState('');
  if (!activity) return <p>{error || 'Loading…'}</p>;
  const { memory, work, actions } = activity;
  const act = (run: Promise<unknown>) => {
    setFailed('');
    run.then(refresh, e => { setFailed(String(e)); refresh(); });
  };
  const section = (title: string, rows: ReactNode[]) => rows.length > 0 && <div className="section"><div className="section-title">{title}</div>{rows}</div>;
  const waiting = [
    ...memory.notices.map(n => <div className="item" key={n.id}><div className="row"><strong>{n.text}</strong><button className="secondary" onClick={() => act(bridge.dismissNotice(n.id))}>Done</button></div><p>{friendlyWhen(n.at_ms)}</p></div>),
    ...actions.actions.filter(a => a.state === 'awaiting_approval').map(a => <ActionPreview key={a.id} action={a} confirmation={confirmation} />),
    ...memory.proposals.map(p => <ProposalCard key={p.id} proposal={p} confirmation={confirmation} />),
  ];
  const jobs = memory.jobs.filter(j => j.open).map(j => (
    <div className="item" key={j.id}>
      <strong>{j.say.split(' — ')[0]}</strong>
      <p>{j.state === 'paused' ? 'Paused' : j.next_ms ? `Next: ${friendlyWhen(j.next_ms)}` : 'Scheduled'}</p>
      <div className="buttons">
        {j.state === 'paused'
          ? <button className="secondary" onClick={() => onAsk(jobRequest('Resume', j.say))}>Resume…</button>
          : <button className="secondary" onClick={() => onAsk(jobRequest('Pause', j.say))}>Pause…</button>}
        <button className="secondary" onClick={() => onAsk(jobRequest('Cancel', j.say))}>Cancel…</button>
      </div>
    </div>
  ));
  const saved = memory.records.filter(r => r.current).map(r => (
    <div className="item" key={r.id}>
      <div className="row"><strong>{r.statement}</strong><button className="secondary" onClick={() => onAsk(`Forget that ${r.statement}`)}>Forget…</button></div>
      <p>{r.provenance}</p>
    </div>
  ));
  const running = work.tasks.filter(t => !FINISHED.includes(t.state)), over = work.tasks.filter(t => FINISHED.includes(t.state));
  const task = (t: Activity['work']['tasks'][number]) => (
    <div className="item" key={t.id}>
      <div className="row"><strong>{t.title}</strong><span className="tag">{t.status}</span></div>
      {!FINISHED.includes(t.state) && <div className="buttons">
        {sure === t.id
          ? <><button className="secondary" onClick={() => { setSure(''); act(bridge.cancelWork(t.id)); }}>Yes, cancel it</button><button className="secondary" onClick={() => setSure('')}>Keep it</button></>
          : <button className="secondary" onClick={() => setSure(t.id)}>Cancel task</button>}
      </div>}
    </div>
  );
  const nothing = !waiting.length && !jobs.length && !saved.length && !work.tasks.length;
  return (
    <>
      {(failed || error) && <p role="alert">{failed || error}</p>}
      {nothing && (
        <div className="empty item">
          <p>Reminders, things you ask Kivon to remember, and anything waiting for your approval appear here.</p>
          <div className="buttons centred">{EXAMPLES.map(e => <button key={e} className="secondary" onClick={() => onAsk(e)}>“{e}”</button>)}</div>
        </div>
      )}
      {section('Waiting for you', waiting)}
      {section('Reminders and watches', jobs)}
      {section('Saved memory', saved)}
      {section('Tasks in progress', running.map(task))}
      {over.length > 0 && <details className="finished"><summary>{over.length === 1 ? '1 finished task' : `${over.length} finished tasks`}</summary>{over.map(task)}</details>}
      {(jobs.length > 0 || saved.length > 0) && <p className="small">Pause, Cancel and Forget write the request in the message box for you to send.</p>}
    </>
  );
}
