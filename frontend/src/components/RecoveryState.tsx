export function RecoveryState({ problem }: { problem: string }) {
  return (
    <div className="recovery" role="alert">
      <h1 className="headline">Kivon is not running</h1>
      <p>Close this window and open Kivon again from the applications menu. This window also connects by itself as soon as Kivon is running.</p>
      <details>
        <summary>Details</summary>
        {problem && <p>{problem}</p>}
        <p>Installed copy, in a terminal:</p>
        <code>docket-desktop</code>
        <p>From a source checkout:</p>
        <code>./docket start --ui web</code>
      </details>
    </div>
  );
}
