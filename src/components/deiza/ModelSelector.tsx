import { useState, useRef, useEffect, useLayoutEffect } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { ChevronDown, Lock, Check } from 'lucide-react';
import { useLanguage } from '@/contexts/LanguageContext';
import { solid5LaunchActive, liquid55Live, liquid55NewActive, useLiquid55Live, solid55Live, solid55NewActive, useSolid55Live, liquid6Live, liquid6NewActive, useLiquid6Live, plasmaLive, plasmaNewActive } from '@/lib/launch';
import { gas55Live, gas55Ready, gas55NewActive, useGas55Live } from '@/lib/gas55Launch';
import { haptic } from '@/lib/native';

export type ModelKey = 'gas' | 'gas45' | 'liquid' | 'plasma' | 'solid' | 'liquid51' | 'solid5' | 'fast' | 'pro' | 'ultra';
/** deiza auto v1: how hard the model thinks (medium = Deiza decides per question) */
export type Effort = 'low' | 'medium' | 'high' | 'max';
export const EFFORTS: Effort[] = ['low', 'medium', 'high', 'max'];

interface ModelSelectorProps {
  model: ModelKey;
  onModelChange: (model: ModelKey) => void;
  userPlan?: string;
  onUpgradeClick?: () => void;
  hideFast?: boolean;
  effort?: Effort;
  onEffortChange?: (e: Effort) => void;
  align?: 'left' | 'right';
}

type Family = 'gas' | 'liquid' | 'plasma' | 'solid';

interface ModelMeta {
  key: ModelKey;
  family: Family;
  name: string;        // "Liquid"
  version: string;     // "5"
  /** i18n keys: model.<key>.tag / model.<key>.detail */
  plans: readonly string[];
  legacy?: boolean;
  isNew?: boolean;
}

/** Public model lineup — Gas 4.5 · Liquid 5.1 · Solid 5. */
export const getModels = (): ModelMeta[] => [
  {
    key: 'gas', family: 'gas', name: gas55Live() ? 'GAS' : 'Gas', version: gas55Live() ? '5.5' : '4.5', isNew: gas55Live(),
    plans: ['free', 'prueba', 'friend', 'signet', 'ultra', 'team', 'company'],
  },
  {
    key: 'liquid', family: 'liquid', name: 'Liquid', version: liquid6Live() ? '6' : liquid55Live() ? '5.5' : '5.1',
    isNew: liquid6Live() || liquid55Live(),
    plans: ['free', 'prueba', 'friend', 'signet', 'ultra', 'team', 'company'],
  },
  // plasma 1.0 v1: between Liquid and Solid
  ...(plasmaLive() ? [{ key: 'plasma' as ModelKey, family: 'plasma' as Family, name: 'Plasma', version: '1.0', isNew: true,
    plans: ['prueba', 'friend', 'signet', 'ultra', 'team', 'company'] as readonly string[] }] : []),
  {
    key: 'solid', family: 'solid', name: 'Solid', version: solid55Live() ? '5.5' : '5',
    plans: ['friend', 'signet', 'ultra', 'team', 'company'],
    isNew: true,
  },
  ...(gas55Live() ? [{ key: 'gas45' as ModelKey, family: 'gas' as Family, name: 'Gas', version: '4.5', plans: ['free', 'prueba', 'friend', 'signet', 'ultra', 'team', 'company'], legacy: true }] : []),
  ...(solid55Live() ? [{ key: 'solid5' as ModelKey, family: 'solid' as Family, name: 'Solid', version: '5', plans: ['friend', 'signet', 'ultra', 'team', 'company'], legacy: true }] : []),
  // liquid 6 v1: the 'liquid51' slot is the previous Liquid — 5.1 until Liquid 6 launches, then 5.5 (5.1 retires)
  ...(liquid55Live() ? [{ key: 'liquid51' as ModelKey, family: 'liquid' as Family, name: 'Liquid', version: liquid6Live() ? '5.5' : '5.1', plans: ['free', 'prueba', 'friend', 'signet', 'ultra', 'team', 'company'], legacy: true }] : []),
];

// Vainilla was retired; a saved choice of it now opens Gas
const LEGACY_ALIASES: Record<string, ModelKey> = { fast: 'gas', pro: 'liquid', ultra: 'solid', vainilla: 'gas' };

export const resolveModel = (m: ModelKey): ModelMeta =>
  getModels().find(x => x.key === (LEGACY_ALIASES[m] || m)) || getModels()[1];

const FAMILY_DOT: Record<Family, string> = {
  gas: 'bg-amber-400/90',
  liquid: 'bg-primary',
  plasma: 'bg-rose-400/90',
  solid: 'bg-violet-400/90',
};

interface RowProps {
  m: ModelMeta;
  index: number;
  selected: boolean;
  hasAccess: boolean;
  t: (k: string) => string;
  onSelect: (m: ModelMeta) => void;
}

const ModelRow = ({ m, selected, hasAccess, t, onSelect }: RowProps) => (
  <button
    type="button"
    onClick={() => onSelect(m)}
    className={`group w-full flex items-start gap-3 px-3 py-2.5 rounded-xl text-left transition-colors focus-ring ${
      selected ? 'bg-primary/[0.08]' : 'hover:bg-muted/50'
    } ${!hasAccess ? 'opacity-70' : ''}`}
    role="option"
    aria-selected={selected}
  >
    <span className="mt-[7px] w-1.5 h-1.5 rounded-full shrink-0" aria-hidden="true">
      <span className={`block w-1.5 h-1.5 rounded-full ${FAMILY_DOT[m.family]} ${selected ? '' : 'opacity-60'}`} />
    </span>
    <span className="flex-1 min-w-0">
      <span className="flex items-baseline gap-1.5">
        <span className={`font-body text-[13px] font-semibold ${selected ? 'text-foreground' : 'text-foreground/85'}`}>
          {m.name} <span className="font-medium text-foreground/60">{m.version}</span>
        </span>
        {m.isNew && (m.key === 'plasma' ? plasmaNewActive() : m.key === 'gas' ? gas55NewActive() : m.key === 'liquid' ? (liquid6Live() ? liquid6NewActive() : liquid55NewActive()) : solid55Live() ? solid55NewActive() : solid5LaunchActive()) && (
          <span className="font-body text-[9px] font-semibold uppercase tracking-[0.12em] text-primary/80 border border-primary/30 rounded-full px-1.5 py-[1px] leading-none">
            {t('model.new')}
          </span>
        )}
      </span>
      <span className="block font-body text-[11px] text-muted-foreground/75 leading-snug mt-0.5">
        {t(`model.${m.key === 'gas' && gas55Live() ? 'gas55' : m.key}.tag`)}
      </span>
      <span className="hidden sm:block font-body text-[11px] text-muted-foreground/50 leading-snug mt-1 max-w-[260px]">
        {t(`model.${m.key === 'gas' && gas55Live() ? 'gas55' : m.key}.detail`)}
      </span>
    </span>
    <span className="mt-1 shrink-0 w-4 flex justify-end">
      {!hasAccess ? (
        <Lock className="w-3.5 h-3.5 text-muted-foreground/45" aria-hidden="true" />
      ) : selected ? (
        <Check className="w-3.5 h-3.5 text-primary" strokeWidth={2.5} aria-hidden="true" />
      ) : null}
    </span>
  </button>
);

const ModelSelectorInner = ({ model, onModelChange, userPlan = 'free', onUpgradeClick, effort = 'medium', onEffortChange, align = 'left' }: ModelSelectorProps) => {
  const [open, setOpen] = useState(false);
  const [showMore, setShowMore] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const justOpenedRef = useRef(false);
  const { t } = useLanguage();

  useLayoutEffect(() => {
    if (!open) return;
    const position = () => {
      const menu = menuRef.current, anchor = containerRef.current;
      if (!menu || !anchor) return;
      const rect = anchor.getBoundingClientRect();
      const desired = align === 'right' ? rect.right - menu.offsetWidth : rect.left;
      const left = Math.max(12, Math.min(desired, window.innerWidth - menu.offsetWidth - 12));
      menu.style.left = `${left - rect.left}px`;
      menu.style.right = 'auto';
      menu.style.maxHeight = `${Math.max(84, rect.top - 12)}px`;
    };
    position();
    const observer = new ResizeObserver(position);
    if (containerRef.current) observer.observe(containerRef.current);
    window.addEventListener('resize', position);
    return () => { observer.disconnect(); window.removeEventListener('resize', position); };
  }, [open, align]);

  useEffect(() => {
    if (!open) return;
    const handler = (e: MouseEvent | TouchEvent) => {
      if (justOpenedRef.current) {
        justOpenedRef.current = false;
        return;
      }
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', handler);
    document.addEventListener('touchstart', handler, { passive: true });
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', handler);
      document.removeEventListener('touchstart', handler);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const live55 = useLiquid55Live();
  const live6 = useLiquid6Live();
  useSolid55Live();
  const gasLive = useGas55Live();
  const current = resolveModel(model);
  const supportsEffort = current.family !== 'gas' || (current.key === 'gas' && gasLive);
  useEffect(() => { if (current.legacy) setShowMore(true); }, [current.legacy]);

  const handleSelect = (m: ModelMeta) => {
    const hasAccess = m.plans.includes(userPlan);
    if (!hasAccess) {
      haptic('warning');
      onUpgradeClick?.();
      setOpen(false);
      return;
    }
    haptic('selection');
    onModelChange(m.key);
    setOpen(false);
  };

  const handleToggle = () => {
    haptic('light');
    if (!open) {
      justOpenedRef.current = true;
    }
    setOpen(v => !v);
  };

  const primary = getModels().filter(m => !m.legacy);
  const more = getModels().filter(m => m.legacy);

  return (
    <div ref={containerRef} className="relative shrink-0">
      <button
        type="button"
        onClick={handleToggle}
        className={onEffortChange
          ? 'flex items-center gap-1.5 h-8 px-2 rounded-lg hover:bg-muted/50 transition-colors focus-ring text-foreground/85 hover:text-foreground'
          : 'flex items-center gap-1.5 pl-2.5 pr-2 py-1.5 rounded-full hover:bg-muted/60 transition-colors focus-ring text-foreground/80 hover:text-foreground'}
        aria-label={`${t('model.label')}: ${current.name} ${current.version}`}
        aria-haspopup="listbox"
        aria-expanded={open}
      >
        <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${FAMILY_DOT[current.family]}`} aria-hidden="true" />
        <span className={`font-body ${onEffortChange ? 'text-[13px]' : 'text-[12px]'} font-medium tracking-tight whitespace-nowrap`}>
          {current.name} <span className="text-foreground/55">{current.version}</span>
          {onEffortChange && supportsEffort && (
            <span className="ml-1.5 font-normal text-muted-foreground/75">{t(`effort.${effort}`)}</span>
          )}
        </span>
        <motion.span animate={{ rotate: open ? 180 : 0 }} transition={{ duration: 0.2 }} aria-hidden="true" className="text-muted-foreground/60">
          <ChevronDown className="w-3.5 h-3.5" />
        </motion.span>
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            ref={menuRef}
            role="listbox"
            className={`absolute bottom-full mb-2 ${align === 'right' ? 'right-0 origin-bottom-right' : 'left-0 origin-bottom-left'} z-50 w-[min(320px,calc(100vw-1.5rem))] overflow-y-auto bg-card border border-border/40 deiza-shadow-lg rounded-2xl p-1.5`}
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0, transition: { duration: 0.12, ease: 'easeOut' } }}
            exit={{ opacity: 0, transition: { duration: 0.08, ease: 'easeIn' } }}
          >
            <div className="px-3 pt-2 pb-1.5 font-body text-[10px] font-semibold uppercase tracking-[0.14em] text-muted-foreground/50">
              {t('model.label')}
            </div>
            {primary.map((m, i) => (
              <div key={m.key}>
                <ModelRow m={m} index={i} selected={m.key === current.key} hasAccess={m.plans.includes(userPlan)} t={t} onSelect={handleSelect} />
                {m.key === 'gas' && gas55Ready() && !gasLive && (
                  <p className="px-3 py-2 font-body text-[12px] text-muted-foreground">{t('g55.arrives')}</p>
                )}
                {m.key === 'liquid' && !live55 && (
                  <div aria-disabled="true" className="flex gap-3 px-3 py-2.5 rounded-xl opacity-60 text-muted-foreground">
                    <span className="mt-[7px] w-1.5 h-1.5 rounded-full bg-primary/40 shrink-0" aria-hidden="true" />
                    <p className="font-body text-[12px] leading-snug">Liquid 5.5 · {t('l55.arrives')}</p>
                  </div>
                )}
                {m.key === 'liquid' && live55 && !live6 && (
                  <div aria-disabled="true" className="flex items-start gap-3 px-3 py-2.5 rounded-xl text-muted-foreground">
                    <span className="mt-[7px] w-1.5 h-1.5 rounded-full bg-primary/40 shrink-0" aria-hidden="true" />
                    <span className="flex-1 min-w-0 opacity-70">
                      <span className="block font-body text-[13px] font-semibold text-foreground/70">Liquid <span className="font-medium text-foreground/50">6</span></span>
                      <span className="block font-body text-[11px] leading-snug mt-0.5">{t('l6.arrives')}</span>
                    </span>
                    <Lock className="mt-1 w-3.5 h-3.5 shrink-0 text-muted-foreground/45" aria-hidden="true" />
                  </div>
                )}
              </div>
            ))}

            {onEffortChange && (
              <div className="border-t border-border/25 mt-1.5 pt-2 px-1.5 pb-1.5">
                <div className="px-1.5 pb-1.5 font-body text-[10px] font-semibold uppercase tracking-[0.14em] text-muted-foreground/50">{t('effort.label')}</div>
                {!supportsEffort ? (
                  <p className="px-1.5 pb-1 font-body text-[11.5px] text-muted-foreground/70 leading-snug">{t('effort.gas')}</p>
                ) : (<>
                  <div className="grid grid-cols-4 gap-1 p-0.5 rounded-xl bg-muted/40" role="radiogroup" aria-label={t('effort.label')}>
                    {EFFORTS.map(e => (
                      <button
                        key={e}
                        type="button"
                        role="radio"
                        aria-checked={effort === e}
                        onClick={() => { haptic('selection'); onEffortChange(e); }}
                        className={`h-8 rounded-lg font-body text-[12px] transition-colors focus-ring ${effort === e ? 'bg-card text-foreground shadow-[0_1px_2px_rgba(0,0,0,0.25)]' : 'text-muted-foreground hover:text-foreground'}`}
                      >
                        {t(`effort.${e}`)}
                      </button>
                    ))}
                  </div>
                  <p className={`px-1.5 pt-2 font-body text-[11px] leading-snug ${effort === 'max' ? 'text-amber-400/90' : 'text-muted-foreground/70'}`}>
                    {current.family === 'gas' ? t(`effort.gas55.${effort === 'low' ? 'low' : 'thinking'}`) : t(`effort.${effort}.detail`)}
                  </p>
                </>)}
              </div>
            )}

            {more.length > 0 && (<>
            <button
              type="button"
              onClick={() => setShowMore(v => !v)}
              className="w-full flex items-center justify-between px-3 py-2 mt-0.5 rounded-xl text-[11px] font-body text-muted-foreground/60 hover:text-foreground hover:bg-muted/40 transition-colors focus-ring"
              aria-expanded={showMore}
            >
              <span>{t('model.more')}</span>
              <motion.span animate={{ rotate: showMore ? 180 : 0 }} transition={{ duration: 0.2 }}>
                <ChevronDown className="w-3.5 h-3.5" />
              </motion.span>
            </button>
            <AnimatePresence initial={false}>
              {showMore && (
                <motion.div
                  key="more"
                  initial={{ height: 0, opacity: 0 }}
                  animate={{ height: 'auto', opacity: 1 }}
                  exit={{ height: 0, opacity: 0 }}
                  transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
                  className="overflow-hidden"
                >
                  <div className="border-t border-border/25 mt-1 pt-1">
                    {more.map((m, i) => (
                      <ModelRow key={m.key} m={m} index={i} selected={m.key === current.key} hasAccess={m.plans.includes(userPlan)} t={t} onSelect={handleSelect} />
                    ))}
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
            </>)}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
};

/** plans v4.1: Free always runs Liquid 5.1, so there is nothing to pick and no model is shown. */
const ModelSelector = (props: ModelSelectorProps) =>
  (props.userPlan || 'free') === 'free' ? null : <ModelSelectorInner {...props} />;

export default ModelSelector;
