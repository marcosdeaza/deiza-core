import { useId, useMemo, useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import { useLanguage } from '@/contexts/LanguageContext';
import RoseLoader from './RoseLoader';
import styles from './DeizaLoader.module.css';

interface DeizaLoaderProps {
  fullScreen?: boolean;
  language?: string;
  model?: string;
  thinkingSteps?: string[];
}

const cleanStep = (step: string) => step
  .replace(/^#+\s*/, '')
  .replace(/\*\*|__|`/g, '')
  .replace(/\s+/g, ' ')
  .trim();

const DeizaLoader = ({ fullScreen = false, language, model, thinkingSteps = [] }: DeizaLoaderProps) => {
  const { t } = useLanguage();
  const [expanded, setExpanded] = useState(false);
  const historyId = useId();
  const steps = useMemo(() => {
    const result: string[] = [];
    for (const step of thinkingSteps) {
      const clean = cleanStep(step);
      // Repeated heartbeat events don't add another entry to the history.
      if (clean && clean !== result[result.length - 1]) result.push(clean);
    }
    return result;
  }, [thinkingSteps]);
  const label = steps[steps.length - 1] || t(fullScreen ? 'common.loading' : 'loader.fast.1');
  const previousSteps = steps.slice(0, -1);

  return (
    <div
      className={`${styles.loader} ${fullScreen ? styles.fullScreen : ''}`}
      lang={language}
      data-deiza-loader
    >
      <div className={styles.surface}>
        <RoseLoader size={fullScreen ? 64 : 40} model={model} className={styles.mark} />
        <div className={styles.content}>
          {/* Keep the SVG and text node mounted when live status changes. */}
          <p className={styles.label} role="status" aria-live="polite" aria-atomic="true" title={label}>
            {label}
          </p>
          {previousSteps.length > 0 && (
            <>
              <button
                type="button"
                className={styles.historyToggle}
                aria-expanded={expanded}
                aria-controls={historyId}
                onClick={() => setExpanded(value => !value)}
              >
                {expanded ? <ChevronUp aria-hidden="true" /> : <ChevronDown aria-hidden="true" />}
                {expanded
                  ? t('loader.less')
                  : previousSteps.length === 1
                    ? t('loader.prev.one')
                    : t('loader.prev.many', { n: previousSteps.length })}
              </button>
              <ol id={historyId} className={styles.history} hidden={!expanded}>
                {previousSteps.map((step, index) => (
                  <li key={index} className={styles.previousStep}>{step}</li>
                ))}
              </ol>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

export default DeizaLoader;
