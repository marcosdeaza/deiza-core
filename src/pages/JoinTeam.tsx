import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Loader2, Users } from 'lucide-react';
import { useAuth } from '@/contexts/AuthContext';
import { useLanguage } from '@/contexts/LanguageContext';
import RoseMark from '@/components/deiza/RoseMark';
import { authHeaders } from '@/services/api';

const API_URL = import.meta.env.VITE_API_URL ?? '';

/** plans v4: /join/:code — accept a Team / Company invite. */
const JoinTeam = () => {
  const { code = '' } = useParams();
  const { isAuthenticated } = useAuth();
  const { language } = useLanguage();
  const es = language === 'es';
  const navigate = useNavigate();
  const [info, setInfo] = useState<{ valid: boolean; name?: string; plan?: string; owner?: string; full?: boolean } | null>(null);
  const [state, setState] = useState<'idle' | 'busy' | 'done' | 'error'>('idle');
  const [error, setError] = useState('');

  useEffect(() => {
    fetch(`${API_URL}/api/team/invite/${encodeURIComponent(code)}`)
      .then(r => r.json()).then(setInfo).catch(() => setInfo({ valid: false }));
  }, [code]);

  const join = async () => {
    if (!isAuthenticated) { navigate(`/login?redirect=/join/${encodeURIComponent(code)}`); return; }
    setState('busy');
    const res = await fetch(`${API_URL}/api/team/join`, {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...authHeaders() }, body: JSON.stringify({ code }),
    });
    const d = await res.json().catch(() => ({}));
    if (res.ok) { setState('done'); return; }
    setState('error');
    setError(d.error === 'team_full' ? (es ? 'El equipo ya está completo. Pide al administrador que añada más personas.' : 'The team is full. Ask the admin to add more people.')
      : d.error === 'has_subscription' ? (es ? 'Ya tienes una suscripción personal. Cancélala en Planes → Gestionar suscripción y vuelve a este enlace.' : 'You already have a personal subscription. Cancel it in Plans → Manage subscription and open this link again.')
      : (es ? 'Este enlace ya no es válido. Pide uno nuevo al administrador.' : 'This link is no longer valid. Ask the admin for a new one.'));
  };

  const plan = info?.plan === 'company' ? 'Company' : 'Team';
  return (
    <div className="min-h-dvh bg-background text-foreground flex items-center justify-center px-5">
      <div className="w-full max-w-md rounded-[22px] border border-border/50 bg-card p-8 text-center">
        <div className="mx-auto w-fit"><RoseMark size={34} mode="still" /></div>
        {!info ? (
          <Loader2 className="mx-auto mt-8 w-5 h-5 animate-spin text-muted-foreground" />
        ) : !info.valid ? (
          <>
            <h1 className="mt-6 font-display text-[28px] tracking-tight">{es ? 'Invitación no válida' : 'Invalid invite'}</h1>
            <p className="mt-3 font-body text-[14.5px] text-muted-foreground">{es ? 'El enlace ha caducado o se ha cambiado. Pide uno nuevo a quien te invitó.' : 'The link has expired or was changed. Ask whoever invited you for a new one.'}</p>
          </>
        ) : state === 'done' ? (
          <>
            <h1 className="mt-6 font-display text-[28px] tracking-tight">{es ? `Ya estás en ${info.name}` : `You are in ${info.name}`}</h1>
            <p className="mt-3 font-body text-[14.5px] text-muted-foreground">{es ? `Tu cuenta tiene ahora el plan ${plan}. Tus chats siguen siendo privados.` : `Your account now has the ${plan} plan. Your chats stay private.`}</p>
            <button onClick={() => navigate('/workspace')} className="mt-7 w-full rounded-full bg-foreground text-background py-3 font-body text-[14px] font-medium focus-ring">{es ? 'Ir al estudio' : 'Go to the studio'}</button>
          </>
        ) : (
          <>
            <p className="mt-6 font-body text-[12px] uppercase tracking-[0.18em] text-primary">Deiza {plan}</p>
            <h1 className="mt-2 font-display text-[28px] tracking-tight leading-tight">{es ? `${info.owner} te invita a ${info.name}` : `${info.owner} invites you to ${info.name}`}</h1>
            <p className="mt-3 font-body text-[14.5px] text-muted-foreground">{es ? `Tendrás el plan ${plan} en tu propia cuenta, pagado por el equipo. Nadie del equipo puede ver tus chats.` : `You get the ${plan} plan on your own account, paid by the team. Nobody on the team can see your chats.`}</p>
            {state === 'error' && <p className="mt-4 font-body text-[13.5px] text-destructive">{error}</p>}
            <button onClick={join} disabled={state === 'busy' || info.full}
              className="mt-7 w-full inline-flex items-center justify-center gap-2 rounded-full bg-primary text-primary-foreground py-3 font-body text-[14px] font-medium hover:brightness-110 transition focus-ring disabled:opacity-50">
              {state === 'busy' ? <Loader2 className="w-4 h-4 animate-spin" /> : <Users className="w-4 h-4" />}
              {info.full ? (es ? 'Equipo completo' : 'Team full') : isAuthenticated ? (es ? 'Unirme al equipo' : 'Join the team') : (es ? 'Entrar para unirme' : 'Sign in to join')}
            </button>
          </>
        )}
      </div>
    </div>
  );
};

export default JoinTeam;
