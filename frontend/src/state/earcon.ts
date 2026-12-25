// Short notes so that nobody has to watch the window: rising when the microphone opens, falling when it closes, and a
// low double note when something did not work. Reminders are sounded by the window program.
let audio: AudioContext | undefined;

const NOTES = { open: [523, 784], close: [659, 440], error: [220, 220] };

/** `prime` only readies the sound output, from a click, so that the first note is not lost. */
export function earcon(kind: keyof typeof NOTES | 'prime') {
  try {
    audio ??= new AudioContext();
    void audio.resume();
    if (kind === 'prime') return;
    const start = audio.currentTime;
    NOTES[kind].forEach((frequency, i) => {
      const tone = audio!.createOscillator(), gain = audio!.createGain(), at = start + i * (kind === 'error' ? 0.14 : 0.07);
      tone.frequency.value = frequency;
      gain.gain.setValueAtTime(0, at);
      gain.gain.linearRampToValueAtTime(0.06, at + 0.01);
      gain.gain.exponentialRampToValueAtTime(0.001, at + 0.11);
      tone.connect(gain).connect(audio!.destination);
      tone.start(at);
      tone.stop(at + 0.12);
    });
  } catch { /* a computer with no way to play it just stays quiet */ }
}
