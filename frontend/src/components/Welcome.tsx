import type { ModelState } from './useModels.ts';
import { CheckIcon } from './icons.tsx';

interface Props { models: ModelState; documents: boolean; choosing: boolean; onAdd: (folder: boolean) => void; onDocuments: () => void; onVoice: () => void; onDone: () => void }

/** Three things to do on the first run, with what stays private said once. */
export function Welcome({ models, documents, choosing, onAdd, onDocuments, onVoice, onDone }: Props) {
  const { trouble, state } = models;
  const ready = !trouble && !!state?.service;
  const model = trouble ? trouble.title : state?.service ? `${state.service.current.model}, ${state.service.remote ? 'running on another computer' : 'running on this computer'}` : 'Checking…';
  return (
    <section className="welcome" aria-label="Getting started">
      <h1 className="headline">Ask your documents. See the page it came from.</h1>
      <p className="under">Your documents and what you say stay on this computer unless you turn on internet lookup or connect a plugin.</p>
      <ol>
        <li>
          <i className={ready ? 'done' : undefined} aria-hidden="true">{ready ? <CheckIcon /> : '1'}</i>
          <span>{ready ? 'Model ready' : 'Check the model'}<small>{model}{trouble ? '. The ways to fix it are above.' : ''}</small></span>
        </li>
        <li>
          <i className={documents ? 'done' : undefined} aria-hidden="true">{documents ? <CheckIcon /> : '2'}</i>
          <span>Add your documents<small>{documents ? 'You have documents to ask about.' : 'Answers about your files come only from what you add.'}</small></span>
          {documents
            ? <button type="button" onClick={onDocuments}>Open Library</button>
            : <><button type="button" className="fill" onClick={() => onAdd(false)} disabled={choosing}>Add files</button><button type="button" onClick={() => onAdd(true)} disabled={choosing}>Add a folder</button></>}
        </li>
        <li>
          <i aria-hidden="true">3</i>
          <span>Try the microphone<small>Optional. Hold Space to talk. English only for now.</small></span>
          <button type="button" onClick={onVoice}>Test the microphone</button>
        </li>
      </ol>
      <p className="small">Kivon is experimental. Use test documents for now.</p>
      <button type="button" className="skip" onClick={onDone}>Skip for now</button>
    </section>
  );
}
