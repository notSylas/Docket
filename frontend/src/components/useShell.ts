// The settings the window program keeps (it acts on them even when this page is not looking): the one copy of each.
import { useCallback, useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { ShellChanges, ShellSettings } from '../ipc/contract.ts';

export function useShell() {
  const [settings, setSettings] = useState<ShellSettings | null>(null);
  const [problem, setProblem] = useState('');
  const load = useCallback(() => { bridge.shellSettings().then(s => { setSettings(s); setProblem(''); }, e => setProblem(String(e))); }, []);
  useEffect(load, [load]);
  // A refused value changes nothing, so what is shown stays what is kept.
  const save = useCallback((changes: ShellChanges) => bridge.saveShellSettings(changes).then(s => { setSettings(s); setProblem(''); }, e => setProblem(String(e))), []);
  return { settings, problem, load, save };
}
export type Shell = ReturnType<typeof useShell>;
