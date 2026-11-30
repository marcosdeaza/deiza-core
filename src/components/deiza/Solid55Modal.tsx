import { useEffect, useRef } from 'react';
import { motion, AnimatePresence, useReducedMotion } from 'framer-motion';
import { X } from 'lucide-react';
import { useLanguage } from '@/contexts/LanguageContext';
import { solid55LaunchActive } from '@/lib/launch';
import RoseMark from './RoseMark';

export const SOLID55_ANNOUNCEMENT_ID = 'solid55-launch-2026-11';

export function solid55Seen(userId?: number | string | null): boolean {
  if (!solid55LaunchActive()) return true; // launch window over — never show it again
  try { return localStorage.getItem(`deiza:announce:${SOLID55_ANNOUNCEMENT_ID}:${userId ?? 'anon'}`) === '1'; } catch { return true; }
}
export function markSolid55Seen(userId?: number | string | null) {
  try { localStorage.setItem(`deiza:announce:${SOLID55_ANNOUNCEMENT_ID}:${userId ?? 'anon'}`, '1'); } catch { /* noop */ }
}

interface Props {
  open: boolean;
  /** Friend and Signet can open Solid 5.5 straight away; Free sees where to get it. */
  paid: boolean;
  onClose: () => void;
  onTry: () => void;
  onReadMore: () => void;
}

/**
 * One-time launch note for Solid 5.5. The artwork is a carved-ivory moon that waxes and wanes over
 * a violet night; with reduced motion it stays on its first frame (the full moon).
 */
const Solid55Modal = ({ open, paid, onClose, onTry, onReadMore }: Props) => {
  const { t } = useLanguage();
  const reduced = useReducedMotion();
  const panel = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const previousFocus = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    panel.current?.querySelector<HTMLButtonElement>('button')?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
      if (e.key !== 'Tab') return;
      const buttons = panel.current?.querySelectorAll<HTMLButtonElement>('button');
      if (!buttons?.length) return;
      const first = buttons[0], last = buttons[buttons.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    window.addEventListener('keydown', onKey);
    return () => { window.removeEventListener('keydown', onKey); document.body.style.overflow = previousOverflow; previousFocus?.focus(); };
  }, [open, onClose]);

  const stats: [string, string][] = (['where', 'precision', 'window', 'vision'] as const).map(k => [t(`s55.stat.${k}.v`), t(`s55.stat.${k}`)]);

  return (
    <AnimatePresence>
      {open && (
        <motion.div className="fixed inset-0 z-[80] flex items-end sm:items-center justify-center p-0 sm:p-6"
          initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: reduced ? 0 : 0.25 }}
          role="dialog" aria-modal="true" aria-labelledby="solid55-title">
          <div className="absolute inset-0 bg-black/70 backdrop-blur-sm" onClick={onClose} aria-hidden="true" />
          <motion.div ref={panel} className="relative w-full sm:max-w-2xl max-h-[94dvh] overflow-y-auto rounded-t-[28px] sm:rounded-[28px] bg-card border border-border/40 deiza-shadow-lg"
            initial={{ y: reduced ? 0 : 36, opacity: reduced ? 1 : 0, scale: reduced ? 1 : 0.98 }}
            animate={{ y: 0, opacity: 1, scale: 1 }} exit={{ y: reduced ? 0 : 20, opacity: 0 }}
            transition={{ duration: reduced ? 0 : 0.35, ease: [0.16, 1, 0.3, 1] }}>
            <button onClick={onClose} aria-label={t('artifact.close')} className="absolute top-3 right-3 z-10 w-9 h-9 rounded-full bg-black/50 hover:bg-black/70 text-white flex items-center justify-center focus-ring">
              <X className="w-4 h-4" />
            </button>
            <div className="aspect-[16/7] overflow-hidden rounded-t-[28px] bg-[#0a0616]">
              <img src={reduced ? '/art/solid55-moon.webp' : '/art/solid55-moon.gif'} alt="" width={840} height={368} className="w-full h-full object-cover" />
            </div>
            <div className="px-6 sm:px-10 py-7 sm:py-8">
              <div className="flex items-center gap-2.5">
                <RoseMark size={22} mode="draw" />
                <p className="font-body text-[10px] font-semibold uppercase tracking-[0.18em] text-primary">{t('s55.kicker')}</p>
              </div>
              <h2 id="solid55-title" className="font-display text-[48px] sm:text-[68px] leading-none tracking-tight text-foreground mt-3">Solid 5.5</h2>
              <p className="font-display italic text-[20px] sm:text-[23px] text-foreground/80 mt-3">{t('s55.lede')}</p>
              <p className="font-body text-[14px] text-muted-foreground leading-relaxed mt-3">{t('s55.desc')}</p>
              <dl className="grid grid-cols-2 sm:grid-cols-4 gap-x-4 gap-y-3 mt-5">
                {stats.map(([v, label]) => (
                  <div key={label}>
                    <dt className="font-display text-[19px] text-foreground leading-tight">{v}</dt>
                    <dd className="font-body text-[11.5px] text-muted-foreground/80 leading-snug mt-0.5">{label}</dd>
                  </div>
                ))}
              </dl>
              <p className="font-body text-[12px] text-muted-foreground leading-relaxed mt-5">{t('s55.footnote')}</p>
              <div className="flex flex-col sm:flex-row gap-2 mt-6">
                <button onClick={onTry} className="flex-1 px-5 py-3 rounded-full bg-primary text-primary-foreground font-body text-sm font-medium hover:brightness-110 focus-ring">{t(paid ? 's55.try' : 's55.plans')}</button>
                <button onClick={onReadMore} className="flex-1 px-5 py-3 rounded-full bg-muted/60 hover:bg-muted text-foreground font-body text-sm font-medium focus-ring">{t('s55.read')}</button>
              </div>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
};
export default Solid55Modal;
