import { useCallback, useEffect, useRef, useState } from 'react';
import type { CSSProperties, PointerEvent as ReactPointerEvent } from 'react';
import { Pause, Play, RotateCcw, Volume2, VolumeX, X } from 'lucide-react';
import RoseParticles from './RoseParticles';
import { isOrugaMuted, orugaSound, setOrugaMuted, unlockOrugaSound } from '@/lib/orugaSound';

/**
 * image forge v2 + la oruga — the frame of an image or video that Deiza is making.
 *
 * It has the exact shape of the media that is coming (the backend fixes the aspect ratio before
 * generating). Inside, a swarm of pigment motes spirals into the Deiza rose (rose particles v1),
 * and while waiting the user can play "la oruga" (an easter egg: tap the frame or press an arrow key;
 * it also lives full screen at /worm): a caterpillar that eats pigment petals. It is
 * drawn by hand on a canvas in the Deiza palette (wine, garnet, rose, gold, cream), moves smoothly
 * between cells, swallows (a bulge travels down the body and the eaten colour becomes a new tail
 * segment), and now and then a golden pollen worth three appears for a few seconds.
 */

const RATIOS: Record<string, number> = {
  '1:1': 1, '2:3': 2 / 3, '3:2': 3 / 2, '3:4': 3 / 4, '4:3': 4 / 3, '4:5': 4 / 5,
  '5:4': 5 / 4, '9:16': 9 / 16, '16:9': 16 / 9, '21:9': 21 / 9,
};
export const aspectValue = (aspect?: string) => RATIOS[aspect || ''] || 1;

/** The box a generated image takes in the chat: shared by the forge and the final image. */
export const imageBoxStyle = (aspect?: string): CSSProperties => {
  const r = aspectValue(aspect);
  return { aspectRatio: String(r), width: `min(100%, 28rem, calc(60vh * ${r.toFixed(4)}))` };
};

/** Wine ground under the particle swarm (both themes: the motes glow on dark). */
export const PARTICLE_GROUND = 'rgb(28,12,16)';

export const pigmentGround = (dark: boolean) => dark
  ? 'radial-gradient(60% 55% at 28% 30%, hsl(354 52% 40% / .9), transparent 70%), radial-gradient(55% 60% at 75% 70%, hsl(30 45% 52% / .55), transparent 72%), radial-gradient(50% 50% at 60% 25%, hsl(354 48% 62% / .45), transparent 70%), hsl(20 12% 9%)'
  : 'radial-gradient(60% 55% at 28% 30%, hsl(354 50% 40% / .55), transparent 70%), radial-gradient(55% 60% at 75% 70%, hsl(30 50% 60% / .55), transparent 72%), radial-gradient(50% 50% at 60% 25%, hsl(354 48% 62% / .35), transparent 70%), hsl(35 28% 92%)';

// ─── la oruga ────────────────────────────────────────────────────────────────

type Dir = 'U' | 'D' | 'L' | 'R';
type Pt = { x: number; y: number };
type RGB = [number, number, number];
type Phase = 'ready' | 'run' | 'paused' | 'over';

const OPPOSITE: Record<Dir, Dir> = { U: 'D', D: 'U', L: 'R', R: 'L' };
const DELTA: Record<Dir, Pt> = { U: { x: 0, y: -1 }, D: { x: 0, y: 1 }, L: { x: -1, y: 0 }, R: { x: 1, y: 0 } };
const BEST_KEY = 'deiza_forge_snake_best';

// Same family as the rose particles.
const WINE: RGB = [128, 30, 44];
const GARNET: RGB = [186, 64, 80];
const ROSE: RGB = [222, 122, 132];
const CORAL: RGB = [214, 116, 96];
const GOLD: RGB = [236, 184, 116];
const CREAM: RGB = [250, 236, 224];
const INK: RGB = [36, 11, 16];
const PETAL_TONES: RGB[] = [GARNET, ROSE, CORAL, GARNET, ROSE, WINE];

const DISPLAY_FONT = '"Playfair Display Variable", "Playfair Display", Georgia, serif';

const clamp01 = (v: number) => (v < 0 ? 0 : v > 1 ? 1 : v);
const mix = (a: RGB, b: RGB, t: number): RGB => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
const shade = (c: RGB, k: number): RGB => (k >= 0 ? mix(c, [255, 255, 255], k) : mix(c, [0, 0, 0], -k));
const rgba = (c: RGB, a = 1) => `rgba(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])},${a})`;
const pick = <T,>(arr: T[]) => arr[Math.floor(Math.random() * arr.length)];

/** Square cells whose grid follows the frame's shape; `target` is roughly how many cells there are. */
function gridDims(ratio: number, target = 144): { cols: number; rows: number } {
  return {
    cols: Math.max(8, Math.round(Math.sqrt(target * ratio))),
    rows: Math.max(8, Math.round(Math.sqrt(target / ratio))),
  };
}

interface Food { x: number; y: number; tone: RGB; bonus: boolean; bornReal: number; bornClock: number; rot: number }
interface Spark { x: number; y: number; vx: number; vy: number; life: number; max: number; r: number; tone: RGB }
interface Pop { x: number; y: number; t0: number; text: string; tone: RGB; big?: boolean }
interface Ring { x: number; y: number; t0: number; tone: RGB; max: number }
/** Pollen drifting over the board, in board units (0..1) so it survives a resize. */
interface Mote { x: number; y: number; vx: number; vy: number; r: number; ph: number; a: number }

interface Game {
  body: Pt[];
  prev: Pt[];
  tones: RGB[];
  dir: Dir;
  queue: Dir[];
  food: Food;
  bonus: Food | null;
  digest: Array<{ tone: RGB; idx: number }>;
  score: number;
  eaten: number;
  phase: Phase;
  cause: 'wall' | 'self' | null;
  clock: number;
  real: number;
  lastStep: number;
  stepMs: number;
  headAngle: number;
  sparks: Spark[];
  pops: Pop[];
  rings: Ring[];
  motes: Mote[];
  hitAt: number;
  /** Eaten in quick succession: from 3 in a row each petal is worth double. */
  combo: number;
  lastEat: number;
  chompAt: number;
  /** Segments already burst into petals after a crash (tail first). */
  popped: number;
}

const COMBO_MS = 3400;

const BONUS_MS = 6500;
const stepFor = (score: number) => Math.max(92, 165 - score * 2.4);

function freeCell(cols: number, rows: number, g: Pick<Game, 'body'> & Partial<Pick<Game, 'food' | 'bonus'>>): Pt {
  const taken = new Set(g.body.map(p => `${p.x},${p.y}`));
  if (g.food) taken.add(`${g.food.x},${g.food.y}`);
  if (g.bonus) taken.add(`${g.bonus.x},${g.bonus.y}`);
  const head = g.body[0];
  const free: Pt[] = [];
  const near: Pt[] = [];
  for (let y = 0; y < rows; y++) {
    for (let x = 0; x < cols; x++) {
      if (taken.has(`${x},${y}`)) continue;
      // the top row sits under the floating HUD: only used when nothing else is free
      (y === 0 || Math.abs(x - head.x) + Math.abs(y - head.y) < 3 ? near : free).push({ x, y });
    }
  }
  const pool = free.length ? free : near;
  return pool.length ? pick(pool) : { x: 0, y: 0 };
}

function makeFood(cols: number, rows: number, g: Game | Pick<Game, 'body'>, bonus: boolean, real: number, clock: number): Food {
  const p = freeCell(cols, rows, g);
  return { ...p, tone: bonus ? GOLD : pick(PETAL_TONES), bonus, bornReal: real, bornClock: clock, rot: (Math.random() - 0.5) * 1.2 };
}

function newGame(cols: number, rows: number, real = 0): Game {
  const cy = Math.floor(rows / 2);
  const cx = Math.floor(cols / 2) - 1;
  const body = [0, 1, 2, 3].map(i => ({ x: cx - i, y: cy }));
  const g: Game = {
    body,
    prev: body.map(p => ({ ...p })),
    tones: [CREAM, ROSE, GARNET, ROSE],
    dir: 'R',
    queue: [],
    food: { x: 0, y: 0, tone: ROSE, bonus: false, bornReal: real, bornClock: 0, rot: 0 },
    bonus: null,
    digest: [],
    score: 0,
    eaten: 0,
    phase: 'ready',
    cause: null,
    clock: 0,
    real,
    lastStep: 0,
    stepMs: stepFor(0),
    headAngle: 0,
    sparks: [],
    pops: [],
    rings: [],
    motes: Array.from({ length: 18 }, () => ({
      x: Math.random(), y: Math.random(), vx: (Math.random() - 0.5) * 0.000012, vy: -0.000006 - Math.random() * 0.00001,
      r: 0.6 + Math.random() * 1.6, ph: Math.random() * Math.PI * 2, a: 0.12 + Math.random() * 0.22,
    })),
    hitAt: -1e9,
    combo: 0,
    lastEat: -1e9,
    chompAt: -1e9,
    popped: 0,
  };
  g.food = makeFood(cols, rows, g, false, real, 0);
  return g;
}

function burst(g: Game, x: number, y: number, tone: RGB, n: number, cell: number) {
  for (let i = 0; i < n; i++) {
    const a = Math.random() * Math.PI * 2;
    const v = (0.03 + Math.random() * 0.09) * (cell / 22);
    const max = 420 + Math.random() * 380;
    g.sparks.push({
      x, y, vx: Math.cos(a) * v, vy: Math.sin(a) * v - 0.02 * (cell / 22), life: max, max,
      r: cell * (0.04 + Math.random() * 0.08), tone: Math.random() < 0.3 ? CREAM : tone,
    });
  }
}

/** A rose petal pointing up, centred on 0,0, about 2s tall. */
function petalPath(ctx: CanvasRenderingContext2D, s: number) {
  ctx.beginPath();
  ctx.moveTo(0, s);
  ctx.bezierCurveTo(-s * 1.15, s * 0.25, -s * 0.95, -s * 1.0, -s * 0.28, -s * 0.95);
  ctx.quadraticCurveTo(0, -s * 0.72, s * 0.28, -s * 0.95);
  ctx.bezierCurveTo(s * 0.95, -s * 1.0, s * 1.15, s * 0.25, 0, s);
  ctx.closePath();
}

const isTyping = (t: EventTarget | null) => {
  const el = t as HTMLElement | null;
  return !!el && (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT' || el.tagName === 'SELECT' || el.isContentEditable);
};

const KEY_DIR: Record<string, Dir> = {
  arrowup: 'U', w: 'U', arrowdown: 'D', s: 'D', arrowleft: 'L', a: 'L', arrowright: 'R', d: 'R',
};

interface OrugaProps {
  /** Shape of the board: width / height of the frame it fills. */
  ratio: number;
  /** Roughly how many cells the board has (more on a full page). */
  cells?: number;
  es: boolean;
  /** What the server is doing and for how long: shown in the HUD while the game covers the frame. */
  status?: string;
  elapsed?: number;
  /** Direction of the key that opened the game: it starts moving that way at once. */
  initialDir?: Dir;
  /** Without it there is no close button and Escape pauses (the /worm page). */
  onClose?: () => void;
}

export const OrugaGame = ({ ratio, cells = 144, es, status, elapsed, initialDir, onClose }: OrugaProps) => {
  const [{ cols, rows }] = useState(() => gridDims(ratio, cells));
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const sizeRef = useRef({ w: 0, h: 0, dpr: 1 });
  const gameRef = useRef<Game>(newGame(cols, rows));
  const swipeRef = useRef<{ x: number; y: number; id: number; moved: boolean } | null>(null);
  const reducedMotion = useRef(typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
  const [touch] = useState(() => typeof window !== 'undefined' && !!window.matchMedia?.('(pointer: coarse)').matches);

  const [phase, setPhaseState] = useState<Phase>('ready');
  const [score, setScore] = useState(0);
  const [best, setBest] = useState<number>(() => {
    try { return Number(localStorage.getItem(BEST_KEY) || '0') || 0; } catch { return 0; }
  });
  const bestRef = useRef(best);
  const bestAtStart = useRef(best);
  const [record, setRecord] = useState(false);
  const [cause, setCause] = useState<'wall' | 'self' | null>(null);
  const [narrow, setNarrow] = useState(false);
  const [tiny, setTiny] = useState(false);
  const [muted, setMuted] = useState(isOrugaMuted);
  const toggleMute = useCallback(() => {
    setMuted(m => { setOrugaMuted(!m); if (m) unlockOrugaSound(); return !m; });
  }, []);

  const setPhase = useCallback((p: Phase) => {
    gameRef.current.phase = p;
    setPhaseState(p);
  }, []);

  const restart = useCallback(() => {
    gameRef.current = newGame(cols, rows, gameRef.current.real);
    bestAtStart.current = bestRef.current;
    setScore(0);
    setRecord(false);
    setCause(null);
    setPhaseState('ready');
  }, [cols, rows]);

  const steer = useCallback((next: Dir) => {
    const g = gameRef.current;
    if (g.phase === 'over') return;
    if (g.phase === 'ready') {
      if (next === OPPOSITE[g.dir]) {
        g.body.reverse();
        g.prev = g.body.map(p => ({ ...p }));
      }
      g.dir = next;
      g.queue = [];
      g.headAngle = Math.atan2(DELTA[next].y, DELTA[next].x);
      // First step comes quickly so the key feels answered.
      g.lastStep = g.clock - g.stepMs * 0.65;
      setPhase('run');
      orugaSound.start();
      return;
    }
    if (g.phase === 'paused') setPhase('run');
    const planned = g.queue.length ? g.queue[g.queue.length - 1] : g.dir;
    if (next === planned || next === OPPOSITE[planned]) return;
    if (g.queue.length < 2) g.queue.push(next);
  }, [setPhase]);

  const togglePause = useCallback(() => {
    const g = gameRef.current;
    if (g.phase === 'run') setPhase('paused');
    else if (g.phase === 'paused') setPhase('run');
    else if (g.phase === 'ready') steer(g.dir);
  }, [setPhase, steer]);

  // Opened with an arrow key: go that way straight away.
  useEffect(() => {
    if (initialDir) steer(initialDir);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Keyboard
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isTyping(e.target) || e.metaKey || e.ctrlKey || e.altKey) return;
      const k = e.key.toLowerCase();
      const g = gameRef.current;
      unlockOrugaSound();
      if (k === 'm') { e.preventDefault(); toggleMute(); return; }
      if (KEY_DIR[k]) { e.preventDefault(); steer(KEY_DIR[k]); return; }
      if (k === ' ' || k === 'enter' || k === 'p') {
        e.preventDefault();
        if (g.phase === 'over') { if (k !== 'p') restart(); }
        else togglePause();
        return;
      }
      if (k === 'escape') {
        e.preventDefault();
        if (onClose) onClose();
        else if (g.phase !== 'over') togglePause();
      }
    };
    window.addEventListener('keydown', onKey, { passive: false });
    return () => window.removeEventListener('keydown', onKey);
  }, [steer, restart, togglePause, onClose, toggleMute]);

  // Pause when the tab goes to the background.
  useEffect(() => {
    const onVis = () => { if (document.hidden && gameRef.current.phase === 'run') setPhase('paused'); };
    document.addEventListener('visibilitychange', onVis);
    return () => document.removeEventListener('visibilitychange', onVis);
  }, [setPhase]);

  // Canvas size
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const measure = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 3);
      const w = Math.max(80, Math.round(rect.width));
      const h = Math.max(80, Math.round(rect.height));
      sizeRef.current = { w, h, dpr };
      setNarrow(w < 400);
      setTiny(w < 300);
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(canvas);
    return () => ro.disconnect();
  }, []);

  // Simulation + drawing
  useEffect(() => {
    let raf = 0;
    let last = performance.now();
    let drawFailed = false;

    const cellSize = () => {
      const { w, h } = sizeRef.current;
      return Math.min(w / cols, h / rows);
    };

    const step = () => {
      const g = gameRef.current;
      if (g.queue.length) g.dir = g.queue.shift()!;
      const d = DELTA[g.dir];
      const head = { x: g.body[0].x + d.x, y: g.body[0].y + d.y };

      // Swallowed petals travel one segment per step; when one reaches the tail, the body grows.
      for (const q of g.digest) q.idx++;
      const growAt = g.digest.findIndex(q => q.idx >= g.body.length - 1);
      const grow = growAt >= 0;

      const solid = grow ? g.body : g.body.slice(0, -1);
      const wall = head.x < 0 || head.x >= cols || head.y < 0 || head.y >= rows;
      const self = !wall && solid.some(p => p.x === head.x && p.y === head.y);
      if (wall || self) {
        g.prev = g.body.map(p => ({ ...p }));
        g.cause = wall ? 'wall' : 'self';
        g.hitAt = g.real;
        orugaSound.crash(bestAtStart.current > 0 && g.score > bestAtStart.current);
        setCause(g.cause);
        setPhase('over');
        return;
      }

      g.prev = g.body.map(p => ({ ...p }));
      // Pollen shed by the tail while it walks.
      if (!reducedMotion.current && Math.random() < 0.7) {
        const tl = g.body[g.body.length - 1];
        const c0 = cellSize();
        const { w: w0, h: h0 } = sizeRef.current;
        const tx = (w0 - c0 * cols) / 2 + (tl.x + 0.5) * c0;
        const ty = (h0 - c0 * rows) / 2 + (tl.y + 0.5) * c0;
        g.sparks.push({ x: tx + (Math.random() - 0.5) * c0 * 0.4, y: ty + (Math.random() - 0.5) * c0 * 0.4,
          vx: (Math.random() - 0.5) * 0.01, vy: -0.012 - Math.random() * 0.01, life: 700, max: 700,
          r: c0 * (0.04 + Math.random() * 0.04), tone: g.tones[g.tones.length - 1] ?? ROSE });
      }
      const next = [head, ...g.body];
      if (grow) {
        g.tones.push(g.digest[growAt].tone);
        g.digest.splice(growAt, 1);
      } else {
        next.pop();
      }
      g.body = next;

      const cell = cellSize();
      const { w, h } = sizeRef.current;
      const ox = (w - cell * cols) / 2;
      const oy = (h - cell * rows) / 2;
      const at = (p: Pt) => ({ x: ox + (p.x + 0.5) * cell, y: oy + (p.y + 0.5) * cell });

      const eat = (f: Food, base: number) => {
        g.combo = g.clock - g.lastEat < COMBO_MS ? g.combo + 1 : 1;
        g.lastEat = g.clock;
        g.chompAt = g.real;
        const points = base * (g.combo >= 3 ? 2 : 1);
        if (f.bonus) orugaSound.bonus(); else orugaSound.eat(g.combo);
        g.score += points;
        g.digest.push({ tone: f.bonus ? GOLD : f.tone, idx: 0 });
        const c = at(f);
        burst(g, c.x, c.y, f.tone, (f.bonus ? 26 : 14) + Math.min(16, g.combo * 3), cell);
        g.rings.push({ x: c.x, y: c.y, t0: g.real, tone: f.bonus ? GOLD : f.tone, max: f.bonus ? 2.6 : 1.7 + Math.min(1.2, g.combo * 0.2) });
        g.pops.push({ x: c.x, y: c.y, t0: g.real, text: `+${points}`, tone: f.bonus || g.combo >= 3 ? GOLD : CREAM });
        if (g.combo >= 3) g.pops.push({ x: c.x, y: c.y - cell * 0.7, t0: g.real + 90, text: `${es ? 'racha' : 'streak'} ×${g.combo}`, tone: GOLD, big: true });
        setScore(g.score);
        if (g.score > bestRef.current) {
          bestRef.current = g.score;
          setBest(g.score);
          try { localStorage.setItem(BEST_KEY, String(g.score)); } catch { /* private mode */ }
          if (bestAtStart.current > 0) setRecord(true);
        }
        g.stepMs = stepFor(g.score);
      };

      if (head.x === g.food.x && head.y === g.food.y) {
        eat(g.food, 1);
        g.eaten++;
        g.food = makeFood(cols, rows, g, false, g.real, g.clock);
        if (g.eaten % 5 === 0 && !g.bonus) { g.bonus = makeFood(cols, rows, g, true, g.real, g.clock); orugaSound.bloom(); }
      } else if (g.bonus && head.x === g.bonus.x && head.y === g.bonus.y) {
        eat(g.bonus, 3);
        g.bonus = null;
      }
    };

    const draw = () => {
      const canvas = canvasRef.current;
      const ctx = canvas?.getContext('2d');
      if (!canvas || !ctx) return;
      const g = gameRef.current;
      const { w, h, dpr } = sizeRef.current;
      const cell = Math.min(w / cols, h / rows);
      const bw = cell * cols;
      const bh = cell * rows;
      const ox = (w - bw) / 2;
      const oy = (h - bh) / 2;
      const t = g.real;
      const running = g.phase === 'run';
      const p = g.phase === 'run' || g.phase === 'paused' ? clamp01((g.clock - g.lastStep) / g.stepMs) : 1;
      const smooth = p * p * (3 - 2 * p);

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      const dead0 = g.phase === 'over';

      // Hit: short shake.
      const sinceHit = t - g.hitAt;
      if (g.phase === 'over' && sinceHit < 380 && !reducedMotion.current) {
        const k = 1 - sinceHit / 380;
        ctx.translate((Math.random() - 0.5) * cell * 0.4 * k, (Math.random() - 0.5) * cell * 0.4 * k);
      }

      // Board: the whole frame is the wine sheet; the playing area is the checker inside it.
      const r0 = Math.min(10, cell * 0.28);
      ctx.fillStyle = 'rgb(26,10,16)';
      ctx.fillRect(0, 0, w, h);
      const edge = Math.min(ox, oy) > 2;
      ctx.save();
      ctx.beginPath();
      if (edge) ctx.roundRect(ox, oy, bw, bh, r0); else ctx.rect(ox, oy, bw, bh);
      ctx.clip();
      ctx.fillStyle = 'rgb(36,14,21)';
      ctx.fillRect(ox, oy, bw, bh);
      ctx.fillStyle = 'rgba(255,236,228,0.035)';
      for (let y = 0; y < rows; y++) {
        for (let x = (y & 1); x < cols; x += 2) ctx.fillRect(ox + x * cell, oy + y * cell, cell, cell);
      }
      const vignette = ctx.createRadialGradient(ox + bw / 2, oy + bh * 0.42, Math.min(bw, bh) * 0.25, ox + bw / 2, oy + bh / 2, Math.max(bw, bh) * 0.78);
      vignette.addColorStop(0, 'rgba(120,40,56,0.10)');
      vignette.addColorStop(1, 'rgba(0,0,0,0.30)');
      ctx.fillStyle = vignette;
      ctx.fillRect(ox, oy, bw, bh);

      // Streak glow: the board warms up while the caterpillar is on a roll.
      const onRoll = g.combo >= 3 && g.clock - g.lastEat < COMBO_MS && !dead0;
      if (onRoll) {
        const k = 1 - (g.clock - g.lastEat) / COMBO_MS;
        const warm = ctx.createRadialGradient(ox + bw / 2, oy + bh / 2, Math.min(bw, bh) * 0.3, ox + bw / 2, oy + bh / 2, Math.max(bw, bh) * 0.75);
        warm.addColorStop(0, 'rgba(236,184,116,0)');
        warm.addColorStop(1, `rgba(236,184,116,${0.16 * k * (0.75 + 0.25 * Math.sin(t / 140))})`);
        ctx.fillStyle = warm;
        ctx.fillRect(ox, oy, bw, bh);
      }

      // Drifting pollen
      for (const m of g.motes) {
        const tw = 0.6 + 0.4 * Math.sin(t / 700 + m.ph);
        ctx.fillStyle = `rgba(250,226,200,${m.a * tw})`;
        ctx.beginPath();
        ctx.arc(ox + m.x * bw, oy + m.y * bh, m.r * Math.max(1, cell / 36), 0, Math.PI * 2);
        ctx.fill();
      }

      // Shockwaves from each bite
      for (const rg of g.rings) {
        const k = clamp01((t - rg.t0) / 520);
        const e = 1 - Math.pow(1 - k, 3);
        ctx.strokeStyle = rgba(rg.tone, 0.55 * (1 - k));
        ctx.lineWidth = Math.max(1, cell * 0.09 * (1 - k));
        ctx.beginPath();
        ctx.arc(rg.x, rg.y, cell * (0.35 + rg.max * e), 0, Math.PI * 2);
        ctx.stroke();
      }

      // Petal
      const f = g.food;
      {
        const fx = ox + (f.x + 0.5) * cell;
        const fy = oy + (f.y + 0.5) * cell;
        const appear = clamp01((t - f.bornReal) / 260);
        const pop = appear < 1 ? 1 - Math.pow(1 - appear, 3) + Math.sin(appear * Math.PI) * 0.25 : 1;
        const s = cell * 0.44 * pop * (1 + 0.035 * Math.sin(t / 320));
        // falls in from above with a little bounce, spinning
        const fall = reducedMotion.current ? 1 : clamp01((t - f.bornReal) / 480);
        const c1 = 1.70158, c3 = c1 + 1;
        const land = 1 + c3 * Math.pow(fall - 1, 3) + c1 * Math.pow(fall - 1, 2);
        const drop = (1 - land) * cell * 1.6;
        const bob = (reducedMotion.current ? 0 : Math.sin(t / 520 + f.x) * cell * 0.035) - drop;
        const glow = ctx.createRadialGradient(fx, fy, 0, fx, fy, cell * 0.9);
        glow.addColorStop(0, rgba(f.tone, 0.30 * appear));
        glow.addColorStop(1, rgba(f.tone, 0));
        ctx.fillStyle = glow;
        ctx.fillRect(fx - cell, fy - cell, cell * 2, cell * 2);
        ctx.save();
        ctx.translate(fx, fy + bob);
        ctx.rotate(f.rot + Math.sin(t / 900 + f.x) * 0.16 + (1 - fall) * 2.4);
        // contact shadow
        ctx.save();
        ctx.translate(s * 0.08, s * 0.22);
        petalPath(ctx, s);
        ctx.fillStyle = 'rgba(0,0,0,0.28)';
        ctx.fill();
        ctx.restore();
        petalPath(ctx, s);
        const pg = ctx.createLinearGradient(-s * 0.4, -s, s * 0.4, s);
        pg.addColorStop(0, rgba(shade(f.tone, 0.45)));
        pg.addColorStop(0.55, rgba(f.tone));
        pg.addColorStop(1, rgba(shade(f.tone, -0.18)));
        ctx.fillStyle = pg;
        ctx.fill();
        ctx.strokeStyle = rgba(shade(f.tone, -0.55), 0.7);
        ctx.lineWidth = Math.max(1, s * 0.07);
        ctx.lineJoin = 'round';
        ctx.stroke();
        // vein + sheen
        ctx.lineCap = 'round';
        ctx.strokeStyle = rgba(shade(f.tone, -0.4), 0.4);
        ctx.lineWidth = Math.max(0.8, s * 0.05);
        ctx.beginPath();
        ctx.moveTo(0, s * 0.8);
        ctx.quadraticCurveTo(s * 0.06, 0, 0, -s * 0.55);
        ctx.stroke();
        ctx.strokeStyle = 'rgba(255,250,244,0.6)';
        ctx.lineWidth = Math.max(1, s * 0.09);
        ctx.beginPath();
        ctx.moveTo(-s * 0.62, -s * 0.2);
        ctx.quadraticCurveTo(-s * 0.6, -s * 0.72, -s * 0.3, -s * 0.8);
        ctx.stroke();
        ctx.restore();
      }

      // Golden blossom (worth 3, fades away)
      if (g.bonus) {
        const b = g.bonus;
        const left = 1 - (g.clock - b.bornClock) / BONUS_MS;
        if (left <= 0) {
          g.bonus = null;
        } else {
          const bx = ox + (b.x + 0.5) * cell;
          const by = oy + (b.y + 0.5) * cell;
          const appear = clamp01((t - b.bornReal) / 300);
          const flicker = left < 0.25 ? 0.55 + 0.45 * Math.abs(Math.sin(t / 90)) : 1;
          const a = appear * flicker;
          const glow = ctx.createRadialGradient(bx, by, 0, bx, by, cell * 1.15);
          glow.addColorStop(0, rgba(GOLD, 0.45 * a));
          glow.addColorStop(1, rgba(GOLD, 0));
          ctx.fillStyle = glow;
          ctx.fillRect(bx - cell * 1.2, by - cell * 1.2, cell * 2.4, cell * 2.4);
          ctx.save();
          ctx.translate(bx, by);
          ctx.globalAlpha = a;
          ctx.rotate(reducedMotion.current ? 0 : t / 2400);
          const pr = cell * 0.2 * (0.6 + 0.4 * appear);
          for (let i = 0; i < 5; i++) {
            const ang = (i / 5) * Math.PI * 2;
            ctx.save();
            ctx.rotate(ang);
            ctx.beginPath();
            ctx.ellipse(0, -pr * 1.05, pr * 0.62, pr * 0.95, 0, 0, Math.PI * 2);
            const lg = ctx.createLinearGradient(0, -pr * 2, 0, 0);
            lg.addColorStop(0, rgba(shade(GOLD, 0.5)));
            lg.addColorStop(1, rgba(GOLD));
            ctx.fillStyle = lg;
            ctx.fill();
            ctx.strokeStyle = rgba(shade(GOLD, -0.5), 0.75);
            ctx.lineWidth = Math.max(1, cell * 0.03);
            ctx.stroke();
            ctx.restore();
          }
          ctx.beginPath();
          ctx.arc(0, 0, pr * 0.55, 0, Math.PI * 2);
          ctx.fillStyle = rgba(shade(CORAL, -0.1));
          ctx.fill();
          ctx.strokeStyle = rgba(shade(GOLD, -0.55), 0.8);
          ctx.stroke();
          ctx.restore();
          // timer
          ctx.strokeStyle = rgba(shade(GOLD, 0.2), 0.75 * a);
          ctx.lineWidth = Math.max(1.5, cell * 0.055);
          ctx.lineCap = 'round';
          ctx.beginPath();
          ctx.arc(bx, by, cell * 0.5, -Math.PI / 2, -Math.PI / 2 + left * Math.PI * 2);
          ctx.stroke();
        }
      }

      // Body positions, interpolated between steps.
      const n = g.body.length;
      const pos = g.body.map((cur, i) => {
        const from = g.prev[i] ?? g.prev[g.prev.length - 1];
        const k = g.phase === 'over' ? 1 : smooth;
        return { x: ox + (from.x + (cur.x - from.x) * k + 0.5) * cell, y: oy + (from.y + (cur.y - from.y) * k + 0.5) * cell };
      });
      const crawl = running ? t : g.clock; // legs and waves move only while it walks
      const radius = (i: number) => {
        if (i === 0) return cell * 0.6;
        const fromTail = n - 1 - i;
        const taper = fromTail === 0 ? 0.68 : fromTail === 1 ? 0.82 : fromTail === 2 ? 0.93 : 1;
        const wave = 1 + 0.045 * Math.sin(crawl / 130 - i * 0.9) + (running ? 0 : 0.02 * Math.sin(t / 600 - i * 0.5));
        let bulge = 0;
        for (const q of g.digest) {
          const at = q.idx + (running ? smooth : 1);
          bulge = Math.max(bulge, 1 - Math.abs(i - at));
        }
        return cell * 0.5 * taper * wave * (1 + 0.22 * Math.max(0, bulge));
      };
      const tangent = (i: number) => {
        const a = pos[Math.max(0, i - 1)];
        const b = pos[Math.min(n - 1, i + 1)];
        let dx = a.x - b.x;
        let dy = a.y - b.y;
        const len = Math.hypot(dx, dy);
        if (len < 0.001) { dx = DELTA[g.dir].x; dy = DELTA[g.dir].y; return { x: dx, y: dy }; }
        return { x: dx / len, y: dy / len };
      };
      const dead = g.phase === 'over';
      const DEAD: RGB = [104, 84, 90];
      const toneOf = (i: number): RGB => {
        let c = g.tones[i] ?? ROSE;
        for (const q of g.digest) {
          const at = q.idx + (running ? smooth : 1);
          const k = Math.max(0, 1 - Math.abs(i - at));
          if (k > 0) c = mix(c, q.tone, k * 0.6);
        }
        return dead ? mix(c, DEAD, 0.5) : c;
      };
      const outline = rgba(dead ? shade(DEAD, -0.55) : shade(WINE, -0.55));
      const lw = Math.max(1.25, cell * 0.05);

      // After a crash the caterpillar bursts into petals, tail first, the head last.
      if (dead && !reducedMotion.current) {
        while (g.popped < n && t - g.hitAt > 420 + g.popped * 55) {
          const i = n - 1 - g.popped;
          burst(g, pos[i].x, pos[i].y, g.tones[i] ?? ROSE, i === 0 ? 22 : 9, cell);
          orugaSound.pop(g.popped);
          g.popped++;
        }
      }
      const shown = dead ? n - g.popped : n;
      if (shown <= 0) { /* everything has burst */ }

      // Soft contact shadow (one union path so it does not stack up)
      ctx.fillStyle = 'rgba(0,0,0,0.30)';
      ctx.beginPath();
      for (let i = shown - 1; i >= 0; i--) {
        const r = radius(i);
        ctx.moveTo(pos[i].x + r * 0.06 + r, pos[i].y + r * 0.26);
        ctx.arc(pos[i].x + r * 0.06, pos[i].y + r * 0.26, r, 0, Math.PI * 2);
      }
      ctx.fill();

      // Little feet
      ctx.fillStyle = outline;
      for (let i = shown - 1; i >= 1; i--) {
        const r = radius(i);
        const tg = tangent(i);
        const nx = -tg.y;
        const ny = tg.x;
        for (const side of [1, -1]) {
          const sw = Math.sin(crawl / 85 + i * 1.7 + (side > 0 ? 0 : Math.PI)) * r * 0.22;
          ctx.beginPath();
          ctx.ellipse(pos[i].x + nx * side * r * 0.92 + tg.x * sw, pos[i].y + ny * side * r * 0.92 + tg.y * sw, r * 0.2, r * 0.15, Math.atan2(ny, nx), 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // Spine: a continuous outline-coloured body under the beads, so turns never show gaps.
      ctx.strokeStyle = outline;
      ctx.lineWidth = cell * 0.78 + lw * 2;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      if (shown > 1) {
        ctx.beginPath();
        ctx.moveTo(pos[shown - 1].x, pos[shown - 1].y);
        for (let i = shown - 2; i >= 0; i--) ctx.lineTo(pos[i].x, pos[i].y);
        ctx.stroke();
      }

      // Segments, tail first: flat colour, crisp outline, one highlight and a cream spot.
      for (let i = shown - 1; i >= 1; i--) {
        const r = radius(i);
        const c = toneOf(i);
        const { x, y } = pos[i];
        const gr = ctx.createLinearGradient(x, y - r, x, y + r);
        gr.addColorStop(0, rgba(shade(c, 0.22)));
        gr.addColorStop(0.55, rgba(c));
        gr.addColorStop(1, rgba(shade(c, -0.16)));
        ctx.fillStyle = gr;
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = outline;
        ctx.lineWidth = lw;
        ctx.stroke();
        // highlight
        ctx.fillStyle = 'rgba(255,250,245,0.38)';
        ctx.beginPath();
        ctx.ellipse(x - r * 0.3, y - r * 0.42, r * 0.3, r * 0.17, -0.5, 0, Math.PI * 2);
        ctx.fill();
        // spot
        ctx.fillStyle = rgba(dead ? shade(DEAD, 0.4) : CREAM, 0.55);
        ctx.beginPath();
        ctx.arc(x + r * 0.22, y + r * 0.2, r * 0.13, 0, Math.PI * 2);
        ctx.fill();
      }

      // Head
      if (shown > 0) {
        const chomp = clamp01((t - g.chompAt) / 240);
        const r = radius(0) * (1 + (chomp < 1 ? 0.16 * Math.sin(chomp * Math.PI) : 0));
        const { x, y } = pos[0];
        const target = Math.atan2(DELTA[g.dir].y, DELTA[g.dir].x);
        let diff = target - g.headAngle;
        while (diff > Math.PI) diff -= Math.PI * 2;
        while (diff < -Math.PI) diff += Math.PI * 2;
        g.headAngle += diff * 0.28;

        // Eyes look at the nearest thing to eat.
        const goal = g.bonus ?? g.food;
        const gx = ox + (goal.x + 0.5) * cell - x;
        const gy = oy + (goal.y + 0.5) * cell - y;
        const look = Math.atan2(gy, gx) - g.headAngle;

        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(g.headAngle);

        // antennae
        const wob = reducedMotion.current ? 0 : Math.sin(t / 210) * r * 0.1;
        ctx.strokeStyle = outline;
        ctx.lineWidth = Math.max(1.25, r * 0.1);
        ctx.lineCap = 'round';
        for (const s of [1, -1]) {
          const tipX = r * 1.0 + wob * s * 0.5;
          const tipY = s * (r * 1.18 + wob);
          ctx.beginPath();
          ctx.moveTo(r * 0.15, s * r * 0.5);
          ctx.quadraticCurveTo(r * 0.5, s * r * 1.05, tipX, tipY);
          ctx.stroke();
          ctx.fillStyle = rgba(dead ? mix(ROSE, DEAD, 0.5) : ROSE);
          ctx.beginPath();
          ctx.arc(tipX, tipY, r * 0.2, 0, Math.PI * 2);
          ctx.fill();
          ctx.lineWidth = lw;
          ctx.stroke();
          ctx.lineWidth = Math.max(1.25, r * 0.1);
        }

        const headTone = dead ? mix(CREAM, [160, 140, 140], 0.4) : CREAM;
        const hg = ctx.createRadialGradient(-r * 0.25, -r * 0.35, r * 0.1, 0, 0, r);
        hg.addColorStop(0, rgba(shade(headTone, 0.6)));
        hg.addColorStop(0.65, rgba(headTone));
        hg.addColorStop(1, rgba(shade(headTone, -0.1)));
        ctx.fillStyle = hg;
        ctx.beginPath();
        ctx.arc(0, 0, r, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = outline;
        ctx.lineWidth = lw;
        ctx.stroke();

        // blush
        ctx.fillStyle = rgba(ROSE, dead ? 0.2 : 0.5);
        for (const s of [1, -1]) {
          ctx.beginPath();
          ctx.ellipse(r * 0.2, s * r * 0.64, r * 0.18, r * 0.12, 0, 0, Math.PI * 2);
          ctx.fill();
        }

        // eyes
        const blink = !dead && (t % 3900) < 130 ? 0.12 : 1;
        for (const s of [1, -1]) {
          const ex = r * 0.34;
          const ey = s * r * 0.3;
          if (dead) {
            ctx.strokeStyle = rgba(INK);
            ctx.lineWidth = Math.max(1.25, r * 0.1);
            const k = r * 0.13;
            ctx.beginPath();
            ctx.moveTo(ex - k, ey - k); ctx.lineTo(ex + k, ey + k);
            ctx.moveTo(ex + k, ey - k); ctx.lineTo(ex - k, ey + k);
            ctx.stroke();
            continue;
          }
          ctx.fillStyle = 'rgb(255,253,250)';
          ctx.beginPath();
          ctx.ellipse(ex, ey, r * 0.24, r * 0.24 * blink, 0, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = rgba(INK, 0.55);
          ctx.lineWidth = Math.max(1, r * 0.05);
          ctx.stroke();
          if (blink === 1) {
            const px = ex + Math.cos(look) * r * 0.08;
            const py = ey + Math.sin(look) * r * 0.08;
            ctx.fillStyle = rgba(INK);
            ctx.beginPath();
            ctx.arc(px, py, r * 0.14, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = 'rgba(255,255,255,0.95)';
            ctx.beginPath();
            ctx.arc(px + r * 0.045, py - r * 0.05, r * 0.05, 0, Math.PI * 2);
            ctx.fill();
          }
        }

        // mouth opens when a petal is close
        const hc = g.body[0];
        const near = [g.food, g.bonus].some(fd => fd && Math.abs(fd.x - hc.x) + Math.abs(fd.y - hc.y) <= 2);
        if (!dead && chomp < 1) {
          ctx.fillStyle = rgba(shade(WINE, -0.35));
          ctx.beginPath();
          ctx.ellipse(r * 0.7, 0, r * 0.18 * (1 - chomp * 0.6), r * Math.max(0.04, 0.3 * Math.sin(chomp * Math.PI)), 0, 0, Math.PI * 2);
          ctx.fill();
        } else if (!dead && near && running) {
          ctx.fillStyle = rgba(shade(WINE, -0.35));
          ctx.beginPath();
          ctx.ellipse(r * 0.72, 0, r * 0.12, r * 0.18, 0, 0, Math.PI * 2);
          ctx.fill();
        } else {
          ctx.strokeStyle = rgba(shade(WINE, -0.25), 0.9);
          ctx.lineWidth = Math.max(1, r * 0.08);
          ctx.beginPath();
          ctx.arc(r * 0.58, 0, r * 0.17, dead ? Math.PI * 0.65 : -Math.PI * 0.35, dead ? Math.PI * 1.35 : Math.PI * 0.35);
          ctx.stroke();
        }
        ctx.restore();
      }

      // Sparks
      ctx.globalCompositeOperation = 'lighter';
      for (const s of g.sparks) {
        const k = s.life / s.max;
        ctx.fillStyle = rgba(s.tone, 0.9 * k);
        ctx.beginPath();
        ctx.arc(s.x, s.y, s.r * (0.4 + 0.6 * k), 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalCompositeOperation = 'source-over';

      // +1
      for (const pp of g.pops) {
        if (t < pp.t0) continue;
        const k = clamp01((t - pp.t0) / (pp.big ? 1000 : 760));
        const grow = pp.big ? 0.85 + 0.25 * Math.sin(Math.min(1, k * 3) * Math.PI) : 1;
        ctx.font = `italic 600 ${Math.round(cell * (pp.big ? 0.5 : 0.55) * grow)}px ${DISPLAY_FONT}`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        const py = Math.max(oy + cell * 1.2, pp.y - cell * 0.55 - k * cell * 0.8);
        const half = ctx.measureText(pp.text).width / 2 + cell * 0.15;
        const px = Math.min(ox + bw - half, Math.max(ox + half, pp.x));
        ctx.lineWidth = Math.max(2, cell * 0.08);
        ctx.strokeStyle = `rgba(30,8,14,${0.7 * (1 - k * k)})`;
        ctx.strokeText(pp.text, px, py);
        ctx.fillStyle = rgba(pp.tone, 1 - k * k);
        ctx.fillText(pp.text, px, py);
      }

      // Hit flash
      if (dead && sinceHit < 420) {
        ctx.fillStyle = rgba(ROSE, 0.22 * (1 - sinceHit / 420));
        ctx.fillRect(ox, oy, bw, bh);
      }
      ctx.restore();
      ctx.strokeStyle = 'rgba(255,228,218,0.12)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(ox + 0.5, oy + 0.5, bw - 1, bh - 1, r0);
      ctx.stroke();
    };

    const frame = (now: number) => {
      const dt = Math.min(50, now - last);
      last = now;
      const g = gameRef.current;
      g.real += dt;
      if (g.phase === 'run') {
        g.clock += dt;
        let guard = 0;
        while (g.phase === 'run' && g.clock - g.lastStep >= g.stepMs && guard++ < 3) {
          g.lastStep += g.stepMs;
          step();
        }
      }
      for (const s of g.sparks) {
        s.x += s.vx * dt;
        s.y += s.vy * dt;
        s.vy += 0.00012 * dt;
        s.vx *= 0.985;
        s.life -= dt;
      }
      g.sparks = g.sparks.filter(s => s.life > 0);
      g.pops = g.pops.filter(pp => g.real - pp.t0 < (pp.big ? 1000 : 760));
      g.rings = g.rings.filter(rg => g.real - rg.t0 < 520);
      if (!reducedMotion.current) {
        for (const m of g.motes) {
          m.x += m.vx * dt * 4; m.y += m.vy * dt * 4;
          if (m.y < -0.02) { m.y = 1.02; m.x = Math.random(); }
          if (m.x < -0.02) m.x = 1.02; else if (m.x > 1.02) m.x = -0.02;
        }
      }
      // A drawing error must never stop the loop (the game would freeze).
      if (sizeRef.current.w > 0) {
        try { draw(); } catch (err) {
          // unwind any save() the failed frame left open (restore on an empty stack does nothing)
          const c = canvasRef.current?.getContext('2d');
          for (let i = 0; i < 8; i++) c?.restore();
          if (!drawFailed) { drawFailed = true; console.error('oruga draw', err); }
        }
      }
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [cols, rows, setPhase, es]);

  // Swipe (touch and mouse drag). Turns as soon as the finger has travelled, no need to lift it.
  const onPointerDown = (e: ReactPointerEvent) => {
    unlockOrugaSound();
    if ((e.target as HTMLElement).closest('button')) return;
    swipeRef.current = { x: e.clientX, y: e.clientY, id: e.pointerId, moved: false };
  };
  const onPointerMove = (e: ReactPointerEvent) => {
    const s = swipeRef.current;
    if (!s || s.id !== e.pointerId) return;
    const dx = e.clientX - s.x;
    const dy = e.clientY - s.y;
    if (Math.max(Math.abs(dx), Math.abs(dy)) < 22) return;
    steer(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? 'R' : 'L') : (dy > 0 ? 'D' : 'U'));
    swipeRef.current = { x: e.clientX, y: e.clientY, id: e.pointerId, moved: true };
  };
  const onPointerUp = (e: ReactPointerEvent) => {
    const s = swipeRef.current;
    swipeRef.current = null;
    if (!s || s.id !== e.pointerId || s.moved) return;
    const g = gameRef.current;
    if (g.phase === 'ready' || g.phase === 'paused') togglePause();
  };

  const glass = 'bg-[rgba(18,7,11,0.5)] backdrop-blur-md border border-white/[0.08]';
  const iconBtn = `w-8 h-8 grid place-items-center rounded-full ${glass} text-white/70 hover:text-white hover:bg-[rgba(18,7,11,0.8)] transition-colors`;
  const causeText = cause === 'wall'
    ? (es ? 'Contra la pared' : 'Hit the wall')
    : (es ? 'Se ha enredado' : 'Tangled up');
  const veil = 'absolute inset-0 flex flex-col items-center justify-center text-center px-4';

  return (
    <div
      className="absolute inset-0 z-10 touch-none select-none animate-in fade-in zoom-in-[0.98] duration-300"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={() => { swipeRef.current = null; }}
    >
      <canvas ref={canvasRef} className="absolute inset-0 w-full h-full block" aria-label={es ? 'Juego de la oruga' : 'Caterpillar game'} />

      {/* HUD, floating over the board */}
      <div className="absolute top-2.5 left-2.5 right-2.5 z-10 flex items-center justify-between gap-2 pointer-events-none">
        <div className={`inline-flex items-baseline gap-2.5 h-8 px-3.5 rounded-full shrink-0 whitespace-nowrap ${glass}`}>
          <span key={score} className="self-center font-display text-[20px] leading-none text-[hsl(30_45%_95%)] tabular-nums animate-in zoom-in-150 duration-300">{score}</span>
          <span className="self-center font-body text-[9.5px] uppercase tracking-[0.18em] text-white/40">
            {es ? 'récord' : 'best'} <span className="text-white/75 tabular-nums tracking-normal">{best}</span>
          </span>
        </div>
        <div className="flex items-center gap-1.5 min-w-0 pointer-events-auto">
          {status !== undefined && !tiny && (
            <span className={`inline-flex items-center gap-1.5 min-w-0 h-8 px-3 rounded-full ${glass} text-white/70 font-body text-[10.5px] pointer-events-none`} title={status} aria-live="polite">
              <span className="w-1.5 h-1.5 rounded-full bg-[hsl(354_60%_66%)] animate-pulse shrink-0" />
              {!narrow && <span className="truncate max-w-[9rem]">{status}</span>}
              {elapsed !== undefined && <span className="tabular-nums text-white/50">{elapsed}s</span>}
            </span>
          )}
          <button type="button" onClick={(e) => { e.stopPropagation(); toggleMute(); }} className={iconBtn}
            title={muted ? (es ? 'Activar sonido (M)' : 'Sound on (M)') : (es ? 'Silenciar (M)' : 'Mute (M)')}
            aria-label={muted ? (es ? 'Activar sonido' : 'Sound on') : (es ? 'Silenciar' : 'Mute')} aria-pressed={muted}>
            {muted ? <VolumeX className="w-3.5 h-3.5" /> : <Volume2 className="w-3.5 h-3.5" />}
          </button>
          {(phase === 'run' || phase === 'paused') && (
            <button type="button" onClick={togglePause} className={iconBtn}
              title={phase === 'paused' ? (es ? 'Seguir' : 'Resume') : (es ? 'Pausa' : 'Pause')}
              aria-label={phase === 'paused' ? (es ? 'Seguir' : 'Resume') : (es ? 'Pausa' : 'Pause')}>
              {phase === 'paused' ? <Play className="w-3.5 h-3.5 translate-x-[1px]" /> : <Pause className="w-3.5 h-3.5" />}
            </button>
          )}
          {onClose && (
            <button type="button" onClick={(e) => { e.stopPropagation(); onClose(); }} className={iconBtn}
              title={es ? 'Cerrar juego' : 'Close game'} aria-label={es ? 'Cerrar juego' : 'Close game'}>
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>

      {phase === 'ready' && (
        <div className="absolute inset-x-0 bottom-[10%] flex flex-col items-center text-center pointer-events-none animate-in fade-in slide-in-from-bottom-2 duration-500">
          <p className="font-display italic text-[19px] text-[hsl(30_40%_94%)] drop-shadow-[0_1px_8px_rgba(0,0,0,0.6)]">
            {es ? 'La oruga tiene hambre' : 'The caterpillar is hungry'}
          </p>
          <p className="mt-1 font-body text-[11.5px] tracking-wide text-white/55">
            {touch ? (es ? 'Desliza para moverla' : 'Swipe to move it') : (es ? 'Flechas o WASD para moverla' : 'Arrows or WASD to move it')}
          </p>
        </div>
      )}

      {phase === 'paused' && (
        <div className={`${veil} bg-[rgba(14,5,8,0.5)] backdrop-blur-[2px] animate-in fade-in duration-200`}>
          <p className="font-display italic text-[20px] text-[hsl(30_40%_95%)]">{es ? 'En pausa' : 'Paused'}</p>
          <p className="mt-1 font-body text-[10.5px] tracking-wide text-white/50">
            {touch ? (es ? 'Toca para seguir' : 'Tap to resume') : (es ? 'Espacio para seguir' : 'Space to resume')}
          </p>
        </div>
      )}

      {phase === 'over' && (
        <div className={`${veil} bg-[rgba(14,5,8,0.5)] backdrop-blur-[1.5px] animate-in fade-in zoom-in-95 duration-300 delay-700 fill-mode-both`}>
          <p className="font-body text-[9.5px] uppercase tracking-[0.24em] text-white/45">{causeText}</p>
          <p className="mt-2 font-display text-[48px] leading-none text-[hsl(30_45%_95%)] tabular-nums">{score}</p>
          <p className="mt-2 font-body text-[11px] text-white/50">
            {record
              ? <span className="text-[hsl(32_75%_72%)]">{es ? 'Nuevo récord' : 'New best'}</span>
              : <>{es ? 'Récord' : 'Best'} <span className="text-white/75 tabular-nums">{best}</span></>}
          </p>
          <button
            type="button"
            onClick={(e) => { e.stopPropagation(); restart(); }}
            className="mt-4 inline-flex items-center gap-1.5 h-8 px-4 rounded-full bg-[hsl(354_55%_52%)] hover:bg-[hsl(354_55%_47%)] text-white font-body text-[12px] font-medium shadow-[0_8px_24px_-8px_hsl(354_60%_35%/0.9)] transition active:scale-[0.97]"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            {es ? 'Otra vez' : 'Play again'}
          </button>
          {!touch && <p className="mt-2 font-body text-[10px] text-white/35">{es ? 'o pulsa espacio' : 'or press space'}</p>}
        </div>
      )}
    </div>
  );
};

interface ImageForgeProps {
  aspect?: string;
  /** Epoch seconds when the server started (keeps the progress when you come back to the chat) */
  started?: number;
  /** Current step from the server ("Haciendo un boceto…", "Generando imagen…") */
  label?: string;
  language?: string;
  kind?: 'image' | 'video';
  className?: string;
}

const ARROW_DIR: Record<string, Dir> = { ArrowUp: 'U', ArrowDown: 'D', ArrowLeft: 'L', ArrowRight: 'R' };

const ImageForge = ({ aspect = '1:1', started, label, language = 'es', kind = 'image', className = '' }: ImageForgeProps) => {
  const startRef = useRef<number>(started ? started * 1000 : Date.now());
  const [elapsed, setElapsed] = useState(0);
  const [playing, setPlaying] = useState(false);
  const firstDir = useRef<Dir | undefined>(undefined);
  const es = !language || language.startsWith('es');

  useEffect(() => { if (started) startRef.current = started * 1000; }, [started]);

  useEffect(() => {
    const t = setInterval(() => setElapsed(Math.max(0, Math.round((Date.now() - startRef.current) / 1000))), 1000);
    setElapsed(Math.max(0, Math.round((Date.now() - startRef.current) / 1000)));
    return () => clearInterval(t);
  }, []);

  // Pressing an arrow key while waiting opens the game and starts moving that way (unless typing).
  useEffect(() => {
    if (playing) return;
    const onArrow = (e: KeyboardEvent) => {
      if (isTyping(e.target)) return;
      const d = ARROW_DIR[e.key];
      if (!d) return;
      e.preventDefault();
      unlockOrugaSound();
      firstDir.current = d;
      setPlaying(true);
    };
    window.addEventListener('keydown', onArrow, { passive: false });
    return () => window.removeEventListener('keydown', onArrow);
  }, [playing]);

  const step = label || (
    kind === 'video'
      ? (es ? 'Creando tu vídeo…' : 'Creating your video…')
      : (es ? 'Creando tu imagen…' : 'Creating your image…')
  );

  const close = useCallback(() => { firstDir.current = undefined; setPlaying(false); }, []);
  // Easter egg: nothing says so, but tapping the frame opens the game over the whole image.
  const open = () => { if (!playing) { unlockOrugaSound(); firstDir.current = undefined; setPlaying(true); } };

  return (
    <div
      className={`relative overflow-hidden rounded-2xl deiza-border deiza-shadow-lg select-none ${className}`}
      style={{ ...imageBoxStyle(aspect), background: PARTICLE_GROUND }}
      onClick={open}
      role="region"
      aria-label={es ? `Generando ${kind === 'video' ? 'un vídeo' : 'una imagen'} ${aspect}` : `Generating a ${aspect} ${kind}`}
    >
      <RoseParticles started={started ?? Math.floor(startRef.current / 1000)} />
      {!playing && (
        <>
          <span className="absolute top-3 right-3 font-body text-[10px] tracking-[0.18em] tabular-nums text-[hsl(30_30%_96%/.72)] mix-blend-difference" aria-hidden="true">
            {aspect}
          </span>
        </>
      )}

      {playing && (
        <OrugaGame ratio={aspectValue(aspect)} es={es} status={step} elapsed={elapsed} initialDir={firstDir.current} onClose={close} />
      )}

      {!playing && <div className="absolute left-3 right-3 bottom-3 z-20 flex items-center gap-2 pointer-events-none" aria-live="polite">
        <span className="inline-flex items-center gap-2 max-w-full min-w-0 pl-2.5 pr-3 py-1.5 rounded-full bg-black/55 backdrop-blur-md text-white/90 font-body text-[11.5px]">
          <span className="w-1.5 h-1.5 rounded-full bg-[hsl(354_60%_66%)] animate-pulse shrink-0" />
          <span className="truncate">{step}</span>
        </span>
        <span className="ml-auto shrink-0 px-2 py-1 rounded-full bg-black/45 backdrop-blur-md text-white/75 font-body text-[10.5px] tabular-nums">
          {elapsed}s
        </span>
      </div>}
    </div>
  );
};

export default ImageForge;
