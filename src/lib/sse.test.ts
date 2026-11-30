import { describe, it, expect, vi } from 'vitest';
import { TextDecoder, TextEncoder } from 'node:util';
import { sseData } from './sse';
Object.assign(globalThis, { TextDecoder, TextEncoder });

async function parse(text: string, split = 1) {
  const bytes = new TextEncoder().encode(text);
  let offset = 0;
  const reader = {
    read: async () => offset >= bytes.length ? { done: true } : { done: false, value: bytes.slice(offset, offset += split) },
    cancel: vi.fn().mockResolvedValue(undefined), releaseLock: vi.fn(),
  };
  const beat = vi.fn();
  const output = [];
  for await (const data of sseData(reader as any, beat)) output.push(data);
  return { output, reader, beat };
}

describe('SSE transport', () => {
  it('keeps accents when UTF-8 and CRLF frames are split at every byte', async () => {
    const { output, reader, beat } = await parse(': ping\r\n\r\ndata: {"chunk":"áéíñ"}\r\n\r\ndata: {"done":true}\r\n\r\n');
    expect(output.map(v => JSON.parse(v))).toEqual([{ chunk: 'áéíñ' }, { done: true }]);
    expect(reader.cancel).toHaveBeenCalledOnce();
    expect(reader.releaseLock).toHaveBeenCalledOnce();
    expect(beat).toHaveBeenCalled();
  });
  it('reads the final completion frame even without its last newline', async () => {
    expect((await parse('data: {"done":true}', 5)).output).toEqual(['{"done":true}']);
  });
  it('joins multiline data and ignores comment heartbeats', async () => {
    expect((await parse(': ping\n\ndata: first\ndata: second\n\n', 4)).output).toEqual(['first\nsecond']);
  });
  it('releases the response when the caller receives done and leaves early', async () => {
    const reader = { read: vi.fn().mockResolvedValue({ done: false, value: new TextEncoder().encode('data: done\n\n') }),
      cancel: vi.fn().mockResolvedValue(undefined), releaseLock: vi.fn() };
    for await (const _ of sseData(reader as any, () => {})) break;
    expect(reader.read).toHaveBeenCalledOnce();
    expect(reader.cancel).toHaveBeenCalledOnce();
  });
});
