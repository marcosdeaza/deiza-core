import { useEffect, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { useNavigate } from 'react-router-dom';
import { Loader2, X } from 'lucide-react';
import { toast } from 'sonner';
import RoseMark from '@/components/deiza/RoseMark';
import { useLanguage } from '@/contexts/LanguageContext';
import { authHeaders } from '@/services/api';

const API_URL = import.meta.env.VITE_API_URL ?? '';

/**
 * plans v4.1: Free users get an offer now and then when they open Deiza.
 *  - free week still available → «Prueba Deiza una semana», activated with one tap, no card.
 *  - free week already used    → a quiet note about Friend.
 * Shown a few seconds after entering, at most every 2 days (trial) or 5 days (Friend).
 */
const EVERY_MS = { trial: 2 * 86400_000, friend: 5 * 86400_000 };

const TrialOffer = ({ userId, plan, trialAvailable, suppressed }:
  { userId?: number | string; plan: string; trialAvailable: boolean; suppressed?: boolean }) => {
  const { language } = useLanguage();
  const es = language === 'es';
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const kind: 'trial' | 'friend' = trialAvailable ? 'trial' : 'friend';
  const key = `deiza:offer:${kind}:${userId ?? 'anon'}`;

  useEffect(() => {
    if (!userId || plan !== 'free' || suppressed) return;
    let last = 0;
    try { last = Number(localStorage.getItem(key) || 0); } catch { /* storage unavailable */ }
    if (Date.now() - last < EVERY_MS[kind]) return;
    const id = window.setTimeout(() => setOpen(true), 4500);
    return () => window.clearTimeout(id);
  }, [userId, plan, suppressed, key, kind]);

  const close = () => {
    setOpen(false);
    try { localStorage.setItem(key, String(Date.now())); } catch { /* storage unavailable */ }
  };

  const activate = async () => {
    setBusy(true);
    try {
      const res = await fetch(`${API_URL}/api/trial/start`, { method: 'POST', credentials: 'include', headers: authHeaders() });
      if (!res.ok) throw new Error();
      close();
      toast.success(es ? 'Tu semana de prueba ya está activa. Tienes Gas 5.5, Liquid 6, imágenes y Deiza Code durante 7 días.' : 'Your trial week is active. You have Gas 5.5, Liquid 6, images and Deiza Code for 7 days.');
      window.dispatchEvent(new Event('deiza:plan-changed'));
    } catch {
      toast.error(es ? 'No se pudo activar la prueba. Inténtalo de nuevo en un momento.' : 'The trial could not be activated. Try again in a moment.');
    }
    setBusy(false);
  };

  const t = kind === 'trial'
    ? {
        kicker: es ? 'Gratis durante 7 días' : 'Free for 7 days',
        title: es ? '¿Quieres probar Deiza a fondo?' : 'Want to try Deiza in full?',
        body: es ? 'Activa una semana con Gas 5.5, Liquid 6, imágenes y Deiza Code. Sin tarjeta y sin compromiso: cuando termina, vuelves a Free tú solo.'
                 : 'Turn on a week with Gas 5.5, Liquid 6, images and Deiza Code. No card, no commitment: when it ends you go back to Free on your own.',
        cta: es ? 'Activar mi semana gratis' : 'Start my free week',
      }
    : {
        kicker: es ? 'Friend · 4,95 € al mes' : 'Friend · €4.95 a month',
        title: es ? 'Todo Deiza por menos de un café a la semana' : 'All of Deiza for less than a coffee a week',
        body: es ? 'Solid 5.5, imágenes, Deiza Code y la API, con mucho más uso que Free. Cancela cuando quieras.'
                 : 'Solid 5.5, images, Deiza Code and the API, with far more usage than Free. Cancel any time.',
        cta: es ? 'Ver planes' : 'See plans',
      };

  return (
    <AnimatePresence>
      {open && (
        <motion.div className="fixed inset-0 z-[90] flex items-end sm:items-center justify-center p-0 sm:p-6 bg-black/40 backdrop-blur-[2px]"
          initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => !busy && close()}>
          <motion.div role="dialog" aria-modal="true" aria-labelledby="trial-title"
            className="relative w-full sm:max-w-[420px] bg-card deiza-border deiza-shadow-lg rounded-t-3xl sm:rounded-3xl p-7"
            style={{ paddingBottom: 'calc(env(safe-area-inset-bottom, 0px) + 28px)' }}
            initial={{ y: 40, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: 30, opacity: 0 }}
            transition={{ duration: 0.35, ease: [0.16, 1, 0.3, 1] }} onClick={e => e.stopPropagation()}>
            <button onClick={close} disabled={busy} className="absolute right-4 top-4 w-9 h-9 rounded-full hover:bg-muted flex items-center justify-center focus-ring" aria-label={es ? 'Cerrar' : 'Close'}>
              <X className="w-4 h-4 text-muted-foreground" />
            </button>
            <RoseMark size={30} mode="still" />
            <p className="mt-5 font-body text-[11px] font-semibold uppercase tracking-[0.18em] text-primary">{t.kicker}</p>
            <h2 id="trial-title" className="mt-2 font-display text-[26px] leading-tight tracking-tight text-foreground">{t.title}</h2>
            <p className="mt-3 font-body text-[14.5px] leading-relaxed text-muted-foreground">{t.body}</p>
            <button onClick={kind === 'trial' ? activate : () => { close(); navigate('/plans'); }} disabled={busy}
              className="mt-6 w-full inline-flex items-center justify-center gap-2 rounded-full bg-primary text-primary-foreground py-3.5 font-body text-[14px] font-medium hover:brightness-110 transition focus-ring disabled:opacity-60">
              {busy && <Loader2 className="w-4 h-4 animate-spin" />}{t.cta}
            </button>
            <button onClick={close} disabled={busy} className="mt-2 w-full rounded-full py-2.5 font-body text-[13px] text-muted-foreground hover:text-foreground focus-ring">
              {es ? 'Ahora no' : 'Not now'}
            </button>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
};

export default TrialOffer;
