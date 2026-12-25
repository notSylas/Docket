// Two short notes so that nobody has to watch the window: rising when the microphone opens, falling when it closes.
let audio: AudioContext | undefined;

export function earcon(open: boolean) {
  try {
    audio ??= new AudioContext();
    void audio.resume();
    const start = audio.currentTime;
    (open ? [523, 784] : [659, 440]).forEach((frequency, i) => {
      const tone = audio!.createOscillator(), gain = audio!.createGain(), at = start + i * 0.07;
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
