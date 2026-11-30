import { useEffect, useRef } from 'react';
import { X } from 'lucide-react';
import { useLanguage } from '@/contexts/LanguageContext';
import { gas55Live, gas55Ready, GAS55_UNTIL, gas55Media } from '@/lib/gas55Launch';
import RoseMark from './RoseMark';

const noticeKey = (userId?: number | string | null, live = gas55Live()) =>
  `deiza:announce:gas55-${live ? 'launch' : 'announcement'}:${userId ?? 'anon'}`;

export function gas55Seen(userId?: number | string | null, live = gas55Live()): boolean {
  if (!gas55Ready() || Date.now() >= Date.parse(GAS55_UNTIL)) return true;
  try { return localStorage.getItem(noticeKey(userId, live)) === '1'; } catch { return true; }
}

export function markGas55Seen(userId?: number | string | null, live = gas55Live()) {
  try { localStorage.setItem(noticeKey(userId, live), '1'); } catch { /* private mode */ }
}

interface Gas55ModalProps {
  open: boolean;
  live: boolean;
  onClose: () => void;
  onTry: () => void;
  onReadMore: () => void;
}

/** Native modal dialog supplies keyboard focus trapping, Escape and focus restoration. */
export default function Gas55Modal({ open, live, onClose, onTry, onReadMore }: Gas55ModalProps) {
  const { language, t } = useLanguage();
  const dialog = useRef<HTMLDialogElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const es = language === 'es';
  const media = gas55Media(live);

  useEffect(() => {
    const node = dialog.current;
    if (!node) return;
    if (!open) { video.current?.pause(); if (node.open) node.close(); return; }
    if (!node.open) node.showModal();
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      video.current?.pause();
      if (node.open) node.close();
      document.body.style.overflow = overflow;
    };
  }, [open]);

  return (
    <dialog
      ref={dialog}
      aria-labelledby="gas55-title"
      aria-describedby="gas55-description"
      onCancel={event => { event.preventDefault(); onClose(); }}
      onClick={event => { if (event.target === event.currentTarget) onClose(); }}
      className="fixed inset-0 m-auto w-[calc(100%_-_2rem)] max-w-xl max-h-[92dvh] overflow-y-auto rounded-3xl border border-[#db8a99]/30 bg-card p-0 text-foreground shadow-xl backdrop:bg-black/65"
    >
      <div className="relative">
        <button autoFocus type="button" onClick={onClose} aria-label={t('artifact.close')}
          className="absolute right-3 top-3 z-10 flex h-9 w-9 items-center justify-center rounded-full bg-black/60 text-white hover:bg-black/80 focus-ring">
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
        <video ref={video} controls playsInline preload="none"
          key={live ? "live" : "teaser"} src={media.video} poster={media.poster}
          aria-label={es ? 'Presentación de GAS 5.5' : 'Introducing GAS 5.5'}
          className="aspect-video w-full bg-[#241b1c] object-contain">
          {es ? 'GAS 5.5. Piensa. Crea. Sigue.' : 'GAS 5.5. Think. Create. Keep going.'}
        </video>
        <div className="px-6 py-7 sm:px-8">
          <div className="flex items-center gap-2.5 text-[#db8a99]">
            <span aria-hidden="true"><RoseMark size={22} mode="draw" /></span>
            <p className="font-body text-xs font-medium tracking-wide">
              {live ? (es ? 'Ya disponible' : 'Available now') : (es ? '18 de octubre' : 'October 18')}
            </p>
          </div>
          <h2 id="gas55-title" className="mt-3 font-display text-4xl tracking-tight">GAS 5.5</h2>
          <p id="gas55-description" className="mt-3 font-body text-sm leading-relaxed text-muted-foreground">
            {live
              ? (es ? 'Ya está en el chat y en Deiza Code. Para dar forma a tus ideas y avanzar con el código.' : 'Now in chat and Deiza Code. For shaping your ideas and moving your code forward.')
              : (es ? 'Llega el 18 de octubre a las 17:00 (hora peninsular) al chat y a Deiza Code. Para dar forma a tus ideas y avanzar con el código.' : 'Arriving October 18 at 17:00 (Europe/Madrid) in chat and Deiza Code. For shaping your ideas and moving your code forward.')}
          </p>
          <p className="mt-3 font-body text-xs leading-relaxed text-muted-foreground">
            {es ? 'Texto, imágenes, 200.000 tokens de contexto y, por primera vez en Gas, esfuerzo ajustable. Mantiene la cuota de Gas 4.5.' : 'Text, images, a 200,000-token context and adjustable effort for the first time in Gas. Keeps the Gas 4.5 quota.'}
          </p>
          <div className="mt-6 flex flex-col gap-2 sm:flex-row">
            {live && <button type="button" onClick={onTry}
              className="flex-1 rounded-full bg-[#d994a2] px-5 py-3 font-body text-sm font-medium text-[#241b1c] hover:bg-[#e6a9b5] focus-ring">
              {es ? 'Probar GAS 5.5' : 'Try GAS 5.5'}
            </button>}
            <button type="button" onClick={onReadMore}
              className="flex-1 rounded-full border border-border px-5 py-3 font-body text-sm font-medium hover:bg-muted focus-ring">
              {es ? 'Leer la noticia' : 'Read the announcement'}
            </button>
            {!live && <button type="button" onClick={onClose}
              className="rounded-full px-5 py-3 font-body text-sm text-muted-foreground hover:bg-muted focus-ring">
              {es ? 'Continuar' : 'Continue'}
            </button>}
          </div>
        </div>
      </div>
    </dialog>
  );
}
