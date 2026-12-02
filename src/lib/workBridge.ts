import type { ModelKey, Effort } from '@/components/deiza/ModelSelector';
import type { ChatRewind } from '@/services/api';

export interface WorkSendOptions {
  model?: ModelKey;
  effort?: Effort;
  requestId?: string;
  mode?: 'work' | 'chat' | 'auto';
  /** rewind v1: the server drops later turns first (edit, regenerate, clean retry) */
  rewind?: ChatRewind;
  /** rewind v1: local thread is cut at this index before the turn starts */
  truncateAt?: number;
}

/** The browser panel can select the next turn, never arbitrary request preferences. */
export function workSendOptions(value: unknown): WorkSendOptions {
  const v = value && typeof value === 'object' ? value as Record<string, unknown> : {};
  return {
    ...(['liquid', 'liquid51', 'plasma', 'solid', 'solid5'].includes(String(v.model)) ? { model: v.model as ModelKey } : {}),
    ...(['low', 'medium', 'high', 'max'].includes(String(v.effort)) ? { effort: v.effort as Effort } : {}),
    ...(typeof v.requestId === 'string' && v.requestId.length <= 120 ? { requestId: v.requestId } : {}),
    mode: 'work',
  };
}
