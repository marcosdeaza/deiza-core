import { useEffect, useState } from 'react';
import { useLanguage } from '@/contexts/LanguageContext';
import { OrugaGame } from '@/components/deiza/ImageForge';

/**
 * /worm — easter egg, linked from nowhere: la oruga full screen, to play just because.
 * The board takes the window's shape when the page opens; bigger screens get more cells.
 */
const Worm = () => {
  const { language } = useLanguage();
  const es = !language || language.startsWith('es');
  const [{ ratio, cells }] = useState(() => {
    const w = window.innerWidth || 800;
    const h = window.innerHeight || 600;
    return { ratio: w / h, cells: Math.max(110, Math.min(320, Math.round((w * h) / (64 * 64)))) };
  });

  useEffect(() => {
    const prevTitle = document.title;
    document.title = es ? 'La oruga · Deiza' : 'The caterpillar · Deiza';
    const robots = document.createElement('meta');
    robots.name = 'robots';
    robots.content = 'noindex, nofollow';
    document.head.appendChild(robots);
    return () => { document.title = prevTitle; robots.remove(); };
  }, [es]);

  return (
    <main className="fixed inset-0 overflow-hidden bg-[rgb(26,10,16)]">
      <OrugaGame ratio={ratio} cells={cells} es={es} />
    </main>
  );
};

export default Worm;
