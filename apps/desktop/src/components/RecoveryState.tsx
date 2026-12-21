export function RecoveryState({ problem }: { problem: string }) {
  return (
    <div className="recovery" role="alert">
      <p>{problem} Waiting for it. If Docket was not started by its launcher, close this window and run:</p>
      <code>app/docket.sh start --demo --ui web --data /var/tmp/docket-renaissance</code>
    </div>
  );
}
