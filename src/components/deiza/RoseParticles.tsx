import { useEffect, useRef } from 'react';
import { ROSE_D } from '@/lib/roseGeometry';

/**
 * rose particles v1 — how Deiza Image paints. While the image is being made, a swarm of pigment
 * motes spirals in and gathers into the Deiza rose, which then breathes; when the picture arrives
 * every mote takes the colour of one spot of it and flies there, the mosaic closes and the real
 * image comes through (ChatMessage fades this canvas out over it).
 *
 * Positions are a pure function of the time since the server started the image, so the forge
 * (while generating) and the reveal (another component, mounted when the image lands) continue
 * the very same motion without a jump.
 */

// The forge leaves its clock (and swarm size) here for the reveal that follows it.
let lastClock = { started: 0, seen: 0, n: 0 };

type RGB = [number, number, number];
// Deep wine, garnet, rose, warm gold and cream sparks (weights add up to 1).
const PALETTE: Array<{ c: RGB; w: number; spark: boolean }> = [
  { c: [128, 30, 44], w: 0.24, spark: false },
  { c: [186, 64, 80], w: 0.3, spark: false },
  { c: [222, 122, 132], w: 0.22, spark: false },
  { c: [228, 168, 120], w: 0.14, spark: true },
  { c: [250, 236, 224], w: 0.1, spark: true },
];
const REVEAL_MS = 1700;

const rng = (seed: number) => () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
const ease = (k: number) => (k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);

/** Points on the strokes of the logo (a line drawing) in unit coordinates, -0.5..0.5. */
function rosePoints(count: number, rand: () => number): Float32Array {
  const N = 160;
  const c = document.createElement('canvas');
  c.width = c.height = N;
  const x = c.getContext('2d', { willReadFrequently: true });
  const out = new Float32Array(count * 2);
  if (!x) return out;
  x.scale(N / 100, N / 100);
  x.fill(new Path2D(ROSE_D), 'evenodd');
  const a = x.getImageData(0, 0, N, N).data;
  const inside = (i: number, j: number) => i >= 0 && j >= 0 && i < N && j < N && a[(j * N + i) * 4 + 3] > 127;
  const edge: number[] = [], body: number[] = [];
  for (let j = 0; j < N; j++) for (let i = 0; i < N; i++) {
    if (!inside(i, j)) continue;
    (inside(i - 1, j) && inside(i + 1, j) && inside(i, j - 1) && inside(i, j + 1) ? body : edge).push(i, j);
  }
  for (let k = 0; k < count; k++) {
    const src = (rand() < 0.3 && edge.length) || !body.length ? edge : body;
    const p = Math.floor(rand() * (src.length / 2)) * 2;
    out[k * 2] = (src[p] + rand()) / N - 0.5;
    out[k * 2 + 1] = (src[p + 1] + rand()) / N - 0.5;
  }
  return out;
}

/** A soft round glow, drawn once and stamped behind the bright motes. */
function glowSprite(): HTMLCanvasElement {
  const s = document.createElement('canvas');
  s.width = s.height = 32;
  const g = s.getContext('2d')!;
  const r = g.createRadialGradient(16, 16, 0, 16, 16, 16);
  r.addColorStop(0, 'rgba(255,226,214,0.9)');
  r.addColorStop(0.35, 'rgba(236,140,140,0.32)');
  r.addColorStop(1, 'rgba(236,140,140,0)');
  g.fillStyle = r;
  g.fillRect(0, 0, 32, 32);
  return s;
}

/** Colour of each cell of an aspect-ratio grid, with the image cropped like object-cover. */
function sampleImage(img: HTMLImageElement, gw: number, gh: number, ratio: number): Uint8ClampedArray | null {
  try {
    const c = document.createElement('canvas');
    c.width = gw; c.height = gh;
    const x = c.getContext('2d', { willReadFrequently: true });
    if (!x || !img.naturalWidth) return null;
    const ir = img.naturalWidth / img.naturalHeight;
    let sw = img.naturalWidth, sh = img.naturalHeight, sx = 0, sy = 0;
    if (ir > ratio) { sw = sh * ratio; sx = (img.naturalWidth - sw) / 2; } else { sh = sw / ratio; sy = (img.naturalHeight - sh) / 2; }
    x.drawImage(img, sx, sy, sw, sh, 0, 0, gw, gh);
    return x.getImageData(0, 0, gw, gh).data;  // throws if the image is cross-origin
  } catch {
    return null;
  }
}

interface RoseParticlesProps {
  /** Epoch seconds when the server started the image (forge) */
  started?: number;
  /** Image to reveal: the swarm continues the forge's motion, then becomes this picture */
  reveal?: string;
  /** Called once the mosaic has closed (or right away if it cannot be drawn) */
  onRevealed?: () => void;
  className?: string;
}

const RoseParticles = ({ started, reveal, onRevealed, className = '' }: RoseParticlesProps) => {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const revealedRef = useRef(onRevealed);
  revealedRef.current = onRevealed;

  useEffect(() => {
    const canvas = canvasRef.current;
    const wrap = canvas?.parentElement;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !wrap || !ctx) { revealedRef.current?.(); return; }

    let done = false;
    const finish = () => { if (!done) { done = true; revealedRef.current?.(); } };
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

    // Clock: the forge's own start, or (for a reveal) the forge that just ended. Without one the
    // swarm starts already gathered into the rose.
    const now0 = Date.now();
    const follows = !!reveal && now0 - lastClock.seen < 6000 && lastClock.started > 0;
    const t0 = !reveal ? (started ? started * 1000 : now0) : follows ? lastClock.started : now0 - 30000;
    const rand = rng(Math.floor(t0 / 1000) % 100000 + 7);

    // Swarm size from the viewport, not from the box being laid out right now: the reveal must
    // rebuild exactly the forge's motes (same count, same random draw) to continue its motion.
    const n = follows && lastClock.n ? lastClock.n : window.innerWidth < 640 ? 1100 : 1600;
    const home = rosePoints(n, rand);
    const r0 = new Float32Array(n), ph = new Float32Array(n), w = new Float32Array(n), size = new Float32Array(n);
    const jit = new Float32Array(n), tw = new Float32Array(n), col = new Uint8Array(n);
    const ARMS = 3;
    for (let i = 0; i < n; i++) {
      r0[i] = 0.22 + Math.pow(rand(), 0.7) * 0.78;
      ph[i] = (Math.floor(rand() * ARMS) / ARMS) * Math.PI * 2 + r0[i] * 2.4 + (rand() - 0.5) * 0.7;
      w[i] = 0.35 + rand() * 0.25;
      jit[i] = rand() * Math.PI * 2;
      tw[i] = 0.8 + rand() * 2.2;
      let pick = rand(), k = 0;
      while (k < PALETTE.length - 1 && (pick -= PALETTE[k].w) > 0) k++;
      col[i] = k;
      size[i] = (PALETTE[k].spark ? 1.1 : 0.8) + rand() * 1.1;
    }
    const glow = glowSprite();
    const dark = document.documentElement.classList.contains('dark');
    const ground = dark ? 'rgb(20,9,12)' : 'rgb(38,16,21)';
    const trail = dark ? 'rgba(20,9,12,0.32)' : 'rgba(38,16,21,0.32)';

    let W = 0, H = 0, dpr = 1;
    const resize = () => {
      const r = wrap.getBoundingClientRect();
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      const nw = Math.max(1, Math.round(r.width * dpr)), nh = Math.max(1, Math.round(r.height * dpr));
      if (nw === W && nh === H) return;  // the observer's first call must not wipe the warm-up trails
      W = nw; H = nh;
      canvas.width = W; canvas.height = H;
      ctx.fillStyle = ground;
      ctx.fillRect(0, 0, W, H);
    };
    resize();

    // Where mote i is at t seconds into the forge (pixels).
    const px = new Float32Array(n), py = new Float32Array(n), pa = new Float32Array(n);
    const place = (t: number) => {
      const cx = W / 2, cy = H / 2;
      const R = 0.5 * Math.hypot(W, H);
      const S = 0.66 * Math.min(W, H);
      // Swirl for the first seconds, the rose is crisp by ~8 s (images take 15-30 s).
      const s = 1 - Math.exp(-Math.max(0, t) / 6);
      const g = s * s * (3 - 2 * s);
      const mix = 0.995 * (1 - Math.pow(1 - g, 2.2));
      const breathe = 1 + 0.025 * Math.sin(t * 1.25);
      const sway = 0.06 * Math.sin(t * 0.35) * g;
      const cs = Math.cos(sway), sn = Math.sin(sway);
      const fadeIn = Math.min(1, t / 0.9);
      for (let i = 0; i < n; i++) {
        const rr = r0[i] * (1 - 0.7 * g) * R;
        const th = ph[i] + w[i] * t * (1.5 - r0[i]);
        const ox = cx + Math.cos(th) * rr, oy = cy + Math.sin(th) * rr * 0.9;
        const ux = home[i * 2] * breathe, uy = home[i * 2 + 1] * breathe;
        const hx = cx + (ux * cs - uy * sn) * S + Math.sin(t * 1.9 + jit[i]) * 1.2 * dpr;
        const hy = cy + (ux * sn + uy * cs) * S + Math.cos(t * 1.6 + jit[i]) * 1.2 * dpr;
        px[i] = ox + (hx - ox) * mix;
        py[i] = oy + (hy - oy) * mix;
        const tws = Math.sin(t * tw[i] + jit[i]);
        // Once gathered, a pulse of light runs out along the petals from the centre.
        const pulse = Math.pow(Math.max(0, Math.sin(t * 1.5 - Math.hypot(home[i * 2], home[i * 2 + 1]) * 11)), 6) * g;
        pa[i] = fadeIn * Math.min(1, 0.35 + 0.4 * tws * tws + 0.6 * pulse);
      }
      return g;
    };

    const drawForge = (t: number) => {
      const g = place(t);
      ctx.globalCompositeOperation = 'source-over';
      ctx.globalAlpha = 1;
      ctx.fillStyle = trail;
      ctx.fillRect(0, 0, W, H);
      // A warm core that brightens as the rose gathers.
      const cx = W / 2, cy = H / 2, m = Math.min(W, H);
      const core = ctx.createRadialGradient(cx, cy, 0, cx, cy, m * 0.42);
      core.addColorStop(0, `rgba(200,70,86,${(0.05 + 0.1 * g * (0.8 + 0.2 * Math.sin(t * 1.25))).toFixed(3)})`);
      core.addColorStop(1, 'rgba(200,70,86,0)');
      ctx.fillStyle = core;
      ctx.fillRect(0, 0, W, H);
      ctx.globalCompositeOperation = 'lighter';
      for (let i = 0; i < n; i++) {
        const p = PALETTE[col[i]];
        const sz = size[i] * dpr;
        if (p.spark) {
          ctx.globalAlpha = pa[i] * 0.35;
          ctx.drawImage(glow, px[i] - sz * 3, py[i] - sz * 3, sz * 6, sz * 6);
        }
        ctx.globalAlpha = pa[i];
        ctx.fillStyle = `rgb(${p.c[0]},${p.c[1]},${p.c[2]})`;
        ctx.fillRect(px[i] - sz / 2, py[i] - sz / 2, sz, sz);
      }
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = 'source-over';
    };

    // Reveal state: start positions, target cell and colour per mote.
    let rv: null | { at: number; sx: Float32Array; sy: Float32Array; sa: Float32Array; cell: Uint32Array; delay: Float32Array;
      bend: Float32Array; rgb: Uint8ClampedArray; gw: number; gh: number } = null;
    const startReveal = (img: HTMLImageElement) => {
      const ratio = W / H;
      const gw = Math.max(4, Math.floor(Math.sqrt(n * ratio)));
      const gh = Math.max(4, Math.floor(n / gw));
      const rgb = sampleImage(img, gw, gh, ratio);
      if (!rgb) { finish(); return; }
      const t = (Date.now() - t0) / 1000;
      place(t);
      const cx = W / 2, cy = H / 2;
      // Motes unfold radially: sorted by angle around the centre, mapped onto cells sorted the same way.
      const cells = gw * gh;
      const byAngle = Array.from({ length: n }, (_, i) => i).sort((a, b) => Math.atan2(py[a] - cy, px[a] - cx) - Math.atan2(py[b] - cy, px[b] - cx));
      const cellAngle = (c: number) => Math.atan2(((Math.floor(c / gw) + 0.5) / gh - 0.5) * H, ((c % gw + 0.5) / gw - 0.5) * W);
      const cellOrder = Array.from({ length: cells }, (_, c) => c).sort((a, b) => cellAngle(a) - cellAngle(b));
      const cell = new Uint32Array(n), delay = new Float32Array(n), bend = new Float32Array(n);
      const sx = Float32Array.from(px), sy = Float32Array.from(py), sa = Float32Array.from(pa);
      for (let k = 0; k < n; k++) {
        const i = byAngle[k];
        // cells <= n, so stepping k * cells / n visits every cell at least once
        const c = cellOrder[Math.min(cells - 1, Math.floor((k * cells) / n))];
        cell[i] = c;
        const dx = (c % gw + 0.5) / gw - 0.5, dy = (Math.floor(c / gw) + 0.5) / gh - 0.5;
        delay[i] = Math.min(0.42, Math.hypot(dx, dy) * 0.55 + rand() * 0.08);
        bend[i] = (0.12 + rand() * 0.16) * (rand() < 0.85 ? 1 : -1);
      }
      rv = { at: performance.now(), sx, sy, sa, cell, delay, bend, rgb, gw, gh };
    };

    const drawReveal = (now: number) => {
      if (!rv) return;
      const u = (now - rv.at) / REVEAL_MS;
      const cw = W / rv.gw, ch = H / rv.gh;
      ctx.globalCompositeOperation = 'source-over';
      ctx.globalAlpha = 1;
      ctx.fillStyle = u < 0.7 ? trail : ground;
      ctx.fillRect(0, 0, W, H);
      // The forge's warm core and glows stay lit until the motes leave, so nothing dims first.
      if (u < 0.6) {
        const m = Math.min(W, H);
        const core = ctx.createRadialGradient(W / 2, H / 2, 0, W / 2, H / 2, m * 0.42);
        core.addColorStop(0, `rgba(200,70,86,${(0.15 * (1 - u / 0.6)).toFixed(3)})`);
        core.addColorStop(1, 'rgba(200,70,86,0)');
        ctx.fillStyle = core;
        ctx.fillRect(0, 0, W, H);
      }
      for (let i = 0; i < n; i++) {
        const k = Math.min(1, Math.max(0, (u - rv.delay[i]) / 0.58));
        const e = ease(k);
        const c = rv.cell[i];
        const tx = ((c % rv.gw) + 0.5) * cw, ty = (Math.floor(c / rv.gw) + 0.5) * ch;
        // Swing around the centre on the way, like petals opening.
        const mx = tx - rv.sx[i], my = ty - rv.sy[i];
        const arc = Math.sin(Math.PI * e) * rv.bend[i];
        const x = rv.sx[i] + mx * e - my * arc;
        const y = rv.sy[i] + my * e + mx * arc;
        const p = PALETTE[col[i]].c;
        const q = c * 4;
        const r = Math.round(p[0] + (rv.rgb[q] - p[0]) * e);
        const gg = Math.round(p[1] + (rv.rgb[q + 1] - p[1]) * e);
        const b = Math.round(p[2] + (rv.rgb[q + 2] - p[2]) * e);
        const sw = size[i] * dpr + (cw * 1.08 - size[i] * dpr) * e * e;
        const sh = size[i] * dpr + (ch * 1.08 - size[i] * dpr) * e * e;
        ctx.globalCompositeOperation = e < 0.5 ? 'lighter' : 'source-over';
        if (e < 0.6 && PALETTE[col[i]].spark) {
          const gs = size[i] * dpr * 6;
          ctx.globalAlpha = rv.sa[i] * 0.35 * (1 - e / 0.6);
          ctx.drawImage(glow, x - gs / 2, y - gs / 2, gs, gs);
        }
        ctx.globalAlpha = rv.sa[i] + (1 - rv.sa[i]) * e;
        ctx.fillStyle = `rgb(${r},${gg},${b})`;
        ctx.fillRect(x - sw / 2, y - sh / 2, sw, sh);
      }
      ctx.globalCompositeOperation = 'source-over';
      ctx.globalAlpha = 1;
      // A thin line of light crosses as the mosaic locks into place.
      if (u > 0.55 && u < 1.15) {
        const y = ((u - 0.55) / 0.6) * (H * 1.3) - H * 0.15;
        const band = ctx.createLinearGradient(0, y - H * 0.1, 0, y + H * 0.1);
        band.addColorStop(0, 'rgba(255,214,190,0)');
        band.addColorStop(0.5, 'rgba(255,214,190,0.22)');
        band.addColorStop(1, 'rgba(255,214,190,0)');
        ctx.globalCompositeOperation = 'screen';  // brightens the picture instead of greying it
        ctx.fillStyle = band;
        ctx.fillRect(0, 0, W, H);
        ctx.globalCompositeOperation = 'source-over';
      }
      if (u >= 1) finish();
    };

    let visible = true;
    const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting; });
    io.observe(wrap);
    const ro = new ResizeObserver(() => { resize(); if (reduce) drawForge(60); });
    ro.observe(wrap);

    let raf = 0, last = 0, stopAt = 0;
    const loop = (now: number) => {
      raf = requestAnimationFrame(loop);
      if (stopAt && now > stopAt) { cancelAnimationFrame(raf); return; }
      if (!rv && (!visible || document.hidden || now - last < 33)) return;  // ~30 fps while it gathers
      last = now;
      if (rv) {
        drawReveal(now);
        if (done && !stopAt) stopAt = now + 1200;  // keep the mosaic while the canvas fades out
      } else {
        drawForge((Date.now() - t0) / 1000);
        if (!reveal) lastClock = { started: t0, seen: Date.now(), n };
      }
    };

    let fallback: ReturnType<typeof setTimeout> | undefined;
    let img: HTMLImageElement | null = null;
    if (reduce) {
      drawForge(60);
      if (reveal) finish();
    } else {
      // Paint the last half second at once so a fresh canvas starts with its trails (no dim frame
      // when the reveal takes over from the forge, or when you come back to a chat mid-image).
      const tNow = (Date.now() - t0) / 1000;
      for (let k = 15; k >= 0; k--) drawForge(Math.max(0, tNow - k * 0.033));
      raf = requestAnimationFrame(loop);
      if (reveal) {
        img = new Image();
        img.decoding = 'async';
        img.onload = () => { if (!done) startReveal(img!); };
        img.onerror = finish;
        img.src = reveal;
        fallback = setTimeout(finish, 25000);  // never keep a picture behind the swarm
      }
    }
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      io.disconnect();
      if (fallback) clearTimeout(fallback);
      if (img) { img.onload = null; img.onerror = null; }
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reveal]);

  return <canvas ref={canvasRef} className={`absolute inset-0 w-full h-full ${className}`} aria-hidden="true" />;
};

export default RoseParticles;
