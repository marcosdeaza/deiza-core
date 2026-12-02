import { useEffect, useState } from 'react';

/**
 * Launch window for Liquid 5. After this date the one-time announcement stops
 * showing to new accounts and the "Nuevo" badge disappears from the model list.
 * Everything else (news page, docs) stays.
 */
export const LIQUID5_LAUNCH_UNTIL = '2026-09-25T23:59:59';

export const liquid5LaunchActive = (): boolean => Date.now() < new Date(LIQUID5_LAUNCH_UNTIL).getTime();

/**
 * Launch window for Solid 5: one-time announcement for accounts opening the workspace
 * and the "Nuevo" badge in the model list. It ended when Liquid 5.5 launched (12-oct):
 * only the newest model carries the badge.
 */
export const SOLID5_LAUNCH_UNTIL = '2026-10-12T00:00:00+02:00';

export const solid5LaunchActive = (): boolean => Date.now() < new Date(SOLID5_LAUNCH_UNTIL).getTime();

/** Launch window for Deiza for desktop: one-time announcement and the sidebar card. */
export const DESKTOP_LAUNCH_UNTIL = '2026-11-15T23:59:59';

export const desktopLaunchActive = (): boolean => Date.now() < new Date(DESKTOP_LAUNCH_UNTIL).getTime();

/** Midnight in Madrid, explicitly offset so every locale launches together. */
export const LIQUID55_AT = '2026-10-12T00:00:00+02:00';
export const LIQUID55_LAUNCH_UNTIL = '2026-10-31T23:59:59+01:00';
export const liquid55Live = (now = Date.now()): boolean => now >= Date.parse(LIQUID55_AT);
export const liquid55LaunchActive = (): boolean => Date.now() <= Date.parse(LIQUID55_LAUNCH_UNTIL);
/** The "Nuevo" badge on Liquid 5.5 ended when GAS 5.5 launched: only the newest model carries it. */
export const LIQUID55_NEW_UNTIL = '2026-10-18T17:00:00+02:00';
export const liquid55NewActive = (): boolean => liquid55Live() && Date.now() < Date.parse(LIQUID55_NEW_UNTIL);
export const liquidName = (): string => liquid6Live() ? 'Liquid 6' : liquid55Live() ? 'Liquid 5.5' : 'Liquid 5.1';
/** The Liquid in More models: 5.1 until Liquid 6 launches, then 5.5 (the 'liquid51' slot keeps saved choices working). */
export const legacyLiquidName = (): string => liquid6Live() ? 'Liquid 5.5' : 'Liquid 5.1';

/** Liquid 6 is live on every plan. Brought forward on 9 Nov 2026 (it was planned for Friday 13 at 00:00 Madrid). */
export const LIQUID6_AT = '2026-11-09T00:00:00+01:00';
/** The "Nuevo" badge on Liquid 6 lasts three weeks. */
export const LIQUID6_NEW_UNTIL = '2026-12-04T00:00:00+01:00';
export const liquid6Live = (now = Date.now()): boolean => now >= Date.parse(LIQUID6_AT);
export const liquid6NewActive = (): boolean => liquid6Live() && Date.now() < Date.parse(LIQUID6_NEW_UNTIL);

/** Plasma 1.0 (2-dic-2026): between Liquid and Solid, live everywhere from launch. The "Nuevo" badge lasts three weeks. */
export const PLASMA_AT = '2026-12-02T00:00:00+01:00';
export const PLASMA_NEW_UNTIL = '2026-12-23T23:59:59+01:00';
export const plasmaLive = (now = Date.now()): boolean => now >= Date.parse(PLASMA_AT);
export const plasmaNewActive = (): boolean => plasmaLive() && Date.now() < Date.parse(PLASMA_NEW_UNTIL);

/** Solid 5.5 launches on paid plans (Friend, Signet) the day the announcement goes out: 7 Nov 2026, Madrid time. */
export const SOLID55_AT = '2026-11-07T00:00:00+01:00';
export const SOLID55_LAUNCH_UNTIL = '2026-11-30T23:59:59+01:00';
/** The "Nuevo" badge on Solid 5.5 lasts three weeks; after that it is just the current Solid. */
export const SOLID55_NEW_UNTIL = '2026-11-28T23:59:59+01:00';
export const solid55Live = (now = Date.now()): boolean => now >= Date.parse(SOLID55_AT);
export const solid55LaunchActive = (): boolean => Date.now() <= Date.parse(SOLID55_LAUNCH_UNTIL);
export const solid55NewActive = (): boolean => solid55Live() && Date.now() < Date.parse(SOLID55_NEW_UNTIL);
export const solidName = (): string => solid55Live() ? 'Solid 5.5' : 'Solid 5';

/** Refresh mounted pages at the boundary and after a suspended browser resumes. */
export function useSolid55Live(): boolean {
  const [live, setLive] = useState(solid55Live);
  useEffect(() => {
    const refresh = () => setLive(solid55Live());
    const remaining = Date.parse(SOLID55_AT) - Date.now();
    const timer = remaining > 0 && remaining <= 2147483647 ? window.setTimeout(refresh, remaining + 10) : undefined;
    const interval = window.setInterval(refresh, 60000);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => { window.clearTimeout(timer); window.clearInterval(interval); window.removeEventListener('focus', refresh); document.removeEventListener('visibilitychange', refresh); };
  }, []);
  return live;
}

/** Refresh mounted pages at the boundary and after a suspended browser resumes. */
export function useLiquid55Live(): boolean {
  const [live, setLive] = useState(liquid55Live);
  useEffect(() => {
    const refresh = () => setLive(liquid55Live());
    const remaining = Date.parse(LIQUID55_AT) - Date.now();
    const timer = remaining > 0 && remaining <= 2147483647 ? window.setTimeout(refresh, remaining + 10) : undefined;
    const interval = window.setInterval(refresh, 60000);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => { window.clearTimeout(timer); window.clearInterval(interval); window.removeEventListener('focus', refresh); document.removeEventListener('visibilitychange', refresh); };
  }, []);
  return live;
}

/** Refresh mounted pages at the Liquid 6 boundary and after a suspended browser resumes. */
export function useLiquid6Live(): boolean {
  const [live, setLive] = useState(liquid6Live);
  useEffect(() => {
    const refresh = () => setLive(liquid6Live());
    const remaining = Date.parse(LIQUID6_AT) - Date.now();
    const timer = remaining > 0 && remaining <= 2147483647 ? window.setTimeout(refresh, remaining + 10) : undefined;
    const interval = window.setInterval(refresh, 60000);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => { window.clearTimeout(timer); window.clearInterval(interval); window.removeEventListener('focus', refresh); document.removeEventListener('visibilitychange', refresh); };
  }, []);
  return live;
}
