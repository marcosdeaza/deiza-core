import { useEffect, useState } from 'react';

// Opt-in build gate: preparing the source never publishes or activates the model.
export const GAS55_AT = '2026-10-18T17:00:00+02:00';
export const GAS55_UNTIL = '2026-11-02T00:00:00+01:00';
export const gas55Ready = (): boolean => import.meta.env.VITE_GAS55_READY === '1';
export const gas55Live = (now = Date.now()): boolean => gas55Ready() && now >= Date.parse(GAS55_AT);
export const gas55LaunchActive = (): boolean => gas55Live() && Date.now() < Date.parse(GAS55_UNTIL);
/** The "Nuevo" badge in the model list: the first 7 days after launch. */
export const GAS55_NEW_UNTIL = '2026-10-25T17:00:00+02:00';
export const gas55NewActive = (): boolean => gas55Live() && Date.now() < Date.parse(GAS55_NEW_UNTIL);
export const gasName = (): string => gas55Live() ? 'GAS 5.5' : 'Gas 4.5';

export const gas55Media = (live = gas55Live()) => live
  ? { video: '/art/gas55-disponible.mp4', poster: '/art/gas55-disponible-poster-horizontal.png' }
  : { video: '/art/gas55-anuncio.mp4', poster: '/art/gas55-anuncio-poster-horizontal.png' };


export function useGas55Live(): boolean {
  const [live, setLive] = useState(gas55Live);
  useEffect(() => {
    const refresh = () => setLive(gas55Live());
    const remaining = Date.parse(GAS55_AT) - Date.now();
    const timer = gas55Ready() && remaining > 0 && remaining <= 2147483647 ? window.setTimeout(refresh, remaining + 10) : undefined;
    const interval = window.setInterval(refresh, 60000);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => { window.clearTimeout(timer); window.clearInterval(interval); window.removeEventListener('focus', refresh); document.removeEventListener('visibilitychange', refresh); };
  }, []);
  return live;
}
