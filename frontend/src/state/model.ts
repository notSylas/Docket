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
