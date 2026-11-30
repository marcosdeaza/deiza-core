"""Fast SSE line reading for upstream model streams (sse fast read v1, 7-nov-2026).

`requests.iter_lines(chunk_size=1)` was used so a line is handed on the moment it arrives
(512-byte blocks waited for more data). It reads ONE byte per Python call: K3 sends about
350 bytes per token, so a 3,500-token answer cost 11-14 s of CPU in the worker and, with the
GIL shared by every stream of the process, the chat dropped to tens of tokens per second while
the engine itself streams at about 400. `read1` returns whatever bytes have already arrived
(never waits to fill a block), so lines still go out immediately at a fraction of the cost.
"""
import requests


def sse_lines(resp, max_read=65536):
    """Yield decoded lines of a streaming response as soon as each one is complete.

    Falls back to the old reader for objects that are not a plain `requests.Response` with a
    urllib3 body (the Gas 5.5 native transport and the test doubles bring their own iter_lines)."""
    raw = getattr(resp, 'raw', None)
    if not isinstance(resp, requests.Response) or not hasattr(raw, 'read1'):
        yield from resp.iter_lines(chunk_size=1, decode_unicode=True)
        return
    buf = b''
    while True:
        try:
            block = raw.read1(max_read, decode_content=True)
        except TypeError:  # urllib3 without decode_content on read1
            block = raw.read1(max_read)
        if not block:
            break
        buf += block
        if b'\n' not in block:
            continue
        *lines, buf = buf.split(b'\n')
        for line in lines:
            yield line.rstrip(b'\r').decode('utf-8', 'replace')
    if buf:
        yield buf.rstrip(b'\r').decode('utf-8', 'replace')
