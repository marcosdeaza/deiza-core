/** Small synthesized cues for dictation: «pim pim pim» rising when the mic opens, two falling
 *  notes when it closes. WebAudio only, no files; silent if audio output is unavailable. */
let ctx: AudioContext | null = null;

export function chime(kind: 'start' | 'stop') {
  try {
    const Ctx = (window as any).AudioContext || (window as any).webkitAudioContext;
    if (!Ctx) return;
    ctx = ctx || new Ctx();
    const ac = ctx!;
    void ac.resume?.();
    const notes = kind === 'start' ? [880, 1174.66, 1567.98] : [1174.66, 880];
    const gap = kind === 'start' ? 0.085 : 0.09;
    const t0 = ac.currentTime + 0.01;
    notes.forEach((f, i) => {
      const at = t0 + i * gap;
      const osc = ac.createOscillator();
      const g = ac.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(f, at);
      g.gain.setValueAtTime(0.0001, at);
      g.gain.exponentialRampToValueAtTime(0.07, at + 0.008);
      g.gain.exponentialRampToValueAtTime(0.0001, at + 0.12);
      osc.connect(g).connect(ac.destination);
      osc.start(at);
      osc.stop(at + 0.14);
    });
  } catch { /* no audio output */ }
}
