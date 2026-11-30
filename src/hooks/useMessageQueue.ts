import { useCallback, useEffect, useRef, useState } from 'react';
import type { ModelKey, Effort } from '@/components/deiza/ModelSelector';
import type { ChatMode } from '@/components/deiza/BarMenu';

export interface QueuedTurn {
  id: string;
  chatId: number | null;
  text: string;
  files: any[];
  model: ModelKey;
  effort: Effort;
  mode: ChatMode;
}

/** Account-scoped, explicit user submissions. Reloading pauses dispatch for review. */
export function useMessageQueue(userId?: number) {
  const key = `deiza:message-queue:${userId || 'guest'}`;
  const [items, setItems] = useState<QueuedTurn[]>([]);
  const itemsRef = useRef(items);
  const [paused, setPaused] = useState(true);
  const [stored, setStored] = useState(true);
  const loadedKey = useRef('');
  useEffect(() => {
    let saved: QueuedTurn[] = [];
    try {
      const parsed = JSON.parse(localStorage.getItem(key) || '[]');
      if (Array.isArray(parsed)) saved = parsed.filter(v => v && typeof v.id === 'string' && typeof v.text === 'string'
        && (v.chatId === null || Number.isInteger(v.chatId)) && Array.isArray(v.files)).slice(0, 20);
    } catch { /* start with an empty queue if storage is corrupt */ }
    loadedKey.current = key;
    itemsRef.current = saved;
    setItems(saved);
    setPaused(saved.length > 0);
  }, [key]);
  const update = useCallback((change: (prev: QueuedTurn[]) => QueuedTurn[]) => {
    if (loadedKey.current !== key) return;
    const next = change(itemsRef.current);
    itemsRef.current = next;
    setItems(next);
    try { localStorage.setItem(key, JSON.stringify(next)); setStored(true); }
    catch { setStored(false); } // still retained in memory; show the limitation beside the queue
  }, [key]);
  const add = useCallback((item: Omit<QueuedTurn, 'id'>) => {
    if (itemsRef.current.length >= 20 || loadedKey.current !== key) return false;
    update(prev => [...prev, { ...item, id: crypto.randomUUID() }]);
    return true;
  }, [key, update]);
  const remove = useCallback((id: string) => update(prev => prev.filter(v => v.id !== id)), [update]);
  const first = useCallback((id: string) => update(prev => {
    const item = prev.find(v => v.id === id);
    return item ? [item, ...prev.filter(v => v.id !== id)] : prev;
  }), [update]);
  const bind = useCallback((chatId: number) => update(prev => prev.map(v => v.chatId === null ? { ...v, chatId } : v)), [update]);
  return { items, itemsRef, paused, setPaused, stored, add, remove, first, bind };
}
