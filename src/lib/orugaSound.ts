/**
 * Sounds for la oruga, synthesized with WebAudio (no files), in the same soft family as chime.ts.
 * Petals are plucks on a major pentatonic that climb with the streak, the golden blossom rings a
 * little arpeggio, and a crash is a falling note followed by the body popping into petals.
 * Muting is remembered on the device. Silent if audio output is unavailable.
 */
let ctx: AudioContext | null = null;
let master: GainNode | null = null;
let noise: AudioBuffer | null = null;

const MUTE_KEY = 'deiza_oruga_muted';
const PENTA = [0, 2, 4, 7, 9];
const BASE = 523.25; // C5

export const isOrugaMuted = () => {
  try { return localStorage.getItem(MUTE_KEY) === '1'; } catch { return false; }
};

export const setOrugaMuted = (muted: boolean) => {
  try { localStorage.setItem(MUTE_KEY, muted ? '1' : '0'); } catch { /* private mode */ }
};

function audio(): AudioContext | null {
  if (isOrugaMuted()) return null;
  try {
    const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctx) return null;
    if (!ctx) {
      ctx = new Ctx();
      master = ctx.createGain();
      master.gain.value = 0.85;
      master.connect(ctx.destination);
    }
    if (ctx.state === 'suspended') void ctx.resume();
    return ctx;
  } catch {
    return null;
  }
}

/** Call from a tap or key press so the audio is allowed to start (iOS needs a gesture). */
export const unlockOrugaSound = () => { audio(); };

/** Step on the pentatonic: 0 = C5, 5 = C6, ... */
const note = (step: number) => BASE * 2 ** ((Math.floor(step / 5) * 12 + PENTA[((step % 5) + 5) % 5]) / 12);

interface ToneOpts { type?: OscillatorType; vol?: number; glide?: number; attack?: number }

function tone(ac: AudioContext, freq: number, at: number, dur: number, { type = 'sine', vol = 0.08, glide, attack = 0.006 }: ToneOpts = {}) {
  const osc = ac.createOscillator();
  const g = ac.createGain();
  osc.type = type;
  osc.frequency.setValueAtTime(freq, at);
  if (glide) osc.frequency.exponentialRampToValueAtTime(glide, at + dur);
  g.gain.setValueAtTime(0.0001, at);
  g.gain.exponentialRampToValueAtTime(vol, at + attack);
  g.gain.exponentialRampToValueAtTime(0.0001, at + dur);
  osc.connect(g).connect(master!);
  osc.start(at);
  osc.stop(at + dur + 0.02);
}

function thump(ac: AudioContext, at: number, vol: number) {
  if (!noise) {
    noise = ac.createBuffer(1, Math.floor(ac.sampleRate * 0.2), ac.sampleRate);
    const d = noise.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / d.length);
  }
  const src = ac.createBufferSource();
  src.buffer = noise;
  const lp = ac.createBiquadFilter();
  lp.type = 'lowpass';
  lp.frequency.setValueAtTime(900, at);
  lp.frequency.exponentialRampToValueAtTime(120, at + 0.18);
  const g = ac.createGain();
  g.gain.setValueAtTime(vol, at);
  g.gain.exponentialRampToValueAtTime(0.0001, at + 0.2);
  src.connect(lp).connect(g).connect(master!);
  src.start(at);
}

const play = (fn: (ac: AudioContext, t: number) => void) => {
  const ac = audio();
  if (!ac) return;
  try { fn(ac, ac.currentTime + 0.005); } catch { /* ignore */ }
};

export const orugaSound = {
  /** First move: two soft notes. */
  start: () => play((ac, t) => {
    tone(ac, note(0), t, 0.12, { vol: 0.05 });
    tone(ac, note(2), t + 0.07, 0.14, { vol: 0.05 });
  }),

  /** A petal: bubble pop + pluck that climbs the scale with the streak. */
  eat: (combo: number) => play((ac, t) => {
    const step = Math.min(combo - 1, 11);
    tone(ac, 320, t, 0.045, { vol: 0.05, glide: 980 });
    tone(ac, note(step), t + 0.012, 0.2, { vol: 0.085 });
    tone(ac, note(step + 5), t + 0.012, 0.09, { type: 'triangle', vol: 0.02 });
    if (combo >= 3) {
      // streak sparkle on top
      [7, 9, 10].forEach((s, i) => tone(ac, note(step + s), t + 0.07 + i * 0.045, 0.09, { vol: 0.03 }));
    }
  }),

  /** The golden blossom appears. */
  bloom: () => play((ac, t) => {
    tone(ac, note(10), t, 0.18, { vol: 0.03 });
    tone(ac, note(12), t + 0.06, 0.22, { vol: 0.025 });
  }),

  /** The golden blossom is eaten. */
  bonus: () => play((ac, t) => {
    [5, 7, 9, 10, 12].forEach((s, i) => {
      tone(ac, note(s), t + i * 0.055, 0.26, { vol: 0.06 });
      tone(ac, note(s + 5), t + i * 0.055, 0.12, { type: 'triangle', vol: 0.015 });
    });
  }),

  /** Hit the wall or itself. */
  crash: (newBest: boolean) => play((ac, t) => {
    thump(ac, t, 0.12);
    tone(ac, 330, t, 0.45, { type: 'triangle', vol: 0.09, glide: 105 });
    if (newBest) {
      [0, 4, 7, 10].forEach((s, i) => tone(ac, note(s + 2), t + 0.85 + i * 0.09, 0.3, { vol: 0.06 }));
    }
  }),

  /** One segment bursting into petals (i = how many have burst before). */
  pop: (i: number) => play((ac, t) => {
    tone(ac, Math.max(260, 620 - i * 12), t, 0.05, { vol: 0.03, glide: 1100 });
  }),
};
