import { renderHook, act } from '@testing-library/react';
import { beforeEach, it, expect } from 'vitest';
import { useMessageQueue } from './useMessageQueue';
beforeEach(() => localStorage.clear());
const turn = { text: 'Siguiente tarea', files: [], chatId: null, model: 'liquid' as const, effort: 'medium' as const, mode: 'auto' as const };
it('keeps ordered messages and binds a new conversation without mixing chats', () => {
  const { result } = renderHook(() => useMessageQueue(7));
  act(() => { result.current.add(turn); result.current.add({ ...turn, text: 'Segundo' }); });
  act(() => result.current.bind(42));
  expect(result.current.items.map(v => [v.text, v.chatId])).toEqual([['Siguiente tarea', 42], ['Segundo', 42]]);
  act(() => result.current.first(result.current.items[1].id));
  expect(result.current.items[0].text).toBe('Segundo');
});
it('restores queued messages paused and isolates different accounts', () => {
  const first = renderHook(() => useMessageQueue(7));
  act(() => { first.result.current.add(turn); });
  first.unmount();
  const second = renderHook(({ user }) => useMessageQueue(user), { initialProps: { user: 7 } });
  expect(second.result.current.items).toHaveLength(1);
  expect(second.result.current.paused).toBe(true);
  second.rerender({ user: 9 });
  expect(second.result.current.items).toHaveLength(0);
});
it('rejects a full queue without silently dropping earlier messages', () => {
  const { result } = renderHook(() => useMessageQueue(7));
  act(() => { for (let i = 0; i < 20; i++) expect(result.current.add({ ...turn, text: String(i) })).toBe(true); });
  act(() => expect(result.current.add(turn)).toBe(false));
  expect(result.current.items[0].text).toBe('0');
});
