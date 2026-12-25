import type { Readiness } from '../ipc/contract.ts';

/** Three things to do on the first run, with what stays private said once. */
export function Welcome({ readiness, documents, onDocuments, onVoice, onDone }: { readiness: Readiness | null; documents: boolean; onDocuments: () => void; onVoice: () => void; onDone: () => void }) {
  const answering = readiness?.features.find(f => f.id === 'answering')?.status;
  return (
    <section className="welcome" aria-label="Getting started">
      <h2>Getting started</h2>
      <ol>
        <li><span>Check the model<small>{answering === 'ready' ? 'Ready.' : answering === 'needs_install' ? 'A model is missing. Settings, under Model, says how to install it.' : 'Checking…'}</small></span></li>
        <li><span>Add your documents<small>{documents ? 'You have documents to ask about.' : 'Answers about your files come only from what you add.'}</small></span><button onClick={onDocuments}>Open Library</button></li>
        <li><span>Try the microphone<small>Press the microphone or hold Space to talk. English only for now.</small></span><button onClick={onVoice}>Test it</button></li>
      </ol>
      <p>Your documents and what you say stay on this computer unless you turn on internet lookup. Kivon is experimental: use test documents for now.</p>
      <button onClick={onDone}>Got it</button>
    </section>
  );
}
