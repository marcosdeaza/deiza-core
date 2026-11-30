import { useId } from 'react';
import { ROSE_D, SPIRAL_D } from '@/lib/roseGeometry';
import styles from './RoseLoader.module.css';

interface RoseLoaderProps {
  size?: number;
  /** Tempo follows the model: Gas runs quick, Solid takes its time. */
  model?: string;
  className?: string;
}

const tempoFor = (model?: string) => {
  const m = String(model || '');
  if (m.startsWith('gas') || m === 'fast') return 0.75;
  if (m === 'solid' || m === 'ultra') return 1.3;
  return 1;
};

/**
 * "Deiza is working", drawn with the logo itself: the rose as a ghost, a spark running along
 * the petals' contour and the flower blooming from its centre on every cycle. One path in
 * <defs>, reused, so the 40 kB trace is in the DOM once per loader.
 */
const RoseLoader = ({ size = 40, model, className = '' }: RoseLoaderProps) => {
  const id = `rl${useId().replace(/[^a-zA-Z0-9]/g, '')}`;
  const compact = size < 24;
  return (
    <span
      className={`${styles.root} ${compact ? styles.compact : ''} ${className}`}
      style={{ width: size, height: size, ['--rl-unit' as string]: 108 / size, ['--rl-tempo' as string]: tempoFor(model) }}
      aria-hidden="true"
    >
      <svg viewBox="-4 -4 108 108" width={size} height={size} focusable="false">
        <defs>
          <path id={`${id}p`} d={ROSE_D} pathLength={100} />
          <mask id={`${id}m`} maskUnits="userSpaceOnUse" x="-10" y="-10" width="120" height="120">
            <path className={styles.reveal} d={SPIRAL_D} pathLength={1} fill="none" stroke="#fff" strokeWidth={15.5} strokeLinecap="round" />
          </mask>
        </defs>
        <g className={styles.body}>
          <use href={`#${id}p`} className={styles.ghost} />
          <use href={`#${id}p`} className={styles.bloom} mask={`url(#${id}m)`} />
          {!compact && <use href={`#${id}p`} className={styles.contour} />}
          <use href={`#${id}p`} className={styles.spark} />
          {!compact && <use href={`#${id}p`} className={`${styles.spark} ${styles.sparkEcho}`} />}
        </g>
      </svg>
    </span>
  );
};

export default RoseLoader;
