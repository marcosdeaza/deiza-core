import { useEffect, useMemo, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft, Check, Minus, Plus, Gift, Copy, CheckCheck, Users, Loader2, ArrowUpRight, X } from 'lucide-react';
import { useAuth } from '@/contexts/AuthContext';
import { useLanguage } from '@/contexts/LanguageContext';
import RoseMark from '@/components/deiza/RoseMark';
import GiftCodeModal from '@/components/deiza/GiftCodeModal';
import CheckoutConsent, { type CheckoutIntent } from '@/components/deiza/CheckoutConsent';
import { authHeaders } from '@/services/api';
import { toast } from 'sonner';
import { isNative, haptic } from '@/lib/native';
import { countdownLabel, resetDateLabel, secondsUntil } from '@/lib/usageReset';

const API_URL = import.meta.env.VITE_API_URL ?? '';

/* plans v4 (20-nov-2026). Prices and limits mirror backend/models.py PLANS and the Stripe prices
   (lookup keys deiza_<plan>_<monthly|yearly|gift>). Copy is es/en; other languages read English. */

type Interval = 'monthly' | 'yearly';
type PlanKey = 'free' | 'friend' | 'signet' | 'ultra' | 'team' | 'company' | 'enterprise';

interface Usage {
  tokens_used: number; token_limit: number; tokens_remaining: number; exhausted: boolean;
  reset_in_seconds?: number | null; next_reset?: string | null;
  weekly_used?: number; weekly_limit?: number; weekly_pct?: number; weekly_exhausted?: boolean;
  weekly_reset_at?: string | null; weekly_reset_in_seconds?: number | null;
}
interface PlanResp {
  plan: string; usage: Usage; gratis_usage?: Usage | null; days_remaining: number | null;
  subscription?: boolean; has_stripe_customer?: boolean; trial_available?: boolean; team?: { id: number; name: string; is_owner: boolean } | null;
}
interface TeamResp {
  id: number; name: string; plan: string; seats: number; used: number; is_owner: boolean;
  invite_url: string | null; expires_at: string | null;
  members: { id: number; name: string | null; email?: string; owner: boolean }[];
}

// Weekly usage, used only to draw the capacity scale (log) on every card.
const WEEKLY: Record<string, number> = { free: 12_000_000, friend: 35_000_000, signet: 140_000_000, ultra: 700_000_000, team: 140_000_000, company: 350_000_000 };

const PRICE: Record<string, { m: number; y?: number; seat?: boolean; min?: number; max?: number }> = {
  free: { m: 0 }, friend: { m: 4.95, y: 49.5 }, signet: { m: 15, y: 150 }, ultra: { m: 60, y: 600 },
  team: { m: 20, seat: true, min: 2, max: 50 }, company: { m: 40, seat: true, min: 3, max: 200 },
};

const COPY = {
  es: {
    back: 'Volver', kicker: 'Planes',
    title: 'Elige cuánto quieres\nhacer con Deiza.',
    lead: 'Todos los planes incluyen chat, búsqueda, voz y documentos. Lo que cambia es cuánto puedes usar y con qué modelos.',
    personal: 'Personal', teams: 'Equipos', monthly: 'Mensual', yearly: 'Anual', save: '2 meses gratis',
    perMonth: '/mes', perSeat: '/persona al mes', billedYearly: (n: string) => `${n} al año`,
    vat: 'IVA incluido. Cancela cuando quieras: el plan sigue hasta el final del periodo pagado.',
    recommended: 'Recomendado', current: 'Tu plan',
    usage: 'Uso', usageOf: (x: string) => `${x} el de Friend`,
    seats: 'Personas', start: 'Empezar gratis', choose: (n: string) => `Elegir ${n}`, change: (n: string) => `Cambiar a ${n}`,
    contact: 'Hablar con nosotros', opening: 'Abriendo…', manage: 'Gestionar suscripción', giftIt: 'Regalar',
    nativeNote: 'Los planes se contratan desde deiza.org.',
    plans: {
      free: { name: 'Free', summary: 'Para usar Deiza a diario sin pagar: preguntas, resúmenes, correos y estudio con Liquid 5.1. Cuando quieras más, activa una semana de prueba con todos los modelos.', who: 'Para el día a día, sin pagar', features: [
        'Liquid 5.1 con mucho uso',
        'Una semana de prueba con Gas 5.5, Liquid 6, Plasma 1.0, imágenes y Deiza Code, sin tarjeta',
        'Búsqueda web, voz y Skills',
        '1 proyecto con 5 archivos'] },
      friend: { name: 'Friend', summary: 'Para estudiantes y uso personal. Todo desbloqueado (Solid, imágenes, Code y la API) con un cupo pensado para el día a día. Si lo usas muchas horas seguidas, se te puede quedar corto.', who: 'Para el día a día', features: [
        'Todos los modelos, también Plasma 1.0 y Solid 5.5',
        '~20 imágenes por ventana y edición de fotos',
        'Deiza Code, Work y la API',
        '10 proyectos con 30 archivos'] },
      signet: { name: 'Signet', summary: 'Para quien trabaja con Deiza cada día: informes, presentaciones, código y documentos largos sin mirar el contador. El plan que recomendamos a casi todo el mundo.', who: 'Para trabajar a diario', features: [
        '3× el uso de Friend por ventana y 4× a la semana',
        'Solid 5.5 sin sublímite para tareas largas',
        '~60 imágenes por ventana',
        '50 proyectos con 100 archivos',
        'Acceso anticipado a lo nuevo'] },
      ultra: { name: 'Ultra', summary: 'Para uso intensivo: programar todo el día con Solid, lanzar trabajos largos en Work y generar muchas imágenes. Cinco veces el uso de Signet.', who: 'Para quien no quiere pararse', features: [
        '5× el uso de Signet',
        'Solid 5.5 todo el día sin quedarte corto',
        '~300 imágenes por ventana',
        '200 proyectos con 300 archivos'] },
      team: { name: 'Team', summary: 'Para equipos pequeños que quieren Deiza para todos con una sola factura. Cada persona tiene su cuenta y sus chats privados; tú decides quién entra.', who: 'De 2 a 50 personas', features: [
        'El uso de Signet para cada persona',
        'Enlace de invitación y gestión de miembros',
        'Una sola factura para todo el equipo',
        '50 proyectos por persona'] },
      company: { name: 'Company', summary: 'Para empresas donde Deiza es una herramienta de trabajo principal: más del doble de uso por persona que Team y gestión centralizada.', who: 'Desde 3 personas', features: [
        '2,5× el uso de Signet por persona',
        '~150 imágenes por ventana y edición de fotos',
        'Gestión de miembros y facturación central',
        '200 proyectos por persona'] },
      enterprise: { name: 'Enterprise', summary: 'Para organizaciones grandes o con necesidades propias de volumen, contrato o facturación. Lo hablamos y lo ajustamos a vuestra forma de trabajar.', who: 'Más de 200 personas', features: [
        'Volumen y límites a medida',
        'Contrato y facturación a medida',
        'Soporte directo con el equipo de Deiza'] },
    },
    guide: '¿Cuál elijo?',
    guideRows: [
      ['Estudias o lo usas de vez en cuando', 'friend'],
      ['Trabajas con Deiza todos los días', 'signet'],
      ['Programas o produces sin parar', 'ultra'],
      ['Sois un equipo', 'team'],
    ] as [string, PlanKey][],
    compare: 'Comparar planes',
    rows: [
      ['Modelos', 'Liquid 5.1', 'Gas · Liquid · Solid', 'Gas · Liquid · Solid', 'Gas · Liquid · Solid'],
      ['Uso por ventana de 5 h', '1,5M', '4M', '12M', '60M'],
      ['Uso semanal', '12M', '35M', '140M', '700M'],
      ['Imágenes por ventana', '~3', '~20', '~60', '~300'],
      ['Deiza Code y API', false, true, true, true],
      ['Solid sin sublímite', false, false, true, true],
      ['Edición de fotos', false, true, true, true],
      ['Proyectos · archivos', '1 · 5', '10 · 30', '50 · 100', '200 · 300'],
    ] as (string | boolean)[][],
    you: 'Tu uso', window: 'Ventana de 5 h', week: 'Semana', resetsIn: 'se reinicia en', resetsOn: (w: string, i: string) => `Se reinicia el ${w} (en ${i})`,
    trialCta: 'Probar 7 días gratis', trialOn: 'Prueba activa', trialDone: 'Tu semana de prueba ha empezado.', exhausted: 'Has llegado al límite. Puedes esperar al reinicio o pasarte a un plan.',
    teamTitle: 'Tu equipo', invite: 'Enlace de invitación', copy: 'Copiar', copied: 'Copiado', rotate: 'Crear un enlace nuevo',
    membersOf: (u: number, s: number) => `${u} de ${s} personas`, remove: 'Quitar', leave: 'Salir del equipo', owner: 'Administrador',
    faq: 'Preguntas frecuentes',
    faqs: [
      ['¿Cómo funciona la semana de prueba?', 'Si estás en Free, puedes activar una vez una semana con Gas 5.5, Liquid 6, Plasma 1.0, imágenes y Deiza Code. No pide tarjeta. Pasados 7 días vuelves a Free sin hacer nada y sin ningún cobro.'],
      ['¿Hay permanencia?', 'No. Es una suscripción mensual o anual que se renueva sola hasta que la canceles desde «Gestionar suscripción». Si cancelas, el plan sigue activo hasta el final del periodo que ya pagaste y no se vuelve a cobrar.'],
      ['¿Qué pasa si cambio de plan?', 'Si subes de plan, solo pagas la diferencia proporcional de lo que queda del periodo y el nuevo límite se aplica al momento.'],
      ['¿Cómo se mide el uso?', 'Cada respuesta cuenta lo que cuesta de verdad: lo que lee el modelo, lo que escribe y lo que razona. Gas cuenta menos y Solid más. Hay una ventana que vuelve a cero 5 horas después de tu primer mensaje y un tope semanal que se reinicia entero cada 7 días.'],
      ['¿Cómo funcionan Team y Company?', 'Eliges cuántas personas sois y pagas por cada una. Al pagar recibes un enlace de invitación: quien entra con él tiene el plan en su propia cuenta, con sus chats privados. Puedes quitar a alguien cuando quieras.'],
      ['¿Puedo regalar un plan?', 'Sí. Friend, Signet y Ultra se pueden regalar como 30 días de pago único, sin renovación. Recibes un código para dárselo a quien quieras.'],
    ] as [string, string][],
    giftTitle: 'Regala Deiza', giftLead: '30 días de un plan, pago único y sin renovación. Te llega un código para dárselo a quien quieras.',
    welcome: 'Ya está activo. Gracias por apoyar Deiza.', goWorkspace: 'Ir al estudio',
    teamFull: 'El equipo está completo', errPortal: 'No se pudo abrir la gestión de la suscripción.',
  },
  en: {
    back: 'Back', kicker: 'Plans',
    title: 'Choose how much you\nwant to do with Deiza.',
    lead: 'Every plan includes chat, search, voice and documents. What changes is how much you can use and which models.',
    personal: 'Personal', teams: 'Teams', monthly: 'Monthly', yearly: 'Yearly', save: '2 months free',
    perMonth: '/month', perSeat: '/person a month', billedYearly: (n: string) => `${n} a year`,
    vat: 'VAT included. Cancel any time: the plan stays until the end of the period you paid for.',
    recommended: 'Recommended', current: 'Your plan',
    usage: 'Usage', usageOf: (x: string) => `${x} Friend's`,
    seats: 'People', start: 'Start free', choose: (n: string) => `Choose ${n}`, change: (n: string) => `Switch to ${n}`,
    contact: 'Talk to us', opening: 'Opening…', manage: 'Manage subscription', giftIt: 'Gift',
    nativeNote: 'Plans are purchased at deiza.org.',
    plans: {
      free: { name: 'Free', summary: 'To use Deiza every day without paying: questions, summaries, emails and study with Liquid 5.1. When you want more, turn on a trial week with every model.', who: 'For everyday use, at no cost', features: [
        'Liquid 5.1 with plenty of usage',
        'A trial week with Gas 5.5, Liquid 6, Plasma 1.0, images and Deiza Code, no card',
        'Web search, voice and Skills',
        '1 project with 5 files'] },
      friend: { name: 'Friend', summary: 'For students and personal use. Everything unlocked (Solid, images, Code and the API) with an allowance sized for everyday use. If you use it for hours on end, it may fall short.', who: 'For everyday use', features: [
        'Every model, Solid 5.5 included',
        '~20 images per window and photo editing',
        'Deiza Code, Work and the API',
        '10 projects with 30 files'] },
      signet: { name: 'Signet', summary: 'For people who work with Deiza every day: reports, presentations, code and long documents without watching the meter. The plan we recommend to almost everyone.', who: 'For daily work', features: [
        "3× Friend's usage per window and 4× per week",
        'Solid 5.5 with no sub-limit for long tasks',
        '~60 images per window',
        '50 projects with 100 files',
        'Early access to what is new'] },
      ultra: { name: 'Ultra', summary: "For heavy use: coding all day with Solid, running long jobs in Work and generating lots of images. Five times Signet's usage.", who: "For people who don't want to stop", features: [
        "5× Signet's usage",
        'Solid 5.5 all day without running short',
        '~300 images per window',
        '200 projects with 300 files'] },
      team: { name: 'Team', summary: 'For small teams who want Deiza for everyone on one invoice. Each person has their own account and private chats; you decide who joins.', who: '2 to 50 people', features: [
        "Signet's usage for every person",
        'Invite link and member management',
        'One invoice for the whole team',
        '50 projects per person'] },
      company: { name: 'Company', summary: "For companies where Deiza is a core work tool: more than twice Team's usage per person and central management.", who: 'From 3 people', features: [
        "2.5× Signet's usage per person",
        '~150 images per window and photo editing',
        'Member management and central billing',
        '200 projects per person'] },
      enterprise: { name: 'Enterprise', summary: 'For large organisations or those with their own needs for volume, contract or invoicing. We talk it through and fit it to how you work.', who: 'Over 200 people', features: [
        'Custom volume and limits',
        'Custom contract and invoicing',
        'Direct support from the Deiza team'] },
    },
    guide: 'Which one is for me?',
    guideRows: [
      ['You study or use it now and then', 'friend'],
      ['You work with Deiza every day', 'signet'],
      ['You code or produce non-stop', 'ultra'],
      ["You're a team", 'team'],
    ] as [string, PlanKey][],
    compare: 'Compare plans',
    rows: [
      ['Models', 'Liquid 5.1', 'Gas · Liquid · Solid', 'Gas · Liquid · Solid', 'Gas · Liquid · Solid'],
      ['Usage per 5-hour window', '1.5M', '4M', '12M', '60M'],
      ['Weekly usage', '12M', '35M', '140M', '700M'],
      ['Images per window', '~3', '~20', '~60', '~300'],
      ['Deiza Code and API', false, true, true, true],
      ['Solid with no sub-limit', false, false, true, true],
      ['Photo editing', false, true, true, true],
      ['Projects · files', '1 · 5', '10 · 30', '50 · 100', '200 · 300'],
    ] as (string | boolean)[][],
    you: 'Your usage', window: '5-hour window', week: 'Week', resetsIn: 'resets in', resetsOn: (w: string, i: string) => `Resets on ${w} (in ${i})`,
    trialCta: 'Try 7 days free', trialOn: 'Trial active', trialDone: 'Your trial week has started.', exhausted: 'You have reached the limit. Wait for the reset or move to a plan.',
    teamTitle: 'Your team', invite: 'Invite link', copy: 'Copy', copied: 'Copied', rotate: 'Create a new link',
    membersOf: (u: number, s: number) => `${u} of ${s} people`, remove: 'Remove', leave: 'Leave team', owner: 'Admin',
    faq: 'Questions',
    faqs: [
      ['How does the trial week work?', 'On Free you can turn on, once, a week with Gas 5.5, Liquid 6, Plasma 1.0, images and Deiza Code. No card needed. After 7 days you go back to Free with nothing to do and no charge.'],
      ['Is there a commitment?', 'No. It is a monthly or yearly subscription that renews until you cancel it from “Manage subscription”. If you cancel, the plan stays active until the end of the period you already paid and you are not charged again.'],
      ['What happens if I change plans?', 'When you upgrade you only pay the prorated difference for the rest of the period, and the new limit applies right away.'],
      ['How is usage measured?', 'Every answer counts what it really costs: what the model reads, writes and reasons. Gas counts less and Solid more. A window resets 5 hours after your first message and a weekly cap resets in full every 7 days.'],
      ['How do Team and Company work?', 'You choose how many people you are and pay for each. After paying you get an invite link: whoever joins with it has the plan on their own account, with private chats. You can remove anyone at any time.'],
      ['Can I gift a plan?', 'Yes. Friend, Signet and Ultra can be gifted as 30 days, one-off payment, no renewal. You get a code to give to anyone.'],
    ] as [string, string][],
    giftTitle: 'Gift Deiza', giftLead: '30 days of a plan, one-off payment, no renewal. You get a code to give to anyone.',
    welcome: 'It is active. Thank you for supporting Deiza.', goWorkspace: 'Go to the studio',
    teamFull: 'The team is full', errPortal: 'The subscription page could not be opened.',
  },
};

const eur = (n: number, lang: string) =>
  new Intl.NumberFormat(lang === 'es' ? 'es-ES' : 'en-IE', { style: 'currency', currency: 'EUR', minimumFractionDigits: n % 1 ? 2 : 0, maximumFractionDigits: n % 1 ? 2 : 0 }).format(n);

async function post(path: string, body: unknown) {
  const res = await fetch(`${API_URL}${path}`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify(body ?? {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

/** Capacity on a log scale from Free mode (12M/week) to Ultra (700M/week): one ruler shared by every card. */
const Capacity = ({ plan, label }: { plan: string; label: string }) => {
  const v = WEEKLY[plan];
  if (!v) return null;
  const lo = Math.log(8_000_000), hi = Math.log(700_000_000);
  const pct = Math.max(4, Math.min(100, ((Math.log(v) - lo) / (hi - lo)) * 100));
  return (
    <div className="mt-6" aria-label={label}>
      <div className="flex items-baseline justify-between font-body text-[11px] text-muted-foreground">
        <span className="uppercase tracking-[0.14em]">{label.split('·')[0]}</span>
        <span className="tabular-nums text-foreground/70">{label.split('·')[1]}</span>
      </div>
      <div className="relative mt-2 h-[6px] rounded-full bg-foreground/[0.07] overflow-hidden">
        <motion.div className="absolute inset-y-0 left-0 rounded-full bg-primary"
          initial={{ width: 0 }} whileInView={{ width: `${pct}%` }} viewport={{ once: true }}
          transition={{ duration: 0.9, ease: [0.16, 1, 0.3, 1] }} />
        {[25, 50, 75].map(t => <span key={t} className="absolute inset-y-0 w-px bg-background/80" style={{ left: `${t}%` }} />)}
      </div>
    </div>
  );
};

const Meter = ({ title, u, lang, c }: { title: string; u: Usage; lang: string; c: typeof COPY.es }) => {
  const pct = u.token_limit > 0 ? Math.min(100, Math.round((u.tokens_used / u.token_limit) * 100)) : 0;
  const wpct = Math.min(100, Math.max(0, u.weekly_pct || 0));
  const left = typeof u.reset_in_seconds === 'number' && u.reset_in_seconds > 0 ? countdownLabel(u.reset_in_seconds) : null;
  const weekIn = countdownLabel(u.weekly_reset_in_seconds ?? secondsUntil(u.weekly_reset_at));
  const weekWhen = resetDateLabel(u.weekly_reset_at, lang, true);
  const bar = (p: number, bad?: boolean) => (
    <div className="mt-1.5 h-[5px] rounded-full bg-foreground/[0.07] overflow-hidden">
      <div className={`h-full rounded-full transition-[width] duration-700 ${bad ? 'bg-destructive' : p >= 85 ? 'bg-amber-500' : 'bg-primary'}`} style={{ width: `${p}%` }} />
    </div>
  );
  return (
    <div className="min-w-0">
      <p className="font-body text-[12px] font-medium text-foreground/80">{title}</p>
      <div className="mt-3 grid grid-cols-2 gap-5">
        <div>
          <div className="flex justify-between font-body text-[11.5px] text-muted-foreground"><span>{c.window}</span><span className="tabular-nums">{pct}%</span></div>
          {bar(pct, u.exhausted && !u.weekly_exhausted)}
          {left && <p className="mt-1.5 font-body text-[11px] text-muted-foreground">{c.resetsIn} {left}</p>}
        </div>
        <div>
          <div className="flex justify-between font-body text-[11.5px] text-muted-foreground"><span>{c.week}</span><span className="tabular-nums">{Math.round(wpct)}%</span></div>
          {bar(wpct, u.weekly_exhausted)}
          {weekIn && weekWhen && <p className="mt-1.5 font-body text-[11px] text-muted-foreground">{c.resetsOn(weekWhen, weekIn)}</p>}
        </div>
      </div>
    </div>
  );
};

const Plans = () => {
  const { isAuthenticated } = useAuth();
  const { language } = useLanguage();
  const lang = language === 'es' ? 'es' : 'en';
  const c = COPY[lang];
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const native = isNative();

  const [tab, setTab] = useState<'personal' | 'teams'>(params.get('tab') === 'teams' ? 'teams' : 'personal');
  const [interval, setInterval] = useState<Interval>('monthly');
  const [seats, setSeats] = useState<Record<string, number>>({ team: 3, company: 5 });
  const [me, setMe] = useState<PlanResp | null>(null);
  const [team, setTeam] = useState<TeamResp | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [consent, setConsent] = useState<CheckoutIntent | null>(null);
  const [giftModal, setGiftModal] = useState<{ code: string; plan: string; redeemUrl: string } | null>(null);
  const [welcome, setWelcome] = useState(params.get('success') === '1' || params.get('success') === 'true');
  const [copied, setCopied] = useState(false);
  const [, tick] = useState(0);

  const current = (me?.plan || 'free').toLowerCase();

  const load = () => {
    if (!isAuthenticated) { setMe(null); setTeam(null); return; }
    fetch(`${API_URL}/api/plan`, { credentials: 'include', headers: authHeaders() })
      .then(r => (r.ok ? r.json() : null)).then(d => d && setMe(d)).catch(() => {});
    fetch(`${API_URL}/api/team`, { credentials: 'include', headers: authHeaders() })
      .then(r => (r.ok ? r.json() : null)).then(d => setTeam(d?.team || null)).catch(() => {});
  };
  useEffect(load, [isAuthenticated]);
  useEffect(() => { const id = window.setInterval(() => tick(x => x + 1), 30000); return () => window.clearInterval(id); }, []);
  useEffect(() => { if (['team', 'company'].includes(current)) setTab('teams'); }, [current]);

  // The webhook can land a moment after Stripe redirects back: refresh a few times.
  // instant activation v1: confirm the Checkout session right away (the plan is active before the webhook).
  useEffect(() => {
    if (!welcome || !isAuthenticated) return;
    const cs = params.get('cs');
    if (cs) {
      fetch(`${API_URL}/api/stripe/checkout/confirm`, {
        method: 'POST', credentials: 'include',
        headers: { ...authHeaders(), 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: cs }),
      }).then(() => load()).catch(() => {});
    }
    const ids = [1500, 4000, 9000, 20000].map(ms => window.setTimeout(load, ms));
    return () => ids.forEach(window.clearTimeout);
  }, [welcome, isAuthenticated]);

  // Gift bought: show the code (the webhook writes it, poll briefly).
  useEffect(() => {
    const sid = params.get('sid');
    if (params.get('gift_success') !== '1' || !sid) return;
    let tries = 0; let stop = false;
    const look = () => fetch(`${API_URL}/api/gifts/by-session/${encodeURIComponent(sid)}`)
      .then(r => (r.ok ? r.json() : null))
      .then(d => {
        if (stop) return;
        if (d?.found) setGiftModal({ code: d.code, plan: d.plan, redeemUrl: d.redeem_url });
        else if (++tries < 8) window.setTimeout(look, 1500);
      }).catch(() => {});
    look();
    return () => { stop = true; };
  }, [params]);

  const priceLabel = (key: string, s?: number) => {
    const p = PRICE[key];
    if (p.seat) return `${eur(p.m * (s || p.min || 1), lang)}${c.perMonth} · ${s} × ${eur(p.m, lang)}`;
    return interval === 'yearly' && p.y ? `${c.billedYearly(eur(p.y, lang))}` : `${eur(p.m, lang)}${c.perMonth}`;
  };

  const choose = (key: PlanKey) => {
    haptic('light');
    if (key === 'free') { navigate(isAuthenticated ? '/workspace' : '/login'); return; }
    if (key === 'enterprise') { window.location.href = 'mailto:hola@deiza.org?subject=Deiza%20Enterprise'; return; }
    if (!isAuthenticated) { navigate('/login?redirect=/plans'); return; }
    const name = c.plans[key].name;
    setConsent({ planKey: key, planName: name, priceLabel: priceLabel(key, seats[key]), interval, seats: seats[key] });
  };

  const gift = (key: PlanKey) => {
    haptic('light');
    if (!isAuthenticated) { navigate('/login?redirect=/plans'); return; }
    setConsent({ planKey: key, planName: c.plans[key].name, priceLabel: eur(PRICE[key].m, lang), gift: true });
  };

  const runCheckout = async (intent: CheckoutIntent) => {
    setBusy(intent.gift ? `gift-${intent.planKey}` : intent.planKey);
    try {
      const d = intent.gift
        ? await post('/api/gifts/checkout', { plan_key: intent.planKey })
        : await post('/api/stripe/checkout', { plan_key: intent.planKey, interval: intent.interval, seats: intent.seats });
      if (d.url) window.location.href = d.url;
      else throw new Error('no url');
    } catch (e: any) {
      haptic('error');
      toast.error(e?.message || 'Error');
      setBusy(null);
    }
    setConsent(null);
  };

  const startTrial = async () => {
    setBusy('trial');
    try { await post('/api/trial/start', {}); toast.success(c.trialDone); load(); }
    catch { toast.error('Error'); }
    setBusy(null);
  };

  const portal = async () => {
    setBusy('portal');
    try { const d = await post('/api/stripe/portal', {}); window.location.href = d.url; }
    catch { toast.error(c.errPortal); setBusy(null); }
  };

  const removeMember = async (id: number) => {
    await fetch(`${API_URL}/api/team/members/${id}`, { method: 'DELETE', credentials: 'include', headers: authHeaders() }).catch(() => {});
    load();
  };
  const rotate = async () => { try { await post('/api/team/invite/rotate', {}); load(); } catch { /* shown by state */ } };
  const copyInvite = async () => {
    if (!team?.invite_url) return;
    await navigator.clipboard.writeText(team.invite_url).catch(() => {});
    setCopied(true); window.setTimeout(() => setCopied(false), 1600);
  };

  const cards: PlanKey[] = tab === 'personal' ? ['free', 'friend', 'signet', 'ultra'] : ['team', 'company', 'enterprise'];
  const canManage = !!(me?.subscription || me?.has_stripe_customer || team?.is_owner);

  const usageLabel = (key: string) => {
    const ratio = WEEKLY[key] / WEEKLY.friend;
    const x = ratio >= 1 ? `${Number.isInteger(ratio) ? ratio : ratio.toFixed(1).replace('.', lang === 'es' ? ',' : '.')}×` : null;
    if (key === 'free') return `${c.usage}·Liquid 5.1`;
    if (key === 'friend') return `${c.usage}·${lang === 'es' ? 'base' : 'baseline'}`;
    return `${c.usage}${['team', 'company'].includes(key) ? (lang === 'es' ? ' por persona' : ' per person') : ''}·${x ? c.usageOf(x) : ''}`;
  };

  const cta = (key: PlanKey) => {
    if (key === current && key !== 'free') return { text: c.current, disabled: true };
    if (key === 'free') return { text: ['free', 'prueba'].includes(current) && isAuthenticated ? (current === 'prueba' ? c.trialOn : c.current) : c.start, disabled: ['free', 'prueba'].includes(current) && isAuthenticated };
    if (key === 'enterprise') return { text: c.contact, disabled: false };
    const paidNow = ['friend', 'signet', 'ultra'].includes(current) && me?.subscription;
    return { text: paidNow && ['friend', 'signet', 'ultra'].includes(key) ? c.change(c.plans[key].name) : c.choose(c.plans[key].name), disabled: false };
  };

  const mainUsage = me?.usage;

  return (
    <div className="min-h-dvh bg-background text-foreground">
      <header className="sticky top-0 z-30 flex items-center gap-3 px-4 h-[calc(56px+env(safe-area-inset-top,0px))] pt-[env(safe-area-inset-top,0px)] bg-background/85 backdrop-blur-xl border-b border-border/30">
        <button onClick={() => navigate(isAuthenticated ? '/workspace' : '/')} className="w-10 h-10 flex items-center justify-center rounded-full hover:bg-muted/70 transition-colors focus-ring" aria-label={c.back}>
          <ArrowLeft className="w-5 h-5 text-foreground/70" />
        </button>
        <button onClick={() => navigate('/')} className="flex items-center gap-2 focus-ring rounded-lg">
          <RoseMark size={22} mode="still" />
          <span className="font-display text-lg tracking-tight">Deiza</span>
        </button>
        {canManage && !native && (
          <button onClick={portal} disabled={busy === 'portal'} className="ml-auto font-body text-[13px] text-foreground/75 hover:text-foreground px-3 py-2 rounded-full hover:bg-muted/60 transition focus-ring inline-flex items-center gap-1.5">
            {busy === 'portal' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : null}{c.manage}
          </button>
        )}
      </header>

      <main className="mx-auto w-full max-w-[1180px] px-4 sm:px-8 pb-24">
        <AnimatePresence>
          {welcome && (
            <motion.div initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -6 }}
              className="mt-6 flex items-center gap-4 rounded-2xl border border-primary/25 bg-primary/[0.07] px-5 py-4">
              <RoseMark size={26} mode="still" />
              <p className="flex-1 font-body text-[14.5px] text-foreground">{c.welcome}</p>
              <button onClick={() => navigate('/workspace')} className="font-body text-[13px] font-medium rounded-full bg-foreground text-background px-4 py-2 hover:opacity-90 transition focus-ring">{c.goWorkspace}</button>
              <button onClick={() => { setWelcome(false); params.delete('success'); setParams(params, { replace: true }); }} aria-label="×" className="p-1.5 rounded-full hover:bg-muted focus-ring"><X className="w-4 h-4 text-muted-foreground" /></button>
            </motion.div>
          )}
        </AnimatePresence>

        {/* Hero */}
        <section className="pt-14 sm:pt-20 grid gap-8 lg:grid-cols-[1.25fr_1fr] lg:items-end">
          <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}>
            <p className="font-body text-[12px] font-medium uppercase tracking-[0.2em] text-primary">{c.kicker}</p>
            <h1 className="mt-4 font-display text-[40px] sm:text-[60px] leading-[1.02] tracking-[-0.02em]">
              {c.title.split('\n').map((line, i) => <span key={i}>{i > 0 && <br className="hidden sm:block" />}{i > 0 ? ' ' : ''}{line}</span>)}
            </h1>
          </motion.div>
          <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.6, delay: 0.08, ease: [0.16, 1, 0.3, 1] }}>
            <p className="font-body text-[16px] leading-relaxed text-muted-foreground max-w-md">{c.lead}</p>
          </motion.div>
        </section>

        {/* Controls */}
        <div className="mt-12 flex flex-wrap items-center justify-between gap-4 border-b border-border/50 pb-0">
          <div role="tablist" className="flex gap-7">
            {(['personal', 'teams'] as const).map(k => (
              <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
                className={`relative pb-3.5 font-body text-[15px] transition-colors focus-ring ${tab === k ? 'text-foreground' : 'text-muted-foreground hover:text-foreground/80'}`}>
                {k === 'personal' ? c.personal : c.teams}
                {tab === k && <motion.span layoutId="plans-tab" className="absolute left-0 right-0 -bottom-px h-[2px] bg-foreground" />}
              </button>
            ))}
          </div>
          {tab === 'personal' && (
            <div className="mb-3 inline-flex items-center rounded-full bg-foreground/[0.05] p-1 font-body text-[13px]">
              {(['monthly', 'yearly'] as const).map(k => (
                <button key={k} onClick={() => setInterval(k)} aria-pressed={interval === k}
                  className={`px-3.5 py-1.5 rounded-full transition focus-ring ${interval === k ? 'bg-card text-foreground shadow-sm' : 'text-muted-foreground'}`}>
                  {k === 'monthly' ? c.monthly : c.yearly}
                  {k === 'yearly' && <span className="ml-1.5 text-primary">· {c.save}</span>}
                </button>
              ))}
            </div>
          )}
        </div>

        {/* Cards */}
        <section className={`mt-8 grid gap-4 ${tab === 'personal' ? 'sm:grid-cols-2 xl:grid-cols-4' : 'md:grid-cols-3'}`}>
          {cards.map((key, i) => {
            const p = c.plans[key];
            const price = PRICE[key];
            const rec = key === 'signet';
            const action = cta(key);
            const monthly = price ? (interval === 'yearly' && price.y ? price.y / 12 : price.m) : null;
            return (
              <motion.article key={`${tab}-${key}`}
                initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.5, delay: 0.05 * i, ease: [0.16, 1, 0.3, 1] }}
                className={`relative flex flex-col rounded-[20px] p-6 sm:p-7 ${rec ? 'bg-card border-[1.5px] border-primary/55 shadow-[0_18px_50px_-24px_hsl(var(--primary)/0.45)]' : 'bg-card/70 border border-border/50'}`}>
                <div className="flex items-center justify-between gap-2 min-h-[22px]">
                  <h2 className="font-display text-[26px] tracking-tight leading-none">{p.name}</h2>
                  {rec && <span className="font-body text-[11px] font-medium rounded-full bg-primary text-primary-foreground px-2.5 py-1">{c.recommended}</span>}
                  {!rec && key === current && isAuthenticated && <span className="font-body text-[11px] rounded-full border border-border px-2.5 py-1 text-muted-foreground">{c.current}</span>}
                </div>
                <p className="mt-2 font-body text-[13.5px] text-muted-foreground">{p.who}</p>

                <div className="mt-6 min-h-[64px]">
                  {key === 'enterprise' ? (
                    <p className="font-display text-[34px] tracking-tight leading-none">{lang === 'es' ? 'A medida' : 'Custom'}</p>
                  ) : (
                    <>
                      <p className="flex items-baseline gap-1.5">
                        <span className="font-display text-[44px] tracking-[-0.02em] leading-none tabular-nums">{eur(Math.round((monthly || 0) * 100) / 100, lang)}</span>
                        <span className="font-body text-[13px] text-muted-foreground">{price.seat ? c.perSeat : key === 'free' ? '' : c.perMonth}</span>
                      </p>
                      {interval === 'yearly' && price.y && !price.seat && (
                        <p className="mt-1.5 font-body text-[12px] text-muted-foreground">{c.billedYearly(eur(price.y, lang))}</p>
                      )}
                    </>
                  )}
                </div>

                <p className="mt-4 font-body text-[13.5px] leading-relaxed text-foreground/70">{(p as any).summary}</p>

                {price?.seat && (
                  <div className="mt-4 flex items-center justify-between rounded-xl bg-foreground/[0.04] px-3 py-2">
                    <span className="font-body text-[12.5px] text-muted-foreground inline-flex items-center gap-1.5"><Users className="w-3.5 h-3.5" />{c.seats}</span>
                    <div className="flex items-center gap-1">
                      <button aria-label="−" onClick={() => setSeats(s => ({ ...s, [key]: Math.max(price.min!, (s[key] || price.min!) - 1) }))} className="w-7 h-7 rounded-full hover:bg-muted flex items-center justify-center focus-ring"><Minus className="w-3.5 h-3.5" /></button>
                      <span className="w-8 text-center font-body text-[14px] tabular-nums">{seats[key]}</span>
                      <button aria-label="+" onClick={() => setSeats(s => ({ ...s, [key]: Math.min(price.max!, (s[key] || price.min!) + 1) }))} className="w-7 h-7 rounded-full hover:bg-muted flex items-center justify-center focus-ring"><Plus className="w-3.5 h-3.5" /></button>
                    </div>
                  </div>
                )}

                {native && key !== 'free' ? (
                  <p className="mt-6 font-body text-[12.5px] text-muted-foreground">{c.nativeNote}</p>
                ) : (
                  <button onClick={() => choose(key)} disabled={action.disabled || busy === key}
                    className={`mt-6 w-full inline-flex items-center justify-center gap-2 rounded-full py-3 font-body text-[14px] font-medium transition focus-ring disabled:cursor-default ${
                      action.disabled ? 'bg-foreground/[0.05] text-muted-foreground'
                        : rec ? 'bg-primary text-primary-foreground hover:brightness-110'
                        : 'bg-foreground text-background hover:opacity-90'}`}>
                    {busy === key ? <Loader2 className="w-4 h-4 animate-spin" /> : null}
                    {busy === key ? c.opening : action.text}
                    {key === 'enterprise' && <ArrowUpRight className="w-4 h-4" />}
                  </button>
                )}

                {key === 'free' && isAuthenticated && me?.trial_available && !native && (
                  <button onClick={startTrial} disabled={busy === 'trial'}
                    className="mt-2 w-full inline-flex items-center justify-center gap-2 rounded-full border border-primary/40 py-2.5 font-body text-[13.5px] text-primary hover:bg-primary/5 transition focus-ring">
                    {busy === 'trial' && <Loader2 className="w-4 h-4 animate-spin" />}{c.trialCta}
                  </button>
                )}
                {WEEKLY[key] && <Capacity plan={key} label={usageLabel(key)} />}

                <ul className="mt-6 space-y-3 border-t border-border/40 pt-5">
                  {p.features.map(f => (
                    <li key={f} className="flex gap-2.5 font-body text-[13.5px] leading-snug text-foreground/85">
                      <Check className="mt-[2px] w-4 h-4 shrink-0 text-primary" strokeWidth={2.2} />{f}
                    </li>
                  ))}
                </ul>
              </motion.article>
            );
          })}
        </section>
        <p className="mt-5 font-body text-[12.5px] text-muted-foreground">{c.vat}</p>

        {/* Your usage + team */}
        {isAuthenticated && mainUsage && (
          <section className="mt-16 rounded-[20px] border border-border/50 bg-card/60 p-6 sm:p-8">
            <div className="flex flex-wrap items-baseline justify-between gap-3">
              <h2 className="font-display text-[26px] tracking-tight">{c.you}</h2>
              <p className="font-body text-[13px] text-muted-foreground">
                {current === 'prueba' ? c.trialOn : ((c.plans as any)[current]?.name || current)}
                {me?.team ? ` · ${me.team.name}` : ''}
                {me?.days_remaining != null && current !== 'free' ? ` · ${current === 'prueba' ? (lang === 'es' ? `quedan ${me.days_remaining} días de prueba` : `${me.days_remaining} trial days left`) : (lang === 'es' ? `${me.days_remaining} días hasta la renovación` : `${me.days_remaining} days to renewal`)}` : ''}
              </p>
            </div>
            <div className="mt-6">
              <Meter title={current === 'free' ? 'Liquid 5.1' : (lang === 'es' ? 'Tu plan' : 'Your plan')} u={mainUsage} lang={lang} c={c} />
            </div>
            {mainUsage.exhausted && <p className="mt-5 font-body text-[13px] text-destructive">{c.exhausted}</p>}
          </section>
        )}

        {team && (
          <section className="mt-6 rounded-[20px] border border-border/50 bg-card/60 p-6 sm:p-8">
            <div className="flex flex-wrap items-baseline justify-between gap-3">
              <h2 className="font-display text-[26px] tracking-tight">{c.teamTitle} · {team.name}</h2>
              <p className="font-body text-[13px] text-muted-foreground">{c.plans[team.plan as PlanKey]?.name} · {c.membersOf(team.used, team.seats)}</p>
            </div>
            {team.is_owner && team.invite_url && (
              <div className="mt-5">
                <p className="font-body text-[12px] uppercase tracking-[0.14em] text-muted-foreground">{c.invite}</p>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <code className="flex-1 min-w-0 truncate rounded-xl bg-foreground/[0.05] px-3.5 py-2.5 font-mono text-[12.5px]">{team.invite_url}</code>
                  <button onClick={copyInvite} className="inline-flex items-center gap-1.5 rounded-full bg-foreground text-background px-4 py-2.5 font-body text-[13px] focus-ring">
                    {copied ? <CheckCheck className="w-4 h-4" /> : <Copy className="w-4 h-4" />}{copied ? c.copied : c.copy}
                  </button>
                  <button onClick={rotate} className="rounded-full px-4 py-2.5 font-body text-[13px] text-muted-foreground hover:bg-muted focus-ring">{c.rotate}</button>
                </div>
                {team.used >= team.seats && <p className="mt-2 font-body text-[12.5px] text-amber-600">{c.teamFull}</p>}
              </div>
            )}
            <ul className="mt-6 divide-y divide-border/40">
              {team.members.map(m => (
                <li key={m.id} className="flex items-center justify-between gap-3 py-3">
                  <div className="min-w-0">
                    <p className="font-body text-[14px] truncate">{m.name || m.email || '—'}{m.owner && <span className="ml-2 text-[11.5px] text-primary">{c.owner}</span>}</p>
                    {m.email && <p className="font-body text-[12px] text-muted-foreground truncate">{m.email}</p>}
                  </div>
                  {!m.owner && (team.is_owner) && (
                    <button onClick={() => removeMember(m.id)} className="font-body text-[12.5px] text-muted-foreground hover:text-destructive px-3 py-1.5 rounded-full hover:bg-muted focus-ring">{c.remove}</button>
                  )}
                </li>
              ))}
            </ul>
          </section>
        )}

        {/* Guide */}
        <section className="mt-20 grid gap-8 lg:grid-cols-[1fr_2fr]">
          <h2 className="font-display text-[30px] sm:text-[36px] tracking-tight">{c.guide}</h2>
          <ul className="divide-y divide-border/50 border-t border-border/50">
            {c.guideRows.map(([who, key]) => (
              <li key={key}>
                <button onClick={() => { setTab(['team', 'company'].includes(key) ? 'teams' : 'personal'); window.scrollTo({ top: 0, behavior: 'smooth' }); }}
                  className="group w-full flex items-center justify-between gap-6 py-5 text-left focus-ring rounded">
                  <span className="font-body text-[15.5px] text-foreground/85">{who}</span>
                  <span className="flex items-baseline gap-2 shrink-0">
                    <span className="font-display text-[22px] tracking-tight group-hover:text-primary transition-colors">{c.plans[key].name}</span>
                    <span className="font-body text-[12.5px] text-muted-foreground tabular-nums">{eur(PRICE[key].m, lang)}{PRICE[key].seat ? c.perSeat : c.perMonth}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>

        {/* Compare */}
        {tab === 'personal' && (
          <section className="mt-20">
            <h2 className="font-display text-[30px] sm:text-[36px] tracking-tight">{c.compare}</h2>
            <div className="mt-6 overflow-x-auto -mx-4 px-4">
              <table className="w-full min-w-[720px] border-collapse font-body text-[13.5px]">
                <thead>
                  <tr className="border-b border-foreground/15">
                    <th className="w-[26%] py-3 text-left font-normal text-muted-foreground" />
                    {(['free', 'friend', 'signet', 'ultra'] as const).map(k => (
                      <th key={k} className={`w-[18.5%] py-3 px-3 text-left font-display text-[18px] font-normal tracking-tight ${k === 'signet' ? 'text-primary' : ''}`}>{c.plans[k].name}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {c.rows.map(row => (
                    <tr key={String(row[0])} className="border-b border-border/40">
                      <td className="py-3.5 pr-4 text-muted-foreground">{row[0]}</td>
                      {row.slice(1).map((v, j) => (
                        <td key={j} className="py-3.5 px-3 text-foreground/90 tabular-nums">
                          {v === true ? <Check className="w-4 h-4 text-primary" /> : v === false ? <span className="text-muted-foreground/50">—</span> : v}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {/* Gift */}
        {!native && tab === 'personal' && (
          <section className="mt-20 grid gap-6 rounded-[20px] bg-foreground text-background p-7 sm:p-10 md:grid-cols-[1fr_auto] md:items-center">
            <div>
              <h2 className="font-display text-[30px] tracking-tight flex items-center gap-3"><Gift className="w-6 h-6 opacity-80" />{c.giftTitle}</h2>
              <p className="mt-2 font-body text-[14.5px] opacity-75 max-w-lg">{c.giftLead}</p>
            </div>
            <div className="flex flex-wrap gap-2">
              {(['friend', 'signet', 'ultra'] as const).map(k => (
                <button key={k} onClick={() => gift(k)} disabled={busy === `gift-${k}`}
                  className="rounded-full border border-background/25 px-4 py-2.5 font-body text-[13.5px] hover:bg-background/10 transition focus-ring">
                  {busy === `gift-${k}` ? c.opening : `${c.plans[k].name} · ${eur(PRICE[k].m, lang)}`}
                </button>
              ))}
            </div>
          </section>
        )}

        {/* FAQ */}
        <section className="mt-20 grid gap-8 lg:grid-cols-[1fr_2fr]">
          <h2 className="font-display text-[30px] sm:text-[36px] tracking-tight">{c.faq}</h2>
          <div className="divide-y divide-border/50 border-t border-border/50">
            {c.faqs.map(([q, a]) => (
              <details key={q} className="group py-5">
                <summary className="flex cursor-pointer list-none items-center justify-between gap-6 font-body text-[15.5px] text-foreground focus-ring rounded">
                  {q}<Plus className="w-4 h-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-45" />
                </summary>
                <p className="mt-3 font-body text-[14.5px] leading-relaxed text-muted-foreground max-w-2xl">{a}</p>
              </details>
            ))}
          </div>
        </section>
      </main>

      <CheckoutConsent intent={consent} onClose={() => setConsent(null)} onConfirmed={runCheckout} />
      {giftModal && <GiftCodeModal code={giftModal.code} plan={giftModal.plan} redeemUrl={giftModal.redeemUrl} language={language} onClose={() => setGiftModal(null)} />}
    </div>
  );
};

export default Plans;
