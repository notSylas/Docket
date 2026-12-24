export function RecoveryState({ problem }: { problem: string }) {
  return (
    <div className="recovery" role="alert">
      <p>{problem} Waiting for it. If Docket was not started by its launcher, close this window and start Docket from the application menu, or run:</p>
      <code>docket-desktop</code>
      <p>From a source checkout:</p>
      <code>./docket start --ui web</code>
    </div>
  );
}
