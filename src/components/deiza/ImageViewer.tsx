import { useCallback, useEffect, useRef, useState } from 'react';
import type { PointerEvent as ReactPointerEvent, WheelEvent as ReactWheelEvent } from 'react';
import { createPortal } from 'react-dom';
import { motion } from 'framer-motion';
import { ChevronLeft, ChevronRight, Download, Minus, Plus, X } from 'lucide-react';
import { useLanguage } from '@/contexts/LanguageContext';
import { haptic, saveOrShareUrl } from '@/lib/native';

/**
 * image viewer v1 — one fullscreen viewer for every picture in the chat: photos the user sends,
 * images Deiza makes and web photos in answers.
 *
 * Zoom with the wheel (towards the cursor), pinch, double click / double tap or the buttons;
 * drag to move around a zoomed picture; swipe sideways (or arrows) between pictures of the same
 * group; swipe down, tap outside or Esc to close.
 */

export interface ViewerImage {
  src: string;
  name?: string;
}

interface ImageViewerProps {
  images: ViewerImage[];
  index?: number;
  onClose: () => void;
  downloadable?: boolean;
}

const MIN = 1;
const MAX = 6;
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
let scrollLocks = 0;
let savedOverflow = '';

const ImageViewer = ({ images, index = 0, onClose, downloadable = true }: ImageViewerProps) => {
  const { language } = useLanguage();
  const es = !language || language.startsWith('es');
  const [idx, setIdx] = useState(() => clamp(index, 0, Math.max(0, images.length - 1)));
  const [view, setView] = useState({ s: 1, x: 0, y: 0 });
  const [drag, setDrag] = useState({ x: 0, y: 0 }); // swipe offset at scale 1
  const [animate, setAnimate] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [touch] = useState(() => typeof window !== 'undefined' && !!window.matchMedia?.('(pointer: coarse)').matches);

  const stageRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const viewRef = useRef(view);
  viewRef.current = view;
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<{
    kind: 'none' | 'pan' | 'swipe' | 'pinch';
    startX: number; startY: number; moved: boolean;
    base: { s: number; x: number; y: number };
    dist: number; mid: { x: number; y: number };
    onImage: boolean;
  }>({ kind: 'none', startX: 0, startY: 0, moved: false, base: { s: 1, x: 0, y: 0 }, dist: 0, mid: { x: 0, y: 0 }, onImage: false });
  const lastTap = useRef({ t: 0, x: 0, y: 0 });

  const many = images.length > 1;
  const current = images[idx] || images[0];

  /** Keep a zoomed picture covering the screen (no empty borders when it is larger). */
  const bound = useCallback((s: number, x: number, y: number) => {
    const img = imgRef.current;
    const stage = stageRef.current;
    if (!img || !stage || s <= 1) return { s: Math.max(MIN, s), x: 0, y: 0 };
    const w = img.offsetWidth * s;
    const h = img.offsetHeight * s;
    const mx = Math.max(0, (w - stage.clientWidth) / 2);
    const my = Math.max(0, (h - stage.clientHeight) / 2);
    return { s, x: clamp(x, -mx, mx), y: clamp(y, -my, my) };
  }, []);

  /** Zoom to `ns` keeping the point (px, py) — relative to the stage centre — still. */
  const zoomAt = useCallback((ns: number, px = 0, py = 0, smooth = true) => {
    const v = viewRef.current;
    const s = clamp(ns, MIN, MAX);
    const k = s / v.s;
    setAnimate(smooth);
    setView(bound(s, px - (px - v.x) * k, py - (py - v.y) * k));
  }, [bound]);

  const centreOf = (clientX: number, clientY: number) => {
    const r = stageRef.current?.getBoundingClientRect();
    if (!r) return { x: 0, y: 0 };
    return { x: clientX - (r.left + r.width / 2), y: clientY - (r.top + r.height / 2) };
  };

  const go = useCallback((d: number) => {
    if (!many) return;
    setIdx(i => (i + d + images.length) % images.length);
    setAnimate(false);
    setView({ s: 1, x: 0, y: 0 });
    setLoaded(false);
    haptic('light');
  }, [many, images.length]);

  // Close once: while the exit animation runs the viewer is still mounted but ignores input.
  const closing = useRef(false);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const close = useCallback(() => {
    if (closing.current) return;
    closing.current = true;
    onCloseRef.current();
  }, []);

  // Scroll lock, shared by every open viewer (two can overlap while one fades out).
  useEffect(() => {
    if (scrollLocks++ === 0) {
      savedOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
    }
    return () => {
      if (--scrollLocks === 0) document.body.style.overflow = savedOverflow;
    };
  }, []);

  // Keyboard. Capture phase + stopPropagation: the arrows must not also reach other window
  // listeners underneath (the caterpillar game in an image that is being made, for example).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (closing.current) return;
      const handle = (fn: () => void) => { e.preventDefault(); e.stopPropagation(); fn(); };
      if (e.key === 'Escape') handle(close);
      else if (e.key === 'ArrowRight') handle(() => go(1));
      else if (e.key === 'ArrowLeft') handle(() => go(-1));
      else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') handle(() => undefined);
      else if (e.key === '+' || e.key === '=') handle(() => zoomAt(viewRef.current.s * 1.5));
      else if (e.key === '-' || e.key === '_') handle(() => zoomAt(viewRef.current.s / 1.5));
      else if (e.key === '0') handle(() => zoomAt(1));
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [close, go, zoomAt]);

  // Re-fit on resize / rotation
  useEffect(() => {
    const onResize = () => setView(v => bound(v.s, v.x, v.y));
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [bound]);

  const onWheel = (e: ReactWheelEvent) => {
    const p = centreOf(e.clientX, e.clientY);
    const factor = Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0018));
    zoomAt(viewRef.current.s * factor, p.x, p.y, false);
  };

  const onPointerDown = (e: ReactPointerEvent) => {
    if ((e.target as HTMLElement).closest('button')) return;
    (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const g = gesture.current;
    const v = viewRef.current;
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      g.kind = 'pinch';
      g.dist = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      g.mid = centreOf((a.x + b.x) / 2, (a.y + b.y) / 2);
      g.base = { ...v };
      g.moved = true;
      setDrag({ x: 0, y: 0 });
      return;
    }
    g.kind = v.s > 1 ? 'pan' : 'swipe';
    g.startX = e.clientX;
    g.startY = e.clientY;
    g.moved = false;
    g.base = { ...v };
    g.onImage = !!imgRef.current && imgRef.current.contains(e.target as Node);
    setAnimate(false);
  };

  const onPointerMove = (e: ReactPointerEvent) => {
    if (!pointers.current.has(e.pointerId)) return;
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const g = gesture.current;
    if (g.kind === 'pinch' && pointers.current.size >= 2) {
      const [a, b] = [...pointers.current.values()];
      const dist = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      const mid = centreOf((a.x + b.x) / 2, (a.y + b.y) / 2);
      const s = clamp(g.base.s * (dist / g.dist), MIN * 0.85, MAX);
      const k = s / g.base.s;
      // zoom around the first midpoint, then follow the fingers
      setView(bound(s, g.mid.x - (g.mid.x - g.base.x) * k + (mid.x - g.mid.x), g.mid.y - (g.mid.y - g.base.y) * k + (mid.y - g.mid.y)));
      return;
    }
    const dx = e.clientX - g.startX;
    const dy = e.clientY - g.startY;
    if (!g.moved && Math.hypot(dx, dy) > 6) g.moved = true;
    if (!g.moved) return;
    if (g.kind === 'pan') setView(bound(g.base.s, g.base.x + dx, g.base.y + dy));
    else if (g.kind === 'swipe') setDrag(Math.abs(dy) > Math.abs(dx) || !many ? { x: 0, y: Math.max(dy, -40) } : { x: dx, y: 0 });
  };

  const onPointerUp = (e: ReactPointerEvent) => {
    if (!pointers.current.has(e.pointerId)) return;
    pointers.current.delete(e.pointerId);
    const g = gesture.current;
    if (g.kind === 'pinch') {
      if (pointers.current.size === 0) {
        g.kind = 'none';
        setAnimate(true);
        setView(v => bound(v.s < 1.05 ? 1 : v.s, v.x, v.y));
      } else {
        // one finger left: keep panning from here
        const [p] = [...pointers.current.values()];
        g.kind = viewRef.current.s > 1 ? 'pan' : 'swipe';
        g.startX = p.x; g.startY = p.y; g.base = { ...viewRef.current };
      }
      return;
    }
    const dx = e.clientX - g.startX;
    const dy = e.clientY - g.startY;
    g.kind = 'none';
    setAnimate(true);

    if (!g.moved) {
      // tap: double tap zooms, a single tap outside the picture closes
      const now = performance.now();
      const lt = lastTap.current;
      if (now - lt.t < 300 && Math.hypot(e.clientX - lt.x, e.clientY - lt.y) < 30) {
        lastTap.current = { t: 0, x: 0, y: 0 };
        const p = centreOf(e.clientX, e.clientY);
        zoomAt(viewRef.current.s > 1.05 ? 1 : 2.5, p.x, p.y);
        return;
      }
      lastTap.current = { t: now, x: e.clientX, y: e.clientY };
      if (!g.onImage && viewRef.current.s <= 1.01) {
        const t0 = now;
        window.setTimeout(() => { if (lastTap.current.t === t0) close(); }, 260);
      }
      return;
    }
    if (viewRef.current.s <= 1.01) {
      if (dy > 110 && Math.abs(dy) > Math.abs(dx)) { close(); return; }
      if (many && Math.abs(dx) > 70 && Math.abs(dx) > Math.abs(dy)) { go(dx < 0 ? 1 : -1); }
    }
    setDrag({ x: 0, y: 0 });
  };

  const pct = Math.round(view.s * 100);
  const dismiss = Math.min(1, Math.max(0, drag.y) / 320);
  const ui = 'grid place-items-center w-9 h-9 rounded-full bg-[rgba(14,8,10,0.55)] hover:bg-[rgba(14,8,10,0.78)] border border-white/[0.1] text-white/80 hover:text-white backdrop-blur-md transition-colors disabled:opacity-30 disabled:pointer-events-none';

  if (typeof document === 'undefined' || !current) return null;

  return createPortal(
    <motion.div
      className="fixed inset-0 z-[160] select-none"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.2 }}
      role="dialog"
      aria-modal="true"
      aria-label={current.name || (es ? 'Imagen' : 'Image')}
    >
      <div
        className="absolute inset-0 bg-[rgb(10,6,8)] backdrop-blur-md"
        style={{ opacity: 0.97 * (1 - dismiss * 0.7) }}
        aria-hidden="true"
      />

      {/* Stage */}
      <div
        ref={stageRef}
        className={`absolute inset-0 flex items-center justify-center overflow-hidden touch-none ${view.s > 1 ? 'cursor-grab active:cursor-grabbing' : 'cursor-zoom-in'}`}
        onWheel={onWheel}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
      >
        {!loaded && (
          <div className="absolute w-9 h-9 rounded-full border-2 border-white/15 border-t-white/70 animate-spin" aria-hidden="true" />
        )}
        {/* zoom and pan live on this wrapper: framer-motion owns the transform of the img itself */}
        <div
          className="will-change-transform"
          style={{
            transform: `translate3d(${view.x + drag.x}px, ${view.y + drag.y}px, 0) scale(${view.s * (1 - dismiss * 0.15)})`,
            transition: animate ? 'transform 260ms cubic-bezier(0.16, 1, 0.3, 1)' : 'none',
          }}
        >
          <motion.img
            key={current.src}
            ref={imgRef}
            src={current.src}
            alt={current.name || ''}
            draggable={false}
            referrerPolicy="no-referrer"
            onLoad={() => setLoaded(true)}
            onError={() => setLoaded(true)}
            initial={{ opacity: 0, scale: 0.94 }}
            animate={{ opacity: loaded ? 1 : 0, scale: 1 }}
            transition={{ type: 'spring', damping: 30, stiffness: 320 }}
            className={`block max-w-[94vw] max-h-[84vh] sm:max-w-[88vw] sm:max-h-[86vh] object-contain shadow-[0_30px_80px_-20px_rgba(0,0,0,0.8)] transition-[border-radius] duration-200 ${view.s > 1 ? 'rounded-none' : 'rounded-xl'}`}
          />
        </div>
      </div>

      {/* Top bar */}
      <div className="absolute top-0 inset-x-0 flex items-center justify-between gap-2 p-3 sm:p-4 pointer-events-none bg-gradient-to-b from-black/45 to-transparent"
        style={{ paddingTop: 'max(0.75rem, env(safe-area-inset-top))', opacity: 1 - dismiss }}>
        <div className="min-w-0 flex items-center gap-2 pointer-events-auto">
          {many && (
            <span className="shrink-0 px-2.5 h-7 inline-flex items-center rounded-full bg-[rgba(14,8,10,0.55)] border border-white/[0.1] text-white/75 font-body text-[11px] tabular-nums backdrop-blur-md">
              {idx + 1} / {images.length}
            </span>
          )}
          {current.name && (
            <span className="hidden sm:block truncate max-w-[40vw] font-body text-[12px] text-white/50">{current.name}</span>
          )}
        </div>
        <div className="flex items-center gap-1.5 pointer-events-auto">
          <button type="button" className={`${ui} hidden sm:grid`} onClick={() => zoomAt(view.s / 1.5)} disabled={view.s <= MIN}
            aria-label={es ? 'Alejar' : 'Zoom out'} title={es ? 'Alejar' : 'Zoom out'}>
            <Minus className="w-4 h-4" />
          </button>
          <button type="button" onClick={() => zoomAt(view.s > 1.01 ? 1 : 2.5)}
            className="hidden sm:inline-flex items-center justify-center h-9 min-w-[3.5rem] px-2 rounded-full bg-[rgba(14,8,10,0.55)] hover:bg-[rgba(14,8,10,0.78)] border border-white/[0.1] text-white/80 font-body text-[11.5px] tabular-nums backdrop-blur-md transition-colors"
            title={es ? 'Ajustar / ampliar' : 'Fit / zoom'}>
            {pct}%
          </button>
          <button type="button" className={`${ui} hidden sm:grid`} onClick={() => zoomAt(view.s * 1.5)} disabled={view.s >= MAX}
            aria-label={es ? 'Ampliar' : 'Zoom in'} title={es ? 'Ampliar' : 'Zoom in'}>
            <Plus className="w-4 h-4" />
          </button>
          {downloadable && (
            <button type="button" className={ui}
              onClick={() => { haptic('light'); void saveOrShareUrl(current.src, current.name || 'imagen.png'); }}
              aria-label={es ? 'Descargar' : 'Download'} title={es ? 'Descargar' : 'Download'}>
              <Download className="w-4 h-4" />
            </button>
          )}
          <button type="button" className={ui} onClick={close} aria-label={es ? 'Cerrar' : 'Close'} title={es ? 'Cerrar (Esc)' : 'Close (Esc)'}>
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* Gallery arrows */}
      {many && (
        <>
          <button type="button" onClick={() => go(-1)} aria-label={es ? 'Anterior' : 'Previous'}
            className={`${ui} hidden sm:grid absolute left-4 top-1/2 -translate-y-1/2 w-11 h-11`} style={{ opacity: 1 - dismiss }}>
            <ChevronLeft className="w-5 h-5" />
          </button>
          <button type="button" onClick={() => go(1)} aria-label={es ? 'Siguiente' : 'Next'}
            className={`${ui} hidden sm:grid absolute right-4 top-1/2 -translate-y-1/2 w-11 h-11`} style={{ opacity: 1 - dismiss }}>
            <ChevronRight className="w-5 h-5" />
          </button>
        </>
      )}

      {/* Hint */}
      {view.s <= 1.01 && loaded && (
        <p className="absolute bottom-0 inset-x-0 text-center font-body text-[11px] text-white/35 pointer-events-none pb-4"
          style={{ paddingBottom: 'max(1rem, env(safe-area-inset-bottom))', opacity: 1 - dismiss }}>
          {touch
            ? (es ? 'Doble toque o pellizca para ampliar' : 'Double tap or pinch to zoom')
            : (es ? 'Doble clic o rueda para ampliar' : 'Double click or scroll to zoom')}
        </p>
      )}
    </motion.div>,
    document.body,
  );
};

export default ImageViewer;
