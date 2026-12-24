import { useState } from 'react';
import type { Activity } from '../ipc/contract.ts';
import { bridge } from '../ipc/bridge.ts';
import { ActionPreview } from './ActionPreview.tsx';
import { ProposalCard } from './ProposalCard.tsx';
import type { Confirmation } from './SecureConfirmationBridge.ts';

const when = (ms?: number | null) => (ms ? new Date(ms).toLocaleString() : '');

export function ActivityDrawer({ activity, error, confirmation, refresh }: { activity: Activity | null; error: string; confirmation: Confirmation; refresh: () => void }) {
  const [failed, setFailed] = useState('');
  if (!activity) return <p>{error || 'Loading…'}</p>;
  const { memory, work, actions } = activity;
  const act = (run: Promise<unknown>) => {
    setFailed('');
    run.then(refresh, e => { setFailed(String(e)); refresh(); });
  };
  const section = (title: string, rows: React.ReactNode[]) => (
    <div className="section"><div className="section-title">{title}</div>{rows.length ? rows : <p className="small">Nothing here.</p>}</div>
  );
  return (
    <>
      {(failed || error) && <p role="alert">{failed || error}</p>}
      {section('Waiting for you', [
        ...actions.actions.filter(a => a.state === 'awaiting_approval').map(a => <ActionPreview key={a.id} action={a} confirmation={confirmation} />),
        ...memory.proposals.map(p => <ProposalCard key={p.id} proposal={p} confirmation={confirmation} />),
        ...memory.notices.map(n => <div className="item" key={n.id}><div className="row"><strong>{n.text}</strong><button className="secondary" onClick={() => act(bridge.dismissNotice(n.id))}>Dismiss</button></div><p>{when(n.at_ms)}</p></div>),
      ])}
      {section('Background work', work.tasks.map(t => (
        <div className="item" key={t.id}>
          <div className="row"><strong>{t.title}</strong><span className="tag">{t.status}</span></div>
          {!['completed', 'cancelled', 'failed'].includes(t.state) && <div className="buttons"><button className="secondary" onClick={() => act(bridge.cancelWork(t.id))}>Cancel task</button></div>}
        </div>
      )))}
      {section('Reminders and watches', memory.jobs.filter(j => j.open).map(j => <div className="item" key={j.id}><strong>{j.say}</strong><p>{j.state}{j.next_ms ? ` · next ${when(j.next_ms)}` : ''}</p></div>))}
      {section('Saved memory', memory.records.filter(r => r.current).map(r => <div className="item" key={r.id}><strong>{r.statement}</strong><p>{r.provenance}</p></div>))}
      <p className="small">To change a reminder or a saved fact, ask in the conversation.</p>
    </>
  );
}
