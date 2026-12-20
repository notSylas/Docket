import { KeyboardIcon, MicIcon, StopIcon } from './icons.tsx';

export function FloatingDock({ busy, onStop, onType }: { busy: boolean; onStop: () => void; onType: () => void }) {
  return (
    <>
      <div className="dock" role="toolbar" aria-label="Response controls">
        <button onClick={onStop} disabled={!busy} title="Stop response (Esc)" aria-label="Stop response"><StopIcon /></button>
        <button className="main" disabled title="Voice is not connected in this version" aria-label="Voice, unavailable"><MicIcon /></button>
        <button onClick={onType} title="Type a request" aria-label="Type a request"><KeyboardIcon /></button>
      </div>
      <div className="caption">Voice not connected · Microphone off</div>
    </>
  );
}
