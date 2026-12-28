import type { Proposal } from '../ipc/contract.ts';
import { timeLeft } from '../state/when.ts';
import type { Confirmation } from './SecureConfirmationBridge.ts';

export function ProposalCard({ proposal, confirmation }: { proposal: Proposal; confirmation: Confirmation }) {
  return (
    <div className="item card proposal">
      <div className="row"><strong>{proposal.kind}</strong><span className="tag">Waiting for your approval</span></div>
      <p>{proposal.asks}</p>
      {proposal.expires_in_ms !== undefined && <p className="small">{timeLeft(proposal.expires_in_ms)}</p>}
      <div className="buttons decide">
        <button className="primary" disabled={confirmation.open !== null} onClick={() => confirmation.confirm(proposal.id)}>Approve…</button>
        <button className="secondary" disabled={confirmation.open !== null} onClick={() => confirmation.discard(proposal.id)}>Reject</button>
      </div>
    </div>
  );
}
