import type { Proposal } from '../ipc/contract.ts';
import type { Confirmation } from './SecureConfirmationBridge.ts';

export function ProposalCard({ proposal, confirmation }: { proposal: Proposal; confirmation: Confirmation }) {
  return (
    <div className="item proposal">
      <div className="row"><strong>{proposal.kind}</strong><span className="tag">Needs your confirmation</span></div>
      <p>{proposal.asks}</p>
      <div className="buttons">
        <button className="primary" disabled={confirmation.open !== null} onClick={() => confirmation.confirm(proposal.id)}>Confirm…</button>
        <button className="secondary" disabled={confirmation.open !== null} onClick={() => confirmation.discard(proposal.id)}>Discard</button>
      </div>
    </div>
  );
}
