import type { InstalledModel, Models, Reasoning } from '../ipc/contract.ts';

/** The levels offered for a model: automatic, then only what the model reports. Empty when it cannot reason. */
export function levelOptions(levels: Reasoning[]): { value: Reasoning; label: string }[] {
  if (levels.length === 0) return [];
  const onOff = !levels.includes('low') && !levels.includes('medium');
  const names: Record<Reasoning, string> = { auto: levels.includes('off') ? 'Default (off)' : 'Default (lowest)', off: 'Off', low: 'Low', medium: 'Medium', high: onOff ? 'On' : 'High' };
  return (['auto', ...levels.filter(l => l !== 'auto')] as Reasoning[]).map(value => ({ value, label: names[value] }));
}

/** The level to show for a saved one. A model that only switches reasoning on or off takes any level as on. */
export function levelFor(saved: string, levels: Reasoning[]): Reasoning {
  const found = levels.find(l => l === saved);
  if (found) return found;
  return (saved === 'low' || saved === 'medium') && levels.includes('high') ? 'high' : 'auto';
}

/** The model and level the form starts with: what is saved, else what the service runs. */
export function chosen({ saved, service }: Models): { model: string; reasoning: string } {
  return { model: saved?.model ?? service?.current.model ?? '', reasoning: saved?.reasoning ?? service?.current.reasoning ?? 'auto' };
}

export const answering = (models: InstalledModel[]) => models.filter(m => m.can_answer);

export function size(bytes: number): string {
  return bytes > 0 ? `${(bytes / 1e9).toFixed(1)} GB` : '';
}

/** The server lists `name:latest` for a model asked for as `name`. */
export const installed = (models: InstalledModel[], name: string) => models.find(m => m.name === name || m.name === `${name}:latest`);

/** Why Kivon cannot answer for want of a model, and the ways out. */
export interface Trouble {
  kind: 'server' | 'missing';
  title: string;
  text: string;
  /** Exact commands, for a terminal on the computer the model server runs on. */
  commands: string[];
  /** Installed models that could answer instead. Empty when the answer model is not what is missing. */
  choices: InstalledModel[];
  /** A saved choice that is installed and waits for a restart. */
  waiting: string | null;
}

/** Null when nothing is wrong, and when the service itself does not answer: the window says that separately. */
export function modelTrouble(state: Models | null): Trouble | null {
  const service = state?.service;
  if (!state || !service) return null;
  const where = service.remote ? `the computer at ${service.endpoint}` : 'this computer';
  if (!service.reachable) {
    return {
      kind: 'server', title: 'The model server is not answering.',
      text: `${service.error ?? 'It cannot be reached.'} Kivon looks for it on ${where}${service.endpoint && !service.remote ? ` (${service.endpoint})` : ''}. Start Ollama there, or change the address under Settings, Model, Advanced.`,
      commands: service.remote ? [] : ['ollama serve'], choices: [], waiting: null,
    };
  }
  const { model, embed_model } = service.current;
  const answer = !installed(service.models, model);
  const search = !installed(service.models, embed_model);
  if (!answer && !search) return null;
  const choices = answer ? answering(service.models) : [];
  const saved = state.saved?.model;
  const waiting = answer && saved && saved !== model && installed(service.models, saved) ? saved : null;
  const there = service.remote ? ` on ${where}` : '';
  return {
    kind: 'missing',
    title: answer ? `The model ${model} is not installed${there}.` : `The search model ${embed_model} is not installed${there}.`,
    text: [
      answer ? (choices.length ? 'Kivon cannot answer until it has one. Choose an installed model, or download this one.' : 'Kivon cannot answer until it has one. No other installed model can answer: download it.')
        : 'Kivon cannot search your documents or add new ones without it. Download it.',
      answer && search ? `The search model ${embed_model}, which reads your documents, is missing too.` : '',
    ].filter(Boolean).join(' '),
    commands: [answer ? model : '', search ? embed_model : ''].filter(Boolean).map(name => `ollama pull ${name}`),
    choices, waiting,
  };
}
