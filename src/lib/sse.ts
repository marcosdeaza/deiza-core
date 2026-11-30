/** Parse SSE frames independently of network chunk boundaries, including a final unterminated frame. */
export async function* sseData(reader: ReadableStreamDefaultReader<Uint8Array>, onBytes: () => void) {
  const decoder = new TextDecoder();
  let buffer = '';
  let fields: string[] = [];
  const line = (value: string): string | null => {
    value = value.replace(/\r$/, '');
    if (!value) {
      const result = fields.length ? fields.join('\n') : null;
      fields = [];
      return result;
    }
    if (value.startsWith('data:')) fields.push(value.slice(5).replace(/^ /, ''));
    return null;
  };
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) { buffer += decoder.decode(); break; }
      onBytes();
      buffer += decoder.decode(value, { stream: true });
      let index: number;
      while ((index = buffer.indexOf('\n')) >= 0) {
        const data = line(buffer.slice(0, index));
        buffer = buffer.slice(index + 1);
        if (data !== null) yield data;
      }
    }
    if (buffer) line(buffer);
    const last = line('');
    if (last !== null) yield last;
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
