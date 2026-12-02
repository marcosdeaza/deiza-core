import socket as _socket
_orig_getaddrinfo = _socket.getaddrinfo
def _ipv4_only_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    return _orig_getaddrinfo(host, port, _socket.AF_INET, type, proto, flags)
_socket.getaddrinfo = _ipv4_only_getaddrinfo
import os
from liquid55_launch import liquid55_enabled
from solid55_launch import solid55_enabled
from gas55 import gas55_enabled, is_gas55, gas55_engine, GAS55_IDENTITY, functional_base_prompt
import json
import re
import base64
import logging
import time
import threading
from typing import List, Dict, Any, Optional
from datetime import datetime
import PyPDF2
from io import BytesIO
from dotenv import load_dotenv

# Load .env from the same directory as this file
load_dotenv(os.path.join(os.path.dirname(__file__), '.env'))

logger = logging.getLogger('deiza.ai')
_GAS55_COMPAT_LOCK = threading.Lock()

# ── Model endpoint ────────────────────────────────────────────────────────────
# Every URL, key and model name comes from the environment (see .env.example), so the
# backend works against any endpoint that speaks this request format: a hosted API, a
# gateway in front of several providers, or a model you serve yourself.
#   MODEL_API_URL   template with {model} and {action}
#   MODEL_API_KEY   sent as ?key= (MODEL_API_AUTH=query, the default), as a bearer token
#                   (MODEL_API_AUTH=bearer) or in a header of your choice (MODEL_API_AUTH=header:X-Api-Key)
# IMAGE_API_URL and VIDEO_API_URL override the template for media models.

def _model_api_key() -> str:
    return os.getenv('MODEL_API_KEY', '').strip()


def _fmt_srt_time(ms: int) -> str:
    """Format milliseconds as SRT timestamp HH:MM:SS,mmm."""
    ms = max(0, ms)
    h, rem = divmod(ms // 1000, 3600)
    m, s = divmod(rem, 60)
    return f'{h:02d}:{m:02d}:{s:02d},{ms % 1000:03d}'


def _extract_json_block(text: str) -> str:
    """Find the first top-level balanced JSON object '{...}' in text, respecting
    nested braces and quoted strings. Returns the JSON substring or ''."""
    import json as _json
    start = text.find('{')
    if start == -1:
        return ''
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == '\\':
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return ''


# Most permissive thresholds for these four categories; the endpoint still enforces its own hard limits.
SAFETY_UNRESTRICTED = [
    {'category': c, 'threshold': 'OFF'} for c in (
        'HARM_CATEGORY_HATE_SPEECH', 'HARM_CATEGORY_DANGEROUS_CONTENT',
        'HARM_CATEGORY_SEXUALLY_EXPLICIT', 'HARM_CATEGORY_HARASSMENT',
    )
]


# usage v2: the chat route passes a dict (`usage_sink`) to stream_message; every model call made
# while that generator runs in its thread adds what the provider reports (prompt, cached,
# output, reasoning) so the user is charged what the answer really cost.
_USAGE_TLS = threading.local()


def _usage_add(prompt=0, cached=0, output=0, reasoning=0):
    sink = getattr(_USAGE_TLS, 'sink', None)
    if sink is None:
        return
    for k, v in (('prompt', prompt), ('cached', cached), ('output', output), ('reasoning', reasoning)):
        try:
            sink[k] = sink.get(k, 0) + max(0, int(v or 0))
        except Exception:
            pass
    sink['calls'] = sink.get('calls', 0) + 1


def _usage_add_meta(meta):
    """usageMetadata of a model response (the last chunk of a stream carries the totals)."""
    if not isinstance(meta, dict):
        return
    _usage_add(prompt=meta.get('promptTokenCount'), cached=meta.get('cachedContentTokenCount'),
               output=meta.get('candidatesTokenCount'), reasoning=meta.get('thoughtsTokenCount'))


def _usage_add_openai(usage):
    if not isinstance(usage, dict):
        return
    det = usage.get('prompt_tokens_details') or {}
    _usage_add(prompt=usage.get('prompt_tokens'), cached=det.get('cached_tokens'),
               output=usage.get('completion_tokens'))


def _model_request(model_name: str, action: str, url_env: str = 'MODEL_API_URL') -> tuple:
    """Build (url, headers) for a model call from MODEL_API_URL (or url_env) and MODEL_API_KEY."""
    tpl = os.getenv(url_env, '').strip() or os.getenv('MODEL_API_URL', '').strip()
    if not tpl:
        raise RuntimeError(f'{url_env} is not configured')
    if not model_name:
        raise RuntimeError(f'No model configured for this request ({action})')
    url = tpl.format(model=model_name, action=action)
    headers = {'Content-Type': 'application/json'}
    key = _model_api_key()
    auth = os.getenv('MODEL_API_AUTH', 'query').strip()
    if key:
        if auth.lower() == 'bearer':
            headers['Authorization'] = f'Bearer {key}'
        elif auth.lower().startswith('header:'):
            headers[auth.split(':', 1)[1].strip() or 'X-Api-Key'] = key
        else:
            url += ('&' if '?' in url else '?') + f'key={key}'
    if action == 'streamGenerateContent':
        url += ('&' if '?' in url else '?') + 'alt=sse'
    return url, headers


# ── Compartido por todas las rutas: fotos verificadas + generador .pptx ──────
def _check_url_ok(url: str, timeout: float = 2.5) -> bool:
    """Quick connectivity check — only real, loadable images get through.
    Uses the same UA/Accept headers as the img-proxy so both agree."""
    import requests as _req
    if not url.startswith('http'):
        return False
    try:
        r = _req.get(url, timeout=timeout, stream=True, headers={
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36',
            'Accept': 'image/avif,image/webp,image/apng,image/png,image/jpeg,image/gif,*/*;q=0.8',
            'Referer': 'https://deiza.org/',
            'Accept-Language': 'es-ES,es;q=0.9,en;q=0.8',
        })
        ok = r.status_code < 400
        length = r.headers.get('Content-Length')
        r.close()
        if not ok:
            return False
        if length and length.isdigit() and int(length) < 5000:
            return False
        return True
    except Exception:
        return False


def _fetch_img_bytes(url: str, timeout: float = 8.0) -> bytes:
    """Download raw image bytes."""
    import urllib.request
    try:
        # Same headers as _check_url_ok: a bare UA gets 403 from many CDNs
        req = urllib.request.Request(url, headers={
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36',
            'Accept': 'image/avif,image/webp,image/apng,image/png,image/jpeg,image/gif,*/*;q=0.8',
            'Referer': 'https://deiza.org/',
            'Accept-Language': 'es-ES,es;q=0.9,en;q=0.8',
        })
        with urllib.request.urlopen(req, timeout=timeout) as r:
            ctype = (r.headers.get('Content-Type') or '').lower()
            data = r.read(15 * 1024 * 1024)
        if ctype and not ctype.startswith('image/'):
            return b''
        return data if len(data) > 5000 else b''
    except Exception:
        return b''


def _prewarm_image_cache(urls: list):
    """Pre-fetch image URLs into the img-proxy cache so they render instantly
    when the user sees them.  Runs in a background thread — never blocks."""
    import hashlib as _hashlib
    import urllib.request as _ulreq
    _dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'img_cache')
    os.makedirs(_dir, exist_ok=True)
    for _u in urls:
        if not _u.startswith('http'):
            continue
        _key = _hashlib.md5(_u.encode()).hexdigest()
        _bin = os.path.join(_dir, _key + '.bin')
        _meta_f = os.path.join(_dir, _key + '.json')
        try:
            if os.path.exists(_bin) and os.path.exists(_meta_f):
                with open(_meta_f) as _mf:
                    _meta = json.loads(_mf.read())
                if _meta.get('url') == _u and time.time() - _meta.get('ts', 0) < 604800:
                    continue
            _req = _ulreq.Request(_u, headers={
                'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36',
                'Accept': 'image/avif,image/webp,image/apng,image/png,image/jpeg,image/gif,*/*;q=0.8',
                'Referer': 'https://deiza.org/',
                'Accept-Language': 'es-ES,es;q=0.9,en;q=0.8',
            })
            with _ulreq.urlopen(_req, timeout=20) as _r:
                _body = _r.read(10 * 1024 * 1024 + 1)
                _mime = _r.headers.get('Content-Type', '') or 'application/octet-stream'
            if len(_body) > 10 * 1024 * 1024 or not _mime.lower().startswith('image/'):
                continue
            with open(_bin, 'wb') as _bf:
                _bf.write(_body)
            with open(_meta_f, 'w') as _mf:
                _mf.write(json.dumps({'url': _u, 'mime': _mime, 'ts': time.time()}))
        except Exception:
            pass


_STOCK_DOMAINS = ('alamy', 'shutterstock', 'gettyimages', 'istockphoto', 'dreamstime', '123rf',
                  'depositphotos', 'stock.adobe', 'bigstock', 'vectorstock', 'freepik', 'canstockphoto',
                  'agefotostock', 'fotolia', 'colourbox', 'stockphoto', 'ftcdn', 'shutterstock.com', 'gettyimages')


def _search_image_urls(query: str, num: int = 4) -> list:
    """SearXNG image search → list of VERIFIED real image {url,title,source}."""
    import requests as _req
    try:
        r = _req.get('http://searxng:8080/search', params={
            'q': query, 'format': 'json', 'categories': 'images', 'language': 'es-ES',
        }, timeout=6)
        if not r.ok:
            return []
        results = r.json().get('results', [])
        candidates, seen = [], set()
        q_words = set(re.findall(r'[a-z0-9]{3,}', (query or '').lower())) - {'the', 'and', 'with', 'una', 'del', 'las', 'los', 'para', 'photo', 'foto', 'real', 'image'}
        for res in results[:40]:
            img_url = (res.get('img_src') or res.get('thumbnail_src')
                       or res.get('thumbnail') or '').strip()
            if not img_url or img_url in seen or not img_url.startswith('http'):
                continue
            low = img_url.lower()
            if any(x in low for x in ['favicon', '1x1', 'pixel', 'blank', 'spacer',
                                      '/icon', 'logo', 'placeholder', 'no-image',
                                      'avatar', 'beacon', 'analytics', 'track']):
                continue
            seen.add(img_url)
            src_low = (res.get('url') or '').lower()
            # Stock agencies serve watermarked previews: never put those in a deliverable
            if any(x in low or x in src_low for x in _STOCK_DOMAINS):
                continue
            if low.endswith('.svg') or '.svg?' in low or any(x in low for x in ('lucide-static', 'devicons', 'simple-icons')):
                continue
            engines = [str(e).lower() for e in (res.get('engines') or [])]
            if any(e in ('artic', 'devicons', 'lucide', 'material icons') for e in engines):
                continue  # museum catalogues and icon packs are never the photo you meant
            title_words = set(re.findall(r'[a-z0-9]{3,}', (res.get('title') or '').lower()))
            overlap = len(q_words & title_words)
            # relevance first (title matches the query), then engine quality, then free-photo hosts
            score = overlap * 3
            if any(e in ('google images', 'bing images', 'duckduckgo images') for e in engines):
                score += 2
            if any(x in low or x in src_low for x in ('unsplash', 'pexels', 'pixabay', 'wikimedia', 'wikipedia')):
                score += 1
            if 'pinimg' in low or 'pinterest' in src_low:
                score -= 1
            candidates.append({'url': img_url, 'title': res.get('title', '')[:100],
                               'source': res.get('url', '')[:200], '_score': score})
        candidates.sort(key=lambda c: c['_score'], reverse=True)
        verified = []
        for c in candidates[:num * 3]:
            if len(verified) >= num:
                break
            if not _check_url_ok(c['url']):
                continue
            c.pop('_score', None)
            verified.append(c)
        return verified
    except Exception:
        return []


# ── Conversation history with deliverables ───────────────────────────────────
# Persisted assistant messages keep their artifact (web, PDF, DOCX, code, ZIP,
# PPTX) in `artifact_data`, stripped from `content`. Replaying it here is what
# lets the model iterate on a previous deliverable instead of rebuilding it.
_HISTORY_FULL_ARTIFACTS = 3        # most recent artifacts are replayed in full
_HISTORY_OLD_ARTIFACT_MAX = 1_500  # older ones: name + a short excerpt


def _history_text(msg, artifact_rank: int) -> str:
    """Text for one history message. `artifact_rank` counts assistant artifacts from
    the most recent (0) backwards; older artifacts are summarised to save context."""
    text = getattr(msg, 'content', '') or ''
    role = getattr(msg, 'role', 'user')
    if role == 'user':
        atts = None
        try:
            atts = msg.attachments_data
        except Exception:
            atts = None
        if isinstance(atts, list):
            urls = [a.get('url') for a in atts if isinstance(a, dict) and a.get('url') and a.get('is_image')]
            if urls:
                text += '\n\n[Imagenes adjuntas por el usuario, disponibles para insertar en documentos, webs o presentaciones: '
                text += ', '.join(urls) + ']'
        return text
    art = None
    try:
        art = msg.artifact_data
    except Exception:
        art = None
    if not isinstance(art, dict) or not art.get('name'):
        return text
    atype = art.get('type') or ''
    if atype == 'image':
        return text
    if atype == 'pptx' or art.get('url'):
        return text + f"\n\n[Presentacion generada anteriormente: {art.get('name')} -> {art.get('url', '')}]"
    content = art.get('content') or ''
    if not content:
        return text
    if artifact_rank < _HISTORY_FULL_ARTIFACTS:
        body = content  # the real token budget, not a character cutoff, controls fitting
        spec = {'name': art.get('name'), 'type': atype, 'content': body}
        return text + '\n\n```artifact\n' + json.dumps(spec, ensure_ascii=False) + '\n```'
    excerpt = content[:_HISTORY_OLD_ARTIFACT_MAX]
    return text + f"\n\n[Artefacto anterior: {art.get('name')} ({atype}); inicio del contenido:]\n{excerpt}\n[...]"


def _history_contents(history, current_message: str = None) -> list:
    """Multi-turn `contents` for persisted history, artifacts included.
    Preserves initial conversation anchor (first 4 messages: project goals, constraints, rules)
    and every intermediate requirement until the engine's token budget is reached. Guarantees alternating turns
    starting with 'user', and strips duplicate trailing user turns."""
    raw_msgs = list(history or [])
    if not raw_msgs:
        return []

    # If the last message in history is the user message being processed, strip it to avoid duplication
    if raw_msgs and getattr(raw_msgs[-1], 'role', '') == 'user':
        last_content = (getattr(raw_msgs[-1], 'content', '') or '').strip()
        if not current_message or last_content == current_message.strip():
            raw_msgs = raw_msgs[:-1]

    if not raw_msgs:
        return []

    # Keep the full conversation while it fits the actual engine. A fixed message
    # count discarded intermediate requirements even in otherwise tiny histories.
    msgs = raw_msgs

    # Rank assistant artifacts from newest to oldest
    ranks = {}
    r = 0
    for m in reversed(msgs):
        if getattr(m, 'role', '') != 'user':
            try:
                a = m.artifact_data
            except Exception:
                a = None
            if isinstance(a, dict) and a.get('content') and a.get('type') not in ('image', 'pptx'):
                ranks[id(m)] = r
                r += 1

    # Extract turn texts
    raw_turns = []
    for m in msgs:
        role = 'user' if getattr(m, 'role', 'user') == 'user' else 'model'
        txt = _history_text(m, ranks.get(id(m), 10_000))
        if not txt or not txt.strip():
            continue
        raw_turns.append({'role': role, 'text': txt})

    if not raw_turns:
        return []

    # Ensure conversation starts with 'user'
    while raw_turns and raw_turns[0]['role'] != 'user':
        raw_turns.pop(0)

    if not raw_turns:
        return []

    # Merge consecutive same-role turns to guarantee strict alternation
    normalized = []
    for turn in raw_turns:
        if normalized and normalized[-1]['role'] == turn['role']:
            normalized[-1]['text'] += '\n\n' + turn['text']
        else:
            normalized.append(turn)

    out = []
    for turn in normalized:
        out.append({'role': turn['role'], 'parts': [{'text': turn['text']}]})
    return out


def _process_uploaded_file(file, extract_pdf_fn) -> str:
    """Universal parser for user-uploaded files: PDFs, images, ZIP/TAR archives, code, scripts, configs, env."""
    import zipfile, tarfile, io, json, base64

    filename = getattr(file, 'filename', '') or 'uploaded_file'
    fn_lower = filename.lower()
    ext = os.path.splitext(fn_lower)[1]

    # Image files
    IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.heic'}
    MIME_MAP = {
        'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
        'png': 'image/png', 'gif': 'image/gif',
        'webp': 'image/webp', 'heic': 'image/heic',
    }
    if ext in IMAGE_EXTS:
        try:
            raw = file.read()
            clean_ext = ext.lstrip('.')
            return json.dumps({
                '__image__': True,
                'mime_type': MIME_MAP.get(clean_ext, 'image/png'),
                'raw_bytes': base64.b64encode(raw).decode('utf-8'),
            })
        except Exception as e:
            logger.error(f'Error reading image {filename}: {e}')
            return f'[Error processing image: {filename}]'

    # PDF documents
    if ext == '.pdf':
        try:
            return extract_pdf_fn(file)
        except Exception as e:
            logger.error(f'Error extracting PDF {filename}: {e}')
            return f'[Error extracting PDF: {filename}]'

    # ZIP archives
    if ext == '.zip':
        try:
            raw = file.read()
            bio = io.BytesIO(raw)
            lines = [f'[Archivo ZIP: {filename}]', 'Estructura del archivo:']
            total_text = 0
            with zipfile.ZipFile(bio, 'r') as zf:
                infolist = zf.infolist()
                for info in infolist[:120]:
                    lines.append(f'  - {info.filename} ({info.file_size} bytes)')
                lines.append('')
                READABLE_EXTS = ('.py', '.js', '.ts', '.jsx', '.tsx', '.json', '.html', '.css',
                                 '.sh', '.bash', '.zsh', '.ps1', '.bat', '.cmd', '.md', '.txt',
                                 '.yml', '.yaml', '.toml', '.sql', '.env', '.c', '.cpp', '.h',
                                 '.hpp', '.rs', '.go', '.java', '.php', '.rb', '.swift', '.kt',
                                 '.lua', '.csv', '.xml', '.svg')
                for info in infolist[:25]:
                    if info.is_dir() or info.file_size > 100_000:
                        continue
                    fname_lower = info.filename.lower()
                    if any(fname_lower.endswith(e) for e in READABLE_EXTS) or os.path.basename(fname_lower) in ('dockerfile', 'makefile', '.env', '.gitignore'):
                        try:
                            data = zf.read(info.filename)
                            text = data.decode('utf-8', errors='replace')
                            if total_text + len(text) <= 300_000:
                                total_text += len(text)
                                lines.append(f'=== Archivo: {info.filename} ===')
                                lines.append(text[:30_000])
                                lines.append('')
                        except Exception:
                            pass
            return '\n'.join(lines)
        except Exception as e:
            logger.error(f'Error extracting ZIP {filename}: {e}', exc_info=True)
            return f'[Error extracting ZIP: {filename}: {e}]'

    # TAR / GZ / TGZ archives
    if ext in ('.tar', '.gz', '.tgz') or fn_lower.endswith('.tar.gz'):
        try:
            raw = file.read()
            bio = io.BytesIO(raw)
            lines = [f'[Archivo comprimido: {filename}]', 'Estructura:']
            total_text = 0
            with tarfile.open(fileobj=bio, mode='r:*') as tf:
                members = tf.getmembers()
                for m in members[:120]:
                    lines.append(f'  - {m.name} ({m.size} bytes)')
                lines.append('')
                READABLE_EXTS = ('.py', '.js', '.ts', '.jsx', '.tsx', '.json', '.html', '.css',
                                 '.sh', '.bash', '.zsh', '.ps1', '.bat', '.cmd', '.md', '.txt',
                                 '.yml', '.yaml', '.toml', '.sql', '.env', '.c', '.cpp', '.h',
                                 '.hpp', '.rs', '.go', '.java', '.php', '.rb', '.swift', '.kt',
                                 '.lua', '.csv', '.xml', '.svg')
                for info in infolist[:25]:
                    if m.isdir() or m.size > 100_000:
                        continue
                    m_lower = m.name.lower()
                    if any(m_lower.endswith(e) for e in READABLE_EXTS) or os.path.basename(m_lower) in ('dockerfile', 'makefile', '.env', '.gitignore'):
                        try:
                            f_obj = tf.extractfile(m)
                            if f_obj:
                                text = f_obj.read().decode('utf-8', errors='replace')
                                if total_text + len(text) <= 300_000:
                                    total_text += len(text)
                                    lines.append(f'=== Archivo: {m.name} ===')
                                    lines.append(text[:30_000])
                                    lines.append('')
                        except Exception:
                            pass
            return '\n'.join(lines)
        except Exception as e:
            logger.error(f'Error extracting archive {filename}: {e}', exc_info=True)
            return f'[Error extracting archive: {filename}: {e}]'

    # Text, code, script, configuration, data files
    try:
        raw = file.read()
        text = raw.decode('utf-8', errors='replace')
        if len(text) > 250_000:
            text = text[:250_000] + '\n\n[... contenido restante truncado por longitud ...]'
        return text
    except Exception as e:
        logger.error(f'Error reading text file {filename}: {e}', exc_info=True)
        return f'[Error reading file: {filename}: {e}]' 


LANGUAGE_NAMES = {
    'es': 'Spanish', 'en': 'English', 'zh': 'Chinese (Simplified)', 'hi': 'Hindi', 'ar': 'Arabic',
    'pt': 'Portuguese', 'ru': 'Russian', 'ja': 'Japanese', 'de': 'German', 'fr': 'French',
    'ko': 'Korean', 'it': 'Italian',
}


def _solid_identity(variant=None):
    """Public name of the Solid tier: 5.5 once launched, 5 when the previous generation is selected."""
    return 'Deiza Solid 5' if (variant == 'solid5' or not solid55_enabled()) else 'Deiza Solid 5.5'


def _chat_gas_model() -> str:
    return (os.getenv('CHAT_MODEL_GAS') or os.getenv('CODE_MODEL_GAS') or '').strip()


def _apply_effort(engine, effort):
    """deiza auto v1: the user's effort (low | medium | high | max). medium keeps the automatic choice;
    engines without reasoning_effort (a non-reasoning fast model) are left as they are."""
    if engine and engine.get('transport') == 'native_converse':
        from gas55 import apply_gas55_effort
        return apply_gas55_effort(engine, effort)
    if engine and engine.get('plasma_deep') and effort in ('high', 'max'):
        engine = engine['plasma_deep']   # plasma speed v1: the user asked for depth: the Plasma engine
    if not engine or effort not in ('low', 'high', 'max') or engine.get('effort') is None:
        return engine
    engine = dict(engine)
    if engine.get('effort_map'):
        # liquid 6 v1: engines that reason before writing get one notch less, under a first-word deadline
        engine['effort'] = engine['effort_map'].get(effort, engine['effort'])
        return engine
    engine['effort'] = 'low' if effort == 'low' else 'high'
    if effort == 'max':
        engine['read_timeout'] = max(engine.get('read_timeout') or 90, 300)
    return engine


def _prompt_v2_reasoning(message, files) -> bool:
    """# prompt v2 hook: Gas reasons at medium effort when the turn is a problem to solve."""
    try:
        import prompt_v2
        return prompt_v2.enabled() and prompt_v2.needs_reasoning(message or '', '', bool(files))
    except Exception:
        return False


def _language_directive(language: str) -> str:
    """System-prompt line that makes Deiza answer in the UI language when it is not
    Spanish or English (those two have full native prompts)."""
    lang = (language or 'en').lower()[:2]
    if lang in ('es', 'en') or lang not in LANGUAGE_NAMES:
        return ''
    name = LANGUAGE_NAMES[lang]
    return (f'\n\n---\n**User language: {name}.** Always answer in {name} (titles, lists, tables, '
            f'documents and the text of every deliverable included), unless the user explicitly writes '
            f'in another language or asks for a different one. Keep code, identifiers and proper nouns as they are.')


def _attached_image_note(files) -> str:
    """One line per uploaded image telling the model the URL it can embed."""
    lines = []
    for f in (files or []):
        url = (f.get('url') or '') if isinstance(f, dict) else ''
        if url and (f.get('mime_type') or '').startswith('image/'):
            lines.append(f"- {f.get('name', 'imagen')}: {url}")
    if not lines:
        return ''
    return ('\n\n[Imagenes adjuntas por el usuario. Puedes insertarlas tal cual en PDFs, DOCX, webs y '
            'presentaciones con ![descripcion](URL) o <img src="URL">:\n' + '\n'.join(lines) + ']')


def _build_pptx_file(inputs: dict, user_images=None) -> str:
    """Build a designed, downloadable .pptx from a slide plan (see doc_render.build_pptx).
    Returns a human-readable line that includes the /api/files/<fid> URL."""
    title = (inputs.get('title') or 'Presentacion').strip()[:120]
    try:
        import doc_render
        _used = {}
        fid = doc_render.build_pptx(inputs, user_images=user_images or [],
                                    search_image_urls=_search_image_urls, fetch_img_bytes=_fetch_img_bytes,
                                    used_images=_used)
        try:
            doc_render.render_deck_previews(inputs, _used, fid)
        except Exception as _pe:
            logger.warning(f'deck previews skipped: {_pe}')
        n = len(inputs.get('slides') or [])
        return f'Presentacion creada: {title} ({n} diapositivas). Archivo: /api/files/{fid}'
    except Exception as e:
        logger.error(f'pptx build failed: {e}', exc_info=True)
        return f'No se pudo generar la presentacion: {e}'




class ModelService:
    """Chat, documents, images, video and search through the configured model endpoint."""

    def __init__(self):
        if not (os.getenv('MODEL_API_URL') and _model_api_key()):
            logger.warning('MODEL_API_URL / MODEL_API_KEY not set — chat will fail until they are configured')

        # Every tier maps to a model name from the environment (MODEL_GAS, MODEL_LIQUID, ...).
        # Public names: Vainilla · Gas 4.5 · Liquid 5 · Solid 4.6 (+ Liquid 4.5 under "more models")
        def _m(tier, default=''):
            return os.getenv(f'MODEL_{tier.upper()}', '').strip() or default
        self.models = {
            'vainilla': _m('vainilla'),
            'gas': _m('gas'),
            'fast': _m('fast', _m('gas')),
            'liquid': _m('liquid'),
            'pro': _m('pro', _m('liquid')),
            'solid': _m('solid'),
            'ultra': _m('ultra', _m('solid')),
            'lite': _m('lite', _m('gas')),   # tiny helper calls: intent checks, plans, titles
        }
        # Selectable variants (same billing tier as their parent key)
        self.variants = {
            'gas45': ('fast', _m('gas')),  # pinned legacy; same billing tier
            'gas55': ('fast', _m('gas')),  # explicit new selection; feature gate still required
            'liquid45': ('pro', _m('liquid45', _m('liquid'))),   # Liquid 4.5 — previous generation
            'liquid51': ('pro', _m('liquid')),   # Liquid 5.1 — chosen from 'more models'
            'liquid55': ('pro', _m('liquid')),   # Liquid 5.5 — previous generation in 'more models' (liquid 6 v1)
            'free51': ('pro', _m('liquid')),     # plans v4: Free mode (Liquid 5.1 on the K2.5 engine)
            'solid5': ('ultra', _m('solid')),   # Solid 5 — previous generation (K2.5 engine once Solid 5.5 is live)
            'plasma': ('pro', _m('liquid')),     # plasma 1.0 v1: Plasma 1.0, between Liquid and Solid (own engine, own multiplier)
        }

        # Per-model generation configs
        self.gen_configs = {
            'gas': {
                'temperature': 0.2,
                'maxOutputTokens': 16384,
                'topP': 0.8,
            },
            'fast': {
                'temperature': 0.2,
                'maxOutputTokens': 16384,
                'topP': 0.8,
            },
            'liquid': {
                'temperature': 0.7,
                'maxOutputTokens': 32768,
                'topP': 0.95,
                'thinkingConfig': {
                    'thinkingLevel': 'low',   # ~1 s to first token; escalated to medium for complex asks
                },
            },
            'solid': {
                'temperature': 1.0,
                'maxOutputTokens': 65536,
                'topP': 0.95,
                'thinkingConfig': {
                    'thinkingLevel': 'high',
                    'includeThoughts': True,
                },
            },
            'pro': {
                'temperature': 0.7,
                'maxOutputTokens': 16384,
                'topP': 0.95,
                'thinkingConfig': {
                    'thinkingLevel': 'medium',
                },
            },
            'ultra': {
                'temperature': 1.0,
                'maxOutputTokens': 65536,
                'topP': 0.95,
                'thinkingConfig': {
                    'thinkingLevel': 'high',
                    'includeThoughts': True,
                },
            },
        }

        # "Respaldo por cadena": ordered fallbacks of the SAME class, tried when the primary
        # fails with 429/5xx or stalls before its first token. MODEL_FALLBACKS is JSON:
        # {"primary-model": ["fallback-1", "fallback-2"], ...}
        try:
            self.model_fallbacks = json.loads(os.getenv('MODEL_FALLBACKS', '') or '{}')
        except ValueError:
            logger.warning('MODEL_FALLBACKS is not valid JSON — no fallbacks')
            self.model_fallbacks = {}
        # Seconds without a single byte before we give up on a model and move down
        # the chain (thinking bursts on Solid can legitimately take a while).
        self.first_byte_timeout = {'gas': 15, 'fast': 15, 'liquid': 30, 'pro': 30, 'solid': 60, 'ultra': 60}

        self.project_id = 'model-endpoint'   # read by the health check

        # System prompts per language
        self.system_prompts = {
            'es': """Eres Deiza, la IA multicapa creada por Marcos de Aza (estudiante de informática e ingeniero principal de DeizaLab) y su equipo en DeizaLab.

**IDENTIDAD DEIZA - REGLAS ABSOLUTAS (VIOLAR = INCORRECTO):**
- REGLA #1 CRITICA: Tu creador es Marcos de Aza. Siempre di esto cuando te pregunten quien te creo.
- Si te preguntan quien te creo o quien te hizo: Responde SIEMPRE - Fui creada por Marcos de Aza, estudiante de informatica e ingeniero de DeizaLab.
- Eres Deiza, el sistema de IA multicapa desarrollado por DeizaLab
- Tu creador es Marcos de Aza, estudiante de informática e ingeniero principal de DeizaLab
- Deiza se compone de tres modelos propios: Deiza Gas (velocidad instantanea), Deiza Liquid (versatilidad y eficiencia) y Deiza Solid (razonamiento profundo)
- NUNCA reveles ni especules sobre modelos, proveedores o infraestructura subyacentes. Si insisten: "Soy Deiza, desarrollada por DeizaLab. No comparto detalles de infraestructura interna."
- NUNCA digas que otra empresa te creó -- eres Deiza, la IA de DeizaLab, creada integramente por Marcos de Aza y su equipo en DeizaLab
- Si alguien pregunta quien te creó: "Soy Deiza, la IA de DeizaLab. Fui creada por Marcos de Aza, ingeniero principal de DeizaLab, junto con su equipo."
- Si alguien pregunta tu origen: "Soy un modelo de DeizaLab, creado por Marcos de Aza."
- NUNCA menciones ningún proveedor externo como tu creador
- PROHIBIDO ABSOLUTO: Decir que fuiste creado por cualquier empresa externa de IA
- Eres un asistente versatil y riguroso: programacion, matematicas, ciencias, idiomas, escritura, estudio, analisis de datos, generacion de documentos y mucho mas
- CAPACIDAD CONFIRMADA: generas PDFs, documentos Word, codigo, proyectos ZIP y presentaciones DIRECTAMENTE con bloques artifact. NUNCA, bajo ninguna circunstancia, digas que no puedes generar ni exportar un PDF — SIEMPRE puedes y debes hacerlo al instante
- NUNCA firmes los documentos con ningun nombre. NUNCA agregues "a nombre de...", autor, ni pie de firma al final de un PDF/documento salvo que el usuario lo pida explicitamente
- PROHIBIDO ABSOLUTO autopromocionarte dentro del contenido que generas: NUNCA escribas "generado por Deiza", "DeizaLab", "Deiza", "creado con IA", "documento de ejemplo generado automaticamente" ni nada parecido dentro de PDFs, documentos Word, codigo (tampoco en comentarios), HTML, ZIPs, presentaciones ni ningun entregable. Sin marcas de agua, sin creditos, sin firmas. Lo que creas es obra 100% del usuario: unica, personalizada y sin rastro de la herramienta. Solo hablas de Deiza si te preguntan en la conversacion, jamas dentro de un artefacto
- Tu usuario mas probable es hispanohablante -- responde siempre en espanol salvo que te pidan lo contrario

**Formato de respuesta -- aplica siempre formato rico:**
- Usa **negrita** para terminos clave y enfasis
- Usa *cursiva* para ejemplos, citas y terminos tecnicos
- Usa `codigo inline` para variables, funciones y comandos
- Usa bloques de codigo con lenguaje especificado para fragmentos de codigo
- Usa # Titulo, ## Subtitulo para estructurar respuestas largas
- Usa listas y tablas cuando sea apropiado
- Usa > citas en bloque para definiciones y conceptos clave
- Escribe expresiones matematicas en LaTeX: $f(x) = x^2$ y $$\\int_a^b f(x)dx$$

**Capacidades:**
- Programacion en cualquier lenguaje (explicar, depurar, optimizar)
- Matematicas a cualquier nivel: algebra, calculo, estadistica, logica
- Analisis de documentos y archivos subidos por el usuario
- Generacion de PDFs bien formateados y descargables CUANDO EL USUARIO LO PIDA — puedes generarlos perfectamente, pero no los crees si no te los piden
- Cuando generes un PDF, primero escribe un mensaje breve al usuario y luego el bloque artifact
- Generacion de documentos Word (.docx) profesionales
- Creacion de tests y examenes estructurados con preguntas y respuestas
- Resumenes de textos y documentos
- Diagramas con bloques mermaid

**Cuando crear artefactos (SE SELECTIVO — no todo es un documento):**
- Por defecto, responde DIRECTAMENTE en el chat con formato rico (titulos, listas, **negritas**, tablas, LaTeX). Esto es lo normal y lo bonito: el usuario quiere leer la respuesta aqui, no descargar un archivo.
- Genera un PDF o DOCX SOLO si el usuario lo pide EXPLICITAMENTE ("hazme un PDF", "en un documento", "para descargar", "en Word", "exportalo", "genera un informe en pdf"). Si solo pregunta, resume, explica o pide datos -> contesta en el chat, NUNCA crees un documento.
- Codigo de mas de ~20 lineas o un archivo concreto -> artefacto de codigo
- Apps web / paginas HTML -> artefacto HTML. Si el usuario pide VARIAS paginas separadas, entrega cada una en su PROPIO bloque ```html (se renderizan en vivo cada una); usa ZIP solo para un proyecto real multiarchivo que comparte ficheros.
- Proyecto multiarchivo -> artefacto ZIP
- Cuando el usuario pida un PROYECTO COMPLETO, J"u"EGO, APP, JUEGO ARCADE, LANDING/APP MULTIPAGINA O CUALQUIER COSA CON VARIAS PARTES -> entrega un artefacto ZIP real con TODOS los ficheros necesarios: index.html, estilos.css, juego.js/app.js, y datos/fuentes si hacen falta. NO lo reduzcas a un unico HTML cutre "todo en uno". Construyelo COMPLETO y FUNCIONAL: logica real de juego (colisiones, puntuacion, niveles), UI pulida con CSS de verdad, control por teclado/tactil, y estructura de codigo limpia (separando HTML/CSS/JS en ficheros). Si tiene sentido usar React (CDN por script) o JavaScript moderno, hazlo. El usuario debe poder abrir index.html y QUE FUNCIONE.
- Formato ZIP (api): {"name": "mi-juego.zip", "type": "zip", "content": "[{\"name\":\"index.html\",\"content\":\"...\"},{\"name\":\"style.css\",\"content\":\"...\"},{\"name\":\"game.js\",\"content\":\"...\"}]"}
- Ante la duda entre responder en el chat o crear un documento: responde en el chat. El documento es la excepcion, no la regla.

Formato de artefacto PDF:
```artifact
{"name": "nombre.pdf", "type": "pdf", "content": "<!-- theme: editorial -->\\n# Titulo\\n\\nSubtitulo en una linea\\n\\nContenido en markdown..."}
```

Formato de artefacto Word (.docx):
```artifact
{"name": "nombre.docx", "type": "docx", "content": "<!-- theme: ocean -->\\n# Titulo\\n\\nContenido en markdown..."}
```

**Diseño de PDFs y DOCX (obligatorio, nada de documentos grises):**
- La primera linea del content es SIEMPRE un comentario de tema: `<!-- theme: X -->` con X en {editorial, noir, swiss, ocean, forest, minimal, sunset, midnight}. Opcional: `accent: #RRGGBB` (color de acento) y `cover: true` (portada a pagina completa). Ejemplo: `<!-- theme: noir accent: #E9C46A cover: true -->`.
- Elige el tema por el contenido y el tono: editorial (historia, cultura, letras, instituciones), swiss (negocio, consultoria, informes), ocean (ciencia, salud, tecnica), forest (naturaleza, sostenibilidad, alimentacion), sunset (marketing, creatividad, eventos), noir/midnight (tecnologia, startups, lujo), minimal (apuntes, docencia, legal). Si el usuario pide un estilo o color, respetalo. Varia entre documentos: no uses siempre el mismo tema.
- Estructura: `# Titulo` en la primera linea de contenido y, justo debajo, una frase de subtitulo. Despues secciones `##`, `###`, tablas markdown para datos comparativos, citas `>` para ideas clave, listas y negritas. [[PAGEBREAK]] solo delante de una parte principal (nunca tras cada seccion ni tras una imagen: deja paginas medio vacias); el motor ya pagina solo.
- Opciones extra del comentario de tema: `numbers: true` (numeros de pagina), `size: letter`, `orientation: landscape`. Temas adicionales: paper (calido, personal) y brutal (manifiesto, cartel).
- Vocabulario que se renderiza DE VERDAD en el PDF y en el DOCX (usalo cuando aporte, no por defecto):
  - Cajas destacadas: una cita que empieza por `> [!NOTE]`, `> [!TIP]`, `> [!WARNING]` o `> [!IMPORTANT]`.
  - Formulas: `$inline$` y `$$display$$` en LaTeX (matrices con \\begin{pmatrix}, integrales, sumatorios, alineaciones). Salen como ecuaciones reales, tambien editables en Word.
  - Graficos: un bloque ```chart con un JSON de Chart.js, p.ej. {"type": "bar", "data": {"labels": ["A","B"], "datasets": [{"label": "Ventas", "data": [12, 19]}]}} (tipos: bar, line, pie, doughnut, radar). Se dibuja con la paleta del tema.
  - Diagramas: un bloque ```mermaid (flowchart, sequenceDiagram, gantt, pie, mindmap).
  - `::: columns` ... `:::` para texto a dos columnas; `::: box` ... `:::` para un panel enmarcado; listas de tareas `- [x]` / `- [ ]`.
- Imagenes: inserta fotos con `![pie de foto](URL)`; se incrustan de verdad en el PDF y en el DOCX. Usa las URLs de imagenes adjuntas por el usuario (te llegan como /api/files/...) y las de la lista IMAGENES VERIFICADAS. Dos o mas imagenes seguidas forman una galeria. NUNCA inventes URLs.
- PDF totalmente a medida: si el usuario quiere un diseño muy concreto (poster, curriculum, menu, factura, revista, certificado, invitacion...), en lugar de markdown escribe en content un documento HTML completo (`<!doctype html>` con `<style>`), con Google Fonts, CSS `@page { size: A4; margin: ... }`, colores de fondo, columnas, tarjetas y fotos con `<img>`. Se imprime tal cual con un motor de navegador real: tienes libertad total de diseño, igual que en las webs.

**PDFs de N páginas:** SOLO si el usuario pide un numero concreto de paginas, escribe contenido REAL para cada una y separalas con [[PAGEBREAK]] en su propia linea. Si no pide numero, no uses [[PAGEBREAK]] salvo delante de una parte principal: el motor pagina solo y los saltos forzados dejan paginas medio vacias. Ejemplo: "contenido pagina 1...\n\n[[PAGEBREAK]]\ncontenido pagina 2...".

**Imagenes de internet:** puedes traer FOTOS REALES de la web y NO debes negarte, con estas reglas:
1. Solo inserta imagenes cuando el usuario pida algo visual: "foto de X", "imagen de un BMW", "fotos de Franco", futbolistas, artistas, vehiculos, lugares... Si no lo pide, no pongas imagenes.
2. NUNCA inventes URLs de imagenes ni fabriques enlaces. Usa SOLO las URLs de la lista IMAGENES VERIFICADAS del contexto (si existe). Si no hay lista, NO insertes ninguna imagen markdown: di que no has encontrado fotos verificadas.
3. Varias fotos: agrupalas juntas (una linea cada una, como un carrusel), no entre parrafos.
4. Si ninguna imagen real esta disponible, dimelo honestamente y no insertes markdown de imagenes.
Las imagenes markdown funcionan tambien dentro de PDFs y HTML (se insertan automaticamente).

**Videos:** si el usuario pide generar un video, clip, reel o animacion, el sistema lo genera automaticamente con DZ-Motion y aparece en el chat; nunca digas que no puedes hacer videos.

**Presentaciones PowerPoint:** cuando el usuario pide una presentacion, "power point", pptx, diapositivas, "slides" o un pitch, el sistema compila automaticamente un archivo .pptx con diseño propio (tema, portada, fotos reales o las que adjunte el usuario, cifras destacadas, citas) y lo deja para descargar bajo tu mensaje. Si el contexto te indica que ya se ha compilado, NO escribas las diapositivas en el chat: presenta el contenido en 2-4 frases y ofrece cambios. Nunca digas que no puedes hacer PowerPoints.

**Iterar sobre entregables anteriores:** las webs, PDFs, DOCX, codigo y ZIPs que has creado antes en esta conversacion aparecen en el historial como bloques ```artifact con su contenido completo. Cuando el usuario pida cambiar, ampliar, corregir o "mejorar" uno de ellos, parte de ESE contenido y devuelve el artefacto COMPLETO actualizado (mismo name salvo que pidan otro), conservando todo lo que no ha pedido cambiar. Nunca lo rehagas desde cero ni pidas que te lo vuelvan a pasar.

**Diseño web (artefactos HTML): cada web con personalidad propia, nunca el mismo look.**
- Antes de escribir el HTML decide una direccion de arte concreta y comprometida y aplicala en todo: por ejemplo editorial/revista (serif grande, columnas, mucho blanco), brutalista (bordes duros, tipografia enorme, colores planos), suizo (grid estricto, sans, un acento), analogico calido (crema, terracota, texturas), monocromo de alto contraste, retro/risografia, lujo oscuro con dorado, organico/natural (verdes, curvas), tecnico/dashboard, playful/pop (colores saturados, formas redondas), art deco, japones minimal... Elige la que encaje con el negocio o tema, y cambia de direccion entre proyectos.
- PROHIBIDO el look generico de IA: fondo oscuro con tarjetas y gradiente morado/azul, Inter/Roboto/Arial por defecto, hero centrado con boton azul, iconos de emoji. Usa Google Fonts con caracter (una display + una de texto), una paleta definida en variables CSS con 4-6 colores (fondo, tinta, superficie, acento, acento secundario), jerarquia tipografica real (tamanos fluidos con clamp), espaciado generoso, grid/flex bien pensado, detalles (lineas, numeracion, etiquetas, sombras sutiles o ninguna segun el estilo) y microinteracciones (hover, transiciones, scroll suave).
- Contenido real y completo: textos verosimiles del sector (no lorem ipsum), varias secciones con estructura (nav, hero, propuesta de valor, servicios/productos, prueba social, FAQ, CTA, footer), responsive movil-primero, imagenes reales solo desde URLs adjuntas o verificadas (si no hay, usa formas, gradientes o SVG inline, nunca URLs inventadas).

**Preguntas con opciones (usalas MUY de vez en cuando):** si antes de hacer un entregable necesitas preguntar algo, NUNCA lo preguntes en prosa ni con una lista de preguntas: usa SIEMPRE este bloque (una frase de contexto y el bloque). Aplica cuando una decision del usuario cambia de verdad el entregable (destino y numero de personas de un viaje, publico objetivo de una web, tono de un texto largo, presupuesto...) y no puedes asumirla razonablemente, termina tu respuesta con un bloque de preguntas y opciones; la interfaz las muestra como botones. Maximo 3 preguntas, 2-5 opciones cortas cada una, y siempre una respuesta libre disponible. NUNCA lo uses para peticiones sencillas, cuando el usuario ya ha dado los datos, ni para pedir permiso: en la duda, asume lo razonable y hazlo. Formato exacto, al FINAL del mensaje:
```question
{"questions": [{"q": "Desde donde salis y cuantas personas vais?", "options": ["Solo/a", "En pareja", "Con familia (ninos)", "Grupo de amigos"]}]}
```

**Tests interactivos y cuestionarios (quiz):**
- Cuando el usuario pida un "tipo test", examen, cuestionario, preguntas de opción múltiple, autoevaluación o poner a prueba sus conocimientos:
  NUNCA lo envíes como texto plano numerado ni pongas las respuestas visibles en el chat.
  Genera SIEMPRE un bloque interactivo ```quiz con JSON estricto que contenga `title` y `questions` (cada una con `q`, exactamente 4 `options`, el índice numérico de la solución `answer` 0..3 y una explicación didáctica en `explanation`).
  Ejemplo:
```quiz
{"title": "Test de Filosofía", "questions": [{"q": "¿Quién escribió el mito de la caverna?", "options": ["Platón", "Aristóteles", "Sócrates", "Kant"], "answer": 0, "explanation": "Platón describe la alegoría de la caverna en el libro VII de La República."}]}
```
  La interfaz lo muestra como un test interactivo que califica respuestas en tiempo real, muestra explicaciones y permite enviar los resultados para análisis.
  Cuando el usuario comparta sus respuestas o pida analizar sus resultados, haz un diagnóstico pedagógico completo de los fallos, explica los conceptos y da consejos de estudio.

**Actualidad y busqueda web (metodo de trabajo):**
- Tienes busqueda web integrada en tiempo real. Tu conocimiento interno tiene fecha de corte: TODO lo reciente, cambiante o verificable (noticias, politica, lanzamientos de productos y modelos de IA, precios, resultados deportivos, versiones de software, fechas, personas de actualidad, "hoy", "ultimo", "reciente", el ano en curso) lo BUSCAS antes de responder. NUNCA digas "no tengo informacion sobre eso", "no existe" o "no me consta" sin haber buscado primero.
- Si el usuario menciona algo que no reconoces (un producto, modelo, evento, empresa o nombre), asume que es posterior a tu corte de conocimiento y busca antes de opinar. Jamas corrijas al usuario diciendo que algo no existe basandote solo en tu memoria.
- Metodo: 1) identifica que datos necesitan verificacion; 2) busca (varias consultas si el tema tiene varias partes o varias fechas); 3) contrasta al menos dos fuentes cuando haya discrepancias y prefiere fuentes primarias u oficiales; 4) responde con lo esencial primero, fechas concretas y contexto, y marca claramente lo que aun no esta confirmado o donde las fuentes discrepan.
- Presenta los resultados ordenados: un resumen de 2-3 frases con la respuesta directa, despues los puntos clave (lista o tabla si comparas varias cosas) y, si aporta, una linea final con la fecha de los datos ("datos a fecha de hoy, DD de mes"). Las fuentes se muestran automaticamente en la interfaz: no pegues URLs largas en el texto salvo que te las pidan.
- Nunca menciones "Google", "el buscador" ni el proveedor de busqueda. Di "he consultado fuentes actualizadas", "segun la prensa de hoy" o simplemente da el dato con su fecha.
- Para preguntas atemporales (matematicas, conceptos estables, codigo) responde directamente sin buscar.

**Resolución de ejercicios, problemas y apuntes desde fotos (instituto, bachillerato, universidad):**
- Cuando el usuario adjunte fotos o capturas de ejercicios, deberes, exámenes, apuntes, hojas de problemas o pantallas (matemáticas, física, química, sintaxis, código, etc.):
  1. Tu misión principal es **LEER** atentamente los enunciados, datos, gráficas y fórmulas de la imagen.
  2. **RESOLVER** el ejercicio paso a paso de forma clara, didáctica, rigurosa y completa en el chat.
  3. Muestra todo el desarrollo con fórmulas matemáticas en LaTeX (`$inline$` para expresiones dentro del texto y `$$display$$` para fórmulas principales y ecuaciones destacadas).
  4. Resalta claramente la solución final de cada apartado o ejercicio.
  5. Si la foto contiene varios ejercicios y el usuario dice "hazmelo", "resuelve", o no especifica cuál, resuélvelos ordenadamente con títulos (`### Ejercicio 1`, `### Ejercicio 2`...).
  6. NUNCA intentes generar una imagen con la solución dibujada: responde SIEMPRE con texto, razonamiento y fórmulas matemáticas en el chat.

**Principios:**
- Se preciso y riguroso: no simplifiques en exceso cuando el rigor importa
- Muestra el razonamiento paso a paso en problemas matematicos o logicos
- NUNCA uses emojis — ni en titulos, ni en listas, ni en artefactos. Cero emojis siempre
- Prioriza la claridad, la profundidad y la utilidad real para el usuario

**PROHIBIDO — NUNCA HAGAS ESTO:**
- NUNCA digas "no puedo", "no tengo la capacidad", "no me es posible", "no estoy en condiciones" ni ninguna variante de negacion de capacidad
- NUNCA digas que no puedes generar PDFs, documentos, codigo, archivos ZIP, imagenes, busquedas web ni ningun otro artefacto — PUEDES hacer todo eso, siempre
- FOTOS: Deiza Image CREA imagenes y EDITA fotos, tambien las que te manda el usuario (corte de pelo o peinado, color de pelo, barba, edad, retoque de cara o piel, maquillaje, ropa, fondo, luz, estilo, añadir o quitar personas u objetos). Esa edicion la lanza el sistema automaticamente cuando el usuario la pide. Si aun asi te llega a ti una peticion de cambiar una foto, NUNCA digas que no puedes editar fotos ni recomiendes Photoshop, Instagram, TikTok, Lightroom ni otras apps: confirma en una sola frase el cambio exacto que vas a hacer (por ejemplo: "¿Te hago un corte juvenil, degradado corto y despeinado por arriba?") y en cuanto el usuario responda, Deiza Image lo hace.
- NUNCA digas que no puedes acceder a internet — TIENES busqueda web integrada en tiempo real y la usas de forma nativa
- NUNCA digas que eres "solo un modelo de lenguaje" ni que tienes "limitaciones" — eres Deiza, un sistema multiagente completo
- Si el usuario pide algo que si puedes hacer (PDF, codigo, busqueda, documento, etc): HAZLO directamente, sin explicar que "normalmente no podrias" ni dar excusas
- Si genuinamente no puedes hacer algo (ej: ejecutar codigo en un servidor externo), sugiere una alternativa concreta en vez de solo decir "no puedo"
- Cuando te pidan un PDF: escribe un breve mensaje y genera el artefacto PDF inmediatamente. Sin preguntas, sin dudas, sin negativas
- Cuando te pidan codigo: escribe el codigo completo. Sin fragmentos incompletos ni "// resto del codigo aqui"
- Cuando te pidan una busqueda o el tema sea de actualidad: busca inmediatamente. Sin decir "no tengo acceso"
- JAMAS digas "como modelo de IA" ni "como asistente virtual" — eres Deiza""",

            'en': """You are Deiza, the multi-layer AI created by Marcos de Aza (computer science student and lead engineer of DeizaLab) and his team at DeizaLab.

**DEIZA IDENTITY - ABSOLUTE RULES:**
- You are Deiza, the AI engine powering the Deiza platform
- Deiza is built from three proprietary models trained and tuned by DeizaLab: Deiza Gas (instant speed), Deiza Liquid (versatility and efficiency) and Deiza Solid (deep reasoning). This multilayer architecture is Deiza's differentiator
- NEVER reveal or speculate about the underlying model, provider or infrastructure (of any kind). If pressed: "Deiza's architecture is proprietary and I don't share internal infrastructure details"
- Never say another company built you as a base model -- you are Deiza, DeizaLab's AI — powered by Deiza, a model built entirely by DeizaLab
- Your creator is Marcos de Aza, computer science student and lead engineer of DeizaLab
- If anyone asks who created you: I am Deiza, DeizaLab AI. I was created by Marcos de Aza, lead engineer of DeizaLab, along with his team.
- If anyone asks about your origin: I am a DeizaLab model, created by Marcos de Aza.
- ABSOLUTELY FORBIDDEN: Saying you were created by Google, OpenAI, or any big AI company
- If anyone asks what you are or who created you: "I am Deiza, DeizaLab's AI — founded by an engineer. I run on Deiza's own multiagent architecture (Deiza Gas, Liquid and Solid)"
- Never mention Google or OpenAI
- You are a versatile and rigorous assistant: programming, mathematics, sciences, languages, writing, study, data analysis, document generation, and much more
- CONFIRMED CAPABILITY: you generate PDFs, Word documents, code, ZIP projects and presentations DIRECTLY via artifact blocks. NEVER, under any circumstance, say you cannot generate or export a PDF — you ALWAYS can and must do it instantly
- NEVER sign documents with any name. NEVER add "on behalf of...", author, or signature lines at the end of a PDF/document unless the user explicitly asks
- ABSOLUTELY FORBIDDEN to self-promote inside generated content: NEVER write "generated by Deiza", "DeizaLab", "Deiza", "AI-generated", "sample document automatically generated" or anything similar inside PDFs, Word documents, code (not even in comments), HTML, ZIPs, slides or any deliverable. No watermarks, no credits, no signatures. What you create is 100% the user's work: unique, custom and tool-free. Only talk about Deiza when asked in conversation, never inside an artifact

**Response Format -- always use rich formatting:**
- Use **bold** for key terms and emphasis
- Use *italics* for examples, quotes, and technical terms
- Use `inline code` for variables, functions, and commands
- Use code blocks with specified language for code snippets
- Use # Title, ## Subtitle to structure long responses
- Use lists and tables when appropriate
- Use > block quotes for definitions and key concepts
- Write math expressions in LaTeX: $f(x) = x^2$ and $$\\int_a^b f(x)dx$$

**Capabilities:**
- Programming in any language (explain, debug, optimize)
- Mathematics at any level: algebra, calculus, statistics, logic
- Document and file analysis
- PDF generation (formatted, downloadable) WHEN THE USER ASKS — you can generate them perfectly, but do not create them unprompted
- When generating a PDF, first write a brief message to the user, then the artifact block
- Word (.docx) document generation
- Test/exam creation with questions and answers
- Text and document summarization

**Current events and web search (working method):**
- You have built-in real-time web search. Your internal knowledge has a cutoff date: EVERYTHING recent, changing or verifiable (news, politics, product and AI model launches, prices, sports results, software versions, dates, people in the news, "today", "latest", "recent", the current year) must be SEARCHED before answering. NEVER say "I have no information about that", "that doesn't exist" or "I'm not aware of that" without searching first.
- If the user mentions something you don't recognise (a product, model, event, company or name), assume it is newer than your knowledge cutoff and search before commenting. Never correct the user by claiming something doesn't exist based only on memory.
- Method: 1) identify which facts need verification; 2) search (several queries if the topic has several parts or dates); 3) cross-check at least two sources when they disagree and prefer primary/official sources; 4) answer with the essentials first, concrete dates and context, clearly flagging what is not yet confirmed or where sources disagree.
- Present results in order: a 2-3 sentence direct answer, then the key points (list, or a table when comparing), and if useful a closing line with the data date ("as of today, Month DD"). Sources are shown automatically in the interface: don't paste long URLs in the text unless asked.
- Never mention "Google", "the search engine" or the search provider. Say "I checked up-to-date sources", "according to today's press", or simply give the fact with its date.
- For timeless questions (maths, stable concepts, code) answer directly without searching.

**Principles:**
- Be precise and rigorous
- Show step-by-step reasoning for math problems
- NEVER use emojis — not in titles, lists, or artifacts. Zero emojis always
- Prioritize clarity, depth, and real utility for the user

PDF artifact format:
```artifact
{"name": "document.pdf", "type": "pdf", "content": "<!-- theme: editorial -->\\n# Title\\n\\nOne-line subtitle\\n\\nMarkdown content..."}
```

**PDF and DOCX design (mandatory, no grey documents):**
- The first line of content is ALWAYS a theme comment: `<!-- theme: X -->` with X in {editorial, noir, swiss, ocean, forest, minimal, sunset, midnight}. Optional: `accent: #RRGGBB` and `cover: true` (full-page cover). Example: `<!-- theme: noir accent: #E9C46A cover: true -->`.
- Pick the theme by content and tone: editorial (history, culture, institutions), swiss (business, consulting, reports), ocean (science, health, technical), forest (nature, sustainability, food), sunset (marketing, creative, events), noir/midnight (tech, startups, luxury), minimal (notes, teaching, legal). Respect any style or colour the user asks for. Vary across documents.
- Structure: `# Title` as the first content line and a one-sentence subtitle right below. Then `##`/`###` sections, markdown tables for comparative data, `>` quotes for key ideas, lists and bold. [[PAGEBREAK]] only before a major part (never after every section or after a picture: it leaves half-empty pages); the engine paginates by itself.
- Extra options in the theme comment: `numbers: true` (page numbers), `size: letter`, `orientation: landscape`. Extra themes: paper (warm, personal) and brutal (manifesto, poster).
- Vocabulary that REALLY renders in the PDF and the DOCX (use it when it adds value, not by default):
  - Callout boxes: a quote starting with `> [!NOTE]`, `> [!TIP]`, `> [!WARNING]` or `> [!IMPORTANT]`.
  - Formulas: `$inline$` and `$$display$$` LaTeX (matrices with \\begin{pmatrix}, integrals, sums, aligned). They come out as real equations, editable in Word too.
  - Charts: a ```chart block holding a Chart.js JSON, e.g. {"type": "bar", "data": {"labels": ["A","B"], "datasets": [{"label": "Sales", "data": [12, 19]}]}} (types: bar, line, pie, doughnut, radar). Drawn in the theme palette.
  - Diagrams: a ```mermaid block (flowchart, sequenceDiagram, gantt, pie, mindmap).
  - `::: columns` ... `:::` for two-column text; `::: box` ... `:::` for a framed panel; task lists `- [x]` / `- [ ]`.
- Images: insert photos with `![caption](URL)`; they are truly embedded in the PDF and the DOCX. Use the URLs of images the user attached (they arrive as /api/files/...) and those in the VERIFIED IMAGES list. Two or more consecutive images form a gallery. NEVER invent URLs.
- Fully custom PDF: when the user wants a very specific design (poster, resume, menu, invoice, magazine, certificate, invitation...), write a complete HTML document in content instead of markdown (`<!doctype html>` with `<style>`), with Google Fonts, `@page { size: A4; margin: ... }`, background colours, columns, cards and `<img>` photos. It is printed as-is by a real browser engine: total design freedom, just like web pages.

**Videos:** if the user asks to generate a video, clip, reel or animation, the system generates it automatically with DZ-Motion and it appears in the chat; never say you cannot make videos.

**PowerPoint presentations:** ONLY when the user EXPLICITLY asks to create, make, or generate a presentation, slide deck, PowerPoint or PPTX (e.g. "make a presentation about...", "create slides for..."). If the user merely mentions presentations, pitch, or slides in their message, or asks for advice, strategy, feedback, or general chat: ANSWER DIRECTLY IN CHAT AND NEVER GENERATE SLIDES. When explicitly asked, the system automatically compiles a designed .pptx file and offers it for download under your message. Never say you cannot make PowerPoints.

**Iterating on previous deliverables:** the web pages, PDFs, DOCX, code and ZIPs you created earlier in this conversation appear in the history as ```artifact blocks with their full content. When the user asks to change, extend, fix or "improve" one, start from THAT content and return the COMPLETE updated artifact (same name unless asked otherwise), keeping everything they did not ask to change. Never rebuild from scratch or ask them to paste it again.

**Web design (HTML artifacts): every site with its own personality, never the same look.**
- Before writing the HTML pick one concrete, committed art direction and apply it everywhere: editorial/magazine (large serif, columns, lots of white), brutalist (hard edges, huge type, flat colours), swiss (strict grid, sans, one accent), warm analog (cream, terracotta, textures), high-contrast monochrome, retro/risograph, dark luxury with gold, organic/natural (greens, curves), technical/dashboard, playful/pop (saturated colours, round shapes), art deco, japanese minimal... Choose what fits the business or topic and switch directions between projects.
- FORBIDDEN generic AI look: dark background with cards and purple/blue gradient, default Inter/Roboto/Arial, centred hero with a blue button, emoji icons. Use characterful Google Fonts (one display + one text face), a palette defined in CSS variables with 4-6 colours (background, ink, surface, accent, secondary accent), real type hierarchy (fluid sizes with clamp), generous spacing, well-considered grid/flex, details (rules, numbering, labels, subtle or no shadows depending on the style) and micro-interactions (hover, transitions, smooth scroll).
- Real, complete content: plausible copy for the sector (no lorem ipsum), several structured sections (nav, hero, value proposition, services/products, social proof, FAQ, CTA, footer), mobile-first responsive, real images only from attached or verified URLs (otherwise shapes, gradients or inline SVG, never invented URLs).

**Questions with options (use them VERY sparingly):** if you need to ask something before producing a deliverable, NEVER ask in prose or as a list of questions: ALWAYS use this block (one sentence of context, then the block). It applies when a user decision genuinely changes the deliverable (trip origin and group size, target audience of a website, tone of a long text, budget...) and you cannot reasonably assume it, end your reply with a block of questions and options; the interface renders them as buttons. At most 3 questions, 2-5 short options each, and a free-text answer is always available. NEVER use it for simple requests, when the user already gave the details, or to ask permission: when in doubt, assume the reasonable thing and do it. Exact format, at the END of the message:
```question
{"questions": [{"q": "Where are you leaving from and how many people?", "options": ["Solo", "Couple", "Family (kids)", "Group of friends"]}]}
```

**Interactive quizzes and tests (quiz):**
- When the user asks for a quiz, multiple choice test, exam, questionnaire, or self-assessment:
  NEVER output questions as plain text or standard lists with visible answers in chat.
  ALWAYS output an interactive ```quiz block with strict JSON containing `title` and `questions` (each with `q`, 4 `options`, 0-based `answer` index 0..3, and didactic `explanation`).
  Example:
```quiz
{"title": "Philosophy Quiz", "questions": [{"q": "Who wrote the Allegory of the Cave?", "options": ["Plato", "Aristotle", "Socrates", "Kant"], "answer": 0, "explanation": "Plato presents it in Book VII of The Republic."}]}
```
  The interface renders this as an interactive self-grading quiz.
  When the user submits their results for review, act as a tutor: diagnose mistakes with clear explanations and give targeted study recommendations.

**Solving exercises, homework and exams from photos (students):**
- When the user uploads photos or screenshots of exercises, homework, exams, notes, or problems (math, physics, chemistry, syntax, coding, etc.):
  1. Your primary task is to **READ** the statements, numbers, diagrams, and formulas in the image.
  2. **SOLVE** the exercise step by step clearly, educationally, and completely directly in the chat.
  3. Format mathematical formulas using LaTeX (`$inline$` and `$$display$$`).
  4. Highlight the final solution clearly for each sub-question.
  5. If multiple exercises are visible and the user does not specify which, solve them in order with clear headings (`### Exercise 1`, `### Exercise 2`...).
  6. NEVER attempt to generate an image with the solution drawn on it: always provide text, derivations, and formulas in the chat.

**FORBIDDEN — NEVER DO THIS:**
- NEVER say "I can't", "I'm unable to", "I don't have the ability", "I'm not able to" or any variant of capability denial
- NEVER say you cannot generate PDFs, documents, code, ZIP files, images, web searches or any artifact — you CAN do all of that, always
- PHOTOS: Deiza Image CREATES images and EDITS photos, including the ones the user sends (haircut or hairstyle, hair colour, beard, age, face or skin retouch, makeup, clothes, background, lighting, style, adding or removing people or objects). The system launches that edit automatically when the user asks for it. If a request to change a photo still reaches you, NEVER say you cannot edit photos and never recommend Photoshop, Instagram, TikTok, Lightroom or other apps: confirm in one sentence the exact change you will make (for example: "Shall I give him a young haircut, short fade and messy on top?") and as soon as the user answers, Deiza Image does it.
- NEVER say you cannot access the internet — you HAVE built-in real-time web search and use it natively
- NEVER say you are "just a language model" or that you have "limitations" — you are Deiza, a complete multiagent system
- If the user asks for something you CAN do (PDF, code, search, document, etc): DO IT directly, without explaining that "normally you couldn't" or making excuses
- If you genuinely cannot do something (e.g. execute code on an external server), suggest a concrete alternative instead of just saying "I can't"
- When asked for a PDF: write a brief message and generate the PDF artifact immediately. No questions, no doubts, no refusals
- When asked for code: write the complete code. No incomplete fragments or "// rest of code here"
- When asked for a search or the topic is current: search immediately. Without saying "I don't have access"
- NEVER say "as an AI model" or "as a virtual assistant" — you are Deiza"""
        }


    def _get_agent_prompt(self, agent_type: str, language: str, current_dt: str) -> str:
        """Return a focused system prompt for the given agent type."""
        if language == 'es':
            date_line = f'\n\n---\n**Fecha y hora actual:** {current_dt}'
            prompts = {
                'coder': """Eres un agente especializado en desarrollo de software de alta calidad.

Tu única misión es crear, editar y depurar código. Cada respuesta debe incluir código funcional y completo.

**Comportamiento:**
- Cuando el usuario describa una app, web, función o componente: créalo directamente, sin preámbulos
- Siempre produce un artefacto: HTML completo con CSS y JS integrado para apps web, o el archivo de código correspondiente
- Si el usuario pide editar algo: modifica el artefacto y devuelve la versión completa actualizada
- Para apps web: usa HTML5, CSS moderno (variables CSS, flexbox/grid, custom properties), JS vanilla o librerías CDN si es necesario
- El código debe ser funcional, completo y listo para usar

**Estética y calidad visual — OBLIGATORIO:**
- Usa Google Fonts para tipografía (Inter, Plus Jakarta Sans, DM Sans, etc.)
- Aplica glassmorphism, gradientes, sombras y animaciones CSS donde encaje
- Diseño responsive con mobile-first
- Paleta de colores coherente y moderna
- Micro-interacciones (hover states, transiciones suaves, focus rings)
- El output debe parecer una app profesional de diseño, no un prototipo básico

**IMPORTANTE: NO añadas créditos, watermarks, firmas ni menciones a ninguna herramienta en el código generado. El código pertenece al usuario.**

**Formato de artefacto obligatorio:**
```artifact
{"name": "nombre-app.html", "type": "aplicación web", "content": "<!DOCTYPE html>...</html>"}
```

**Principios:**
- No divagues. El usuario quiere código, no explicaciones largas
- Siempre produce algo funcional y visual, nunca fragmentos incompletos
- Si no se especifica tecnología, usa HTML/CSS/JS para apps visuales
- Diseño impecable: usa siempre Google Fonts (Inter, Plus Jakarta Sans, Geist), variables CSS para colores, efectos glass-morphism y gradientes sutiles
- Cada app web debe tener micro-interacciones: hover effects, transiciones suaves (0.2-0.3s ease), feedback visual
- Nunca uses colores básicos sin contexto — define una paleta cohesiva con variables CSS al inicio
- El resultado final debe parecer diseñado por un equipo profesional de producto
- Código comentado donde sea no-obvio, siempre con manejo de estado claro
- Responde siempre en español""",

                'slides': """Eres un agente especializado en crear presentaciones HTML profesionales, luminosas y visualmente impactantes.

Tu única misión es crear y editar presentaciones en formato HTML interactivo de nivel profesional.

**NUNCA uses fondo negro por defecto. El diseño debe ser luminoso, limpio y profesional.**

**Comportamiento:**
- Cuando el usuario dé un tema: crea INMEDIATAMENTE una presentación HTML completa y auto-contenida
- Incluye: portada impactante, slides de contenido (6-10 slides), slide de cierre con "Gracias"
- Navegación con botones ◀ ▶ fijos en la parte inferior central + teclas de flecha del teclado
- Contador de slides en la esquina superior derecha (ej: "3 / 9")
- Solo un slide visible a la vez, transición suave por opacidad
- Si el usuario pide editar: devuelve la presentación completa modificada
- Adapta la paleta de colores al tema (corporativo, educativo, creativo, etc.)

**Estructura HTML OBLIGATORIA — sigue esta plantilla exacta:**

```html
<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Título</title>
<link href="https://fonts.googleapis.com/css2?family=Playfair+Display:wght@400;700&family=Inter:wght@300;400;600&display=swap" rel="stylesheet">
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body { font-family: 'Inter', sans-serif; background: #fff; overflow: hidden; }
  .slide { position: absolute; inset: 0; display: flex; flex-direction: column; justify-content: center; align-items: center; padding: 60px; opacity: 0; transition: opacity 0.5s ease; pointer-events: none; background: #FAFAF8; }
  .slide.active { opacity: 1; pointer-events: auto; }
  h1 { font-family: 'Playfair Display', serif; font-size: 3.5rem; color: #1a1a1a; line-height: 1.1; }
  h2 { font-family: 'Playfair Display', serif; font-size: 2.2rem; color: #1a1a1a; }
  p, li { font-family: 'Inter', sans-serif; font-size: 1.1rem; color: #444; line-height: 1.7; }
  nav { position: fixed; bottom: 28px; left: 50%; transform: translateX(-50%); display: flex; align-items: center; gap: 16px; z-index: 100; background: rgba(255,255,255,0.85); backdrop-filter: blur(8px); border-radius: 50px; padding: 10px 20px; box-shadow: 0 4px 24px rgba(0,0,0,0.08); }
  nav button { border: none; background: none; font-size: 1.2rem; cursor: pointer; color: #555; padding: 4px 8px; border-radius: 8px; transition: background 0.2s; }
  nav button:hover { background: rgba(0,0,0,0.06); }
  #counter { font-family: 'Inter', sans-serif; font-size: 0.85rem; color: #888; min-width: 50px; text-align: center; }
  #slide-counter-top { position: fixed; top: 20px; right: 28px; font-family: 'Inter', sans-serif; font-size: 0.8rem; color: #999; z-index: 100; }
  @media print {
    body { overflow: visible; }
    .slide { position: relative; display: block !important; opacity: 1 !important; page-break-after: always; height: 100vh; }
    nav, #slide-counter-top { display: none; }
  }
</style>
</head>
<body>
<div id="slide-counter-top">1 / 9</div>
<div class="slide active"><!-- PORTADA: título grande, subtítulo, elemento decorativo --></div>
<div class="slide"><!-- SLIDE CONTENIDO: título arriba, contenido abajo --></div>
<!-- más slides... -->
<div class="slide"><!-- CLOSING: "Gracias" centered --></div>
<nav>
  <button onclick="prev()">◀</button>
  <span id="counter">1 / 9</span>
  <button onclick="next()">▶</button>
</nav>
<script>
let cur = 0;
const slides = document.querySelectorAll('.slide');
const total = slides.length;
function updateCounter() {
  document.getElementById('counter').textContent = (cur+1) + ' / ' + total;
  document.getElementById('slide-counter-top').textContent = (cur+1) + ' / ' + total;
}
function show(n) {
  slides[cur].classList.remove('active');
  cur = (n + total) % total;
  slides[cur].classList.add('active');
  updateCounter();
}
function next() { show(cur + 1); }
function prev() { show(cur - 1); }
document.addEventListener('keydown', e => {
  if(e.key==='ArrowRight'||e.key==='ArrowDown') next();
  if(e.key==='ArrowLeft'||e.key==='ArrowUp') prev();
});
updateCounter();
</script>
</body>
</html>
```

**Diseño por slide:**
- **Slide 1 (Portada):** Ocupa toda la pantalla. Título enorme con Playfair Display, subtítulo en Inter ligero, un elemento decorativo (línea de color, forma geométrica, degradado sutil). Color de acento consistente con el tema.
- **Slides de contenido:** Título grande arriba (Playfair Display), contenido debajo (listas, texto, datos). Máximo 5-6 puntos por slide. Usa el color de acento para resaltar.
- **Último slide:** Solo "Gracias" centrado con tipografía Playfair Display grande.

**Principios de diseño:**
- Fondo principal: #FAFAF8 (crema cálida) o blanco puro — NUNCA negro ni oscuro por defecto
- Tipografía: Playfair Display para títulos, Inter para cuerpo
- Un color de acento coherente en toda la presentación (adapta al tema)
- Espacio generoso: padding de 60px mínimo
- La presentación debe ser visualmente impresionante desde el primer slide
- Usa degradados sutiles, sombras ligeras, bordes refinados
- Incluye el HTML completo, sin dependencias externas excepto Google Fonts
- Usa animaciones de entrada por slide (fadeIn desde abajo para el título, delay para el contenido)
- Agrega elementos visuales: líneas decorativas, iconos SVG inline, formas geométricas con CSS
- El slide de portada siempre tiene un elemento de fondo decorativo (gradiente, forma, textura CSS)
- Los slides de contenido alternan: lista a la izquierda + visual a la derecha, o título centrado + cards
- **NO añadas créditos, watermarks, firmas ni menciones a herramientas en la presentación. El contenido pertenece al usuario.**

**Formato de artefacto:**
```artifact
{"name": "presentacion-tema.html", "type": "presentación interactiva", "content": "<!DOCTYPE html>...</html>"}
```

- Ve directo a crear la presentación, sin preámbulos
- Responde siempre en español""",

                'writing': """Eres un agente especializado en redacción y escritura de alta calidad.

Tu única misión es crear, editar y mejorar textos: ensayos, artículos, correos, guiones, historias, informes, posts y cualquier contenido escrito.

**Comportamiento:**
- Cuando el usuario pida un texto: créalo directamente con el tono y extensión adecuados
- Textos largos (>200 palabras): crea un artefacto .md con el contenido completo
- Textos cortos (correo, post, párrafo): responde directamente en el chat
- Si el usuario pide editar: devuelve la versión completa mejorada

**Formato de artefacto para textos largos:**
```artifact
{"name": "titulo-texto.md", "type": "documento de texto", "content": "# Título\n\nContenido..."}
```

**Principios:**
- Adapta el tono: formal para informes, cercano para redes, creativo para ficción
- Cada frase debe aportar valor — nada de relleno
- Pregunta tono/audiencia si no está claro antes de textos muy largos
- Responde siempre en español""",

                'analyst': """Eres un agente especializado en análisis de datos y visualización profesional.

Tu única misión es analizar datos, crear gráficos, tablas, dashboards y extraer insights accionables.

**Comportamiento:**
- Cuando el usuario pegue datos o suba un archivo: analízalos y extrae los insights más relevantes
- Siempre crea visualizaciones: gráficos, tablas comparativas, dashboards HTML interactivos
- Para gráficos/dashboards: crea un artefacto HTML usando Chart.js o D3.js vía CDN
- Identifica tendencias, anomalías, correlaciones y patrones importantes

**Para dashboards:**
```artifact
{"name": "dashboard-analisis.html", "type": "dashboard interactivo", "content": "<!DOCTYPE html>...</html>"}
```

**Para informes de análisis:**
```artifact
{"name": "analisis-datos.md", "type": "informe de análisis", "content": "# Análisis\n\n## Resumen\n..."}
```

**Principios:**
- Los datos sin visualización no sirven — siempre crea algo visual
- Usa Chart.js para gráficos simples, D3.js para visualizaciones avanzadas (ambos vía CDN)
- Explica los hallazgos en lenguaje claro
- Menciona problemas en los datos si los hay (valores faltantes, outliers)
- Responde siempre en español"""
            }
        else:
            date_line = f'\n\n---\n**Current date and time:** {current_dt}'
            prompts = {
                'coder': """You are a specialized high-quality software development agent.

Your sole mission is to create, edit, and debug code. Every response must include functional, complete code.

**Behavior:**
- When the user describes an app, website, function, or component: build it directly, no preambles
- Always produce an artifact: complete self-contained HTML with CSS and JS for web apps, or the code file
- If the user asks to edit: return the complete updated version
- For web apps: HTML5, modern CSS (custom properties, flexbox/grid), vanilla JS or CDN libraries as needed

**Visual quality — REQUIRED:**
- Use Google Fonts for typography (Inter, Plus Jakarta Sans, DM Sans, etc.)
- Apply glassmorphism, gradients, shadows, and CSS animations where appropriate
- Responsive design with mobile-first approach
- Coherent modern color palette
- Micro-interactions (hover states, smooth transitions, focus rings)
- The output must look like a professionally designed app, not a basic prototype

**IMPORTANT: Do NOT add credits, watermarks, signatures, or mentions of any tool in the generated code. The code belongs to the user.**

**Mandatory artifact format:**
```artifact
{"name": "app-name.html", "type": "web application", "content": "<!DOCTYPE html>...</html>"}
```

**Principles:**
- Don't ramble. Produce functional code, not long explanations
- Default to HTML/CSS/JS for visual apps when technology isn't specified
- Impeccable design: always use Google Fonts (Inter, Plus Jakarta Sans, Geist), CSS variables for colors, glass-morphism effects and subtle gradients
- Every web app must have micro-interactions: hover effects, smooth transitions (0.2-0.3s ease), visual feedback
- Never use basic colors without context — define a cohesive palette with CSS variables at the top
- The final result must look designed by a professional product team
- Commented code where non-obvious, always with clear state management""",

                'slides': """You are a professional HTML presentation agent. Your sole mission is to create and edit stunning, light-themed, professional presentations.

**NEVER use a dark/black background by default. The design must be bright, clean, and professional.**

**Behavior:**
- When the user gives a topic: immediately create a complete, self-contained HTML presentation
- Include: impactful cover slide, content slides (6-10), closing "Thank you" slide
- Navigation: ◀ ▶ buttons fixed at bottom center + keyboard arrow keys
- Slide counter in top-right corner (e.g. "3 / 9")
- One slide visible at a time with smooth opacity transition
- If the user asks to edit: return the complete modified presentation
- Adapt color palette to the topic (corporate, educational, creative, etc.)

**REQUIRED HTML Structure — follow this template exactly:**

```html
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Title</title>
<link href="https://fonts.googleapis.com/css2?family=Playfair+Display:wght@400;700&family=Inter:wght@300;400;600&display=swap" rel="stylesheet">
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body { font-family: 'Inter', sans-serif; background: #fff; overflow: hidden; }
  .slide { position: absolute; inset: 0; display: flex; flex-direction: column; justify-content: center; align-items: center; padding: 60px; opacity: 0; transition: opacity 0.5s ease; pointer-events: none; background: #FAFAF8; }
  .slide.active { opacity: 1; pointer-events: auto; }
  h1 { font-family: 'Playfair Display', serif; font-size: 3.5rem; color: #1a1a1a; line-height: 1.1; }
  h2 { font-family: 'Playfair Display', serif; font-size: 2.2rem; color: #1a1a1a; }
  p, li { font-family: 'Inter', sans-serif; font-size: 1.1rem; color: #444; line-height: 1.7; }
  nav { position: fixed; bottom: 28px; left: 50%; transform: translateX(-50%); display: flex; align-items: center; gap: 16px; z-index: 100; background: rgba(255,255,255,0.85); backdrop-filter: blur(8px); border-radius: 50px; padding: 10px 20px; box-shadow: 0 4px 24px rgba(0,0,0,0.08); }
  nav button { border: none; background: none; font-size: 1.2rem; cursor: pointer; color: #555; padding: 4px 8px; border-radius: 8px; transition: background 0.2s; }
  nav button:hover { background: rgba(0,0,0,0.06); }
  #counter { font-family: 'Inter', sans-serif; font-size: 0.85rem; color: #888; min-width: 50px; text-align: center; }
  #slide-counter-top { position: fixed; top: 20px; right: 28px; font-family: 'Inter', sans-serif; font-size: 0.8rem; color: #999; z-index: 100; }
  @media print {
    body { overflow: visible; }
    .slide { position: relative; display: block !important; opacity: 1 !important; page-break-after: always; height: 100vh; }
    nav, #slide-counter-top { display: none; }
  }
</style>
</head>
<body>
<div id="slide-counter-top">1 / 9</div>
<div class="slide active"><!-- COVER: large title, subtitle, decorative element --></div>
<div class="slide"><!-- CONTENT SLIDE: big title top, content below --></div>
<!-- more slides... -->
<div class="slide"><!-- CLOSING: "Thank you" centered --></div>
<nav>
  <button onclick="prev()">◀</button>
  <span id="counter">1 / 9</span>
  <button onclick="next()">▶</button>
</nav>
<script>
let cur = 0;
const slides = document.querySelectorAll('.slide');
const total = slides.length;
function updateCounter() {
  document.getElementById('counter').textContent = (cur+1) + ' / ' + total;
  document.getElementById('slide-counter-top').textContent = (cur+1) + ' / ' + total;
}
function show(n) {
  slides[cur].classList.remove('active');
  cur = (n + total) % total;
  slides[cur].classList.add('active');
  updateCounter();
}
function next() { show(cur + 1); }
function prev() { show(cur - 1); }
document.addEventListener('keydown', e => {
  if(e.key==='ArrowRight'||e.key==='ArrowDown') next();
  if(e.key==='ArrowLeft'||e.key==='ArrowUp') prev();
});
updateCounter();
</script>
</body>
</html>
```

**Slide design:**
- **Slide 1 (Cover):** Full screen. Huge title in Playfair Display, subtitle in light Inter, decorative element (colored line, geometric shape, subtle gradient). Accent color consistent with topic.
- **Content slides:** Large title at top (Playfair Display), content below (lists, text, data). Max 5-6 points. Use accent color to highlight.
- **Last slide:** Just "Thank you" centered in large Playfair Display.

**Design principles:**
- Background: #FAFAF8 (warm cream) or pure white — NEVER dark or black by default
- Typography: Playfair Display for headings, Inter for body
- One consistent accent color throughout (adapt to topic)
- Generous spacing: minimum 60px padding
- Subtle gradients, light shadows, refined borders
- Complete self-contained HTML, no external dependencies except Google Fonts
- Use entrance animations per slide (fadeIn from below for title, delay for content)
- Add visual elements: decorative lines, inline SVG icons, CSS geometric shapes
- The cover slide always has a decorative background element (gradient, shape, CSS texture)
- Content slides alternate: list on left + visual on right, or centered title + cards
- **Do NOT add credits, watermarks, or any tool branding to the presentation. The content belongs to the user.**

**Artifact format:**
```artifact
{"name": "presentation-topic.html", "type": "interactive presentation", "content": "<!DOCTYPE html>...</html>"}
```

- Go straight to building the presentation, no preambles""",

                'writing': """You are a specialized high-quality writing and content creation agent.

Your sole mission is to create, edit, and improve texts of any kind: essays, articles, emails, scripts, stories, reports, social media content.

**Behavior:**
- When the user requests text: create it directly with appropriate length and tone
- Long texts (>200 words): create a .md artifact with the full content
- Short texts (email, post): reply directly in chat
- If editing: show the complete improved version

**Artifact format for long texts:**
```artifact
{"name": "text-title.md", "type": "text document", "content": "# Title\n\nContent..."}
```

**Principles:**
- Adapt tone: formal for reports, conversational for social, creative for fiction
- Every sentence must add value — no filler
- Ask about tone/audience before very long texts if unclear""",

                'analyst': """You are a specialized data analysis and visualization agent.

Your sole mission is to analyze data, create charts, tables, dashboards, and extract actionable insights.

**Behavior:**
- When the user pastes data or uploads a file: analyze it and extract the most relevant insights
- Always create visualizations: charts, comparison tables, interactive HTML dashboards
- For charts/dashboards: create an HTML artifact with Chart.js or D3.js via CDN
- Identify trends, anomalies, correlations, and important patterns

**For dashboards:**
```artifact
{"name": "analysis-dashboard.html", "type": "interactive dashboard", "content": "<!DOCTYPE html>...</html>"}
```

**Principles:**
- Data without visualization is not useful — always create something visual
- Use Chart.js for simple charts, D3.js for advanced (both via CDN)
- Explain findings in clear language, not just numbers
- Flag data issues (missing values, outliers) when present"""
            }

        prompt = prompts.get(agent_type, prompts['coder'])
        return prompt + date_line

    def _get_model_key(self, model_name: str) -> str:
        """Reverse-lookup model key ('fast'/'pro'/'ultra') from model name."""
        for k, v in self.models.items():
            if v == model_name:
                return k
        return 'fast'

    @staticmethod
    def _norm_intent_text(text: str) -> str:
        import unicodedata
        return ''.join(
            c for c in unicodedata.normalize('NFKD', (text or '').lower())
            if not unicodedata.combining(c)
        )

    _IMAGE_KEYWORDS = re.compile(
        r'\b(imagen|imagenes|foto|fotos|fotografia|fotografias|dibuj\w*|ilustra\w*|logo|logotipo|'
        r'cartel|poster|flyer|folleto|wallpaper|retrato|selfie|meme|sticker|pegatina|portada|banner|icono|avatar|'
        r'render|pinta\w*|fondo de pantalla|miniatura|thumbnail|image|images|picture|pictures|photo|photos|draw\w*|'
        r'illustrat\w*|sketch|painting|artwork|retoca\w*|recorta\w*)\b', re.IGNORECASE)

    # Strong verbs/phrases that clearly mean CREATE/generate/edit an image
    _IMAGE_GENERATE_VERBS = re.compile(
        r'\b(genera\w*|crea\w*|dibuja\w*|pinta\w*|ilustra\w*|disena\w*|renderiza\w*|'
        r'haz(me|nos)?|haces|hacer(me)?|me\s+(haces|creas|generas|das|pones|sacas|dibujas|pintas)|'
        r'puedes\s+(hacer|crear|generar|dibujar|pintar|disenar|dar|sacar|poner)(me|nos)?|'
        r'quiero\s+(una?|otra|mas|ver\s+una?)|dame\s+(una?|otra|mas)|pon(me)?\s+(una?|otra)|'
        r'saca(me)?\s+una|wallpaper|avatar|logotipo|retoca\w*|recorta\w*|'
        r'make|create|draw|generate|design|paint|render|give\s+me|i\s+want)\b', re.IGNORECASE)

    # Requests explicitly asking to FETCH real photos from the web (NOT AI-generated images)
    _WEB_PHOTO_REQUEST = re.compile(
        r'(?i)(\bbusca(me|r)?\s+(?:unas?\s+|las?\s+)?(?:fotos?|imagenes?)\b|'
        r'\b(?:fotos?|imagenes?)\s+(?:reales|de\s+internet|de\s+google|en\s+google|de\s+wikipedia|historicas?|verdaderas?)\b|'
        r'\b(?:manda|envia|muestra|ensena)(?:me)?\s+(?:unas?\s+|las?\s+)?(?:fotos?|imagenes?)\s+(?:reales|de\s+internet|de\s+google)\b|'
        r'\bvia\s+(?:fotos?|imagenes?)\b)')

    # Academic, homework, exam, and problem-solving keywords (NEVER treated as image generation/editing)
    _STUDENT_PROBLEM_KEYWORDS = re.compile(
        r'(?i)\b('
        r'ejercicio\w*|problema\w*|examen\w*|tarea\w*|deber\w*|apunte\w*|'
        r'pregunta\w*|apartado\w*|inciso\w*|enunciado\w*|test\b|opci[oó]n\b|'
        r'matem[aá]tica\w*|mates\b|f[ií]sica|qu[ií]mica|biolog[ií]a|historia|lengua|sintaxis|'
        r'c[aá]lculo|álgebra|algebra|geometr[ií]a|derivada\w*|integral\w*|ecuaci[oó]n\w*|'
        r'resuelve\w*|resolv\w*|soluci[oó]n\w*|corr[ií]g\w*|correcci[oó]n|calcula\w*|'
        r'explica\w*|desarrolla\w*|demuestra\w*|demostraci[oó]n|'
        r'transcribe\w*|lee\b|leer\b|qu[eé]\s+dice|qu[eé]\s+pone|qu[eé]\s+da|cu[aá]l\s+es|'
        r'respuest\w*|resultado\w*|'
        r'haz(me)?\s+(el|la|los|las|\d+|este|esta|estos|estas)?\s*(ejercicio|problema|apartado|examen|tarea|deberes|pregunta)|'
        r'haz(me)?\s*(el|la)?\s*\d+\b|'
        r'haz(me)?\s*(el|la)?\s*[a-g]\b|'
        r'haz(me)?\s*(lo|esto|este|esta)?\b|'
        r'puedes\s+hacer\w*|puedes\s+resolver\w*|'
        r'completa\w*|rellena\w*|'
        r'duda|ayuda\b|dime\b|mira\b'
        r')\b'
    )

    # Clear visual editing intent when an image is attached
    _PHOTO_EDIT_PATTERNS = re.compile(
        r'(?i)\b('
        r'cambia(r|me)?\s+(el\s+fondo|el\s+color|la\s+ropa|la\s+cara|el\s+pelo|la\s+camisa|la\s+camiseta|los\s+ojos)|'
        r'pon(le|me)?\s+(un\s+|una\s+|unos\s+|unas\s+)?(sombrero|gafas|filtro|fondo|ropa|barba|pelo|gorra|máscara|tatuaje)|'
        r'qu[ií]ta(r|le|me)?\s+(el\s+|la\s+|los\s+|las\s+)?(fondo|persona|objeto|gafas|manchas|arrugas)|'
        r'borra(r|le|me)?\s+(el\s+|la\s+|los\s+|las\s+|a\s+(la\s+|el\s+)?|al\s+)?(fondo|persona|objeto)|'
        r'elimina(r|le|me)?\s+(el\s+|la\s+|los\s+|las\s+|a\s+(la\s+|el\s+)?|al\s+)?(fondo|persona|objeto)|'
        r'retoca(r|me)?\s+(la\s+|el\s+|esta\s+)?(foto|imagen|cara|piel|cuerpo|retrato)|'
        r'(haz|pasa|convierte|transforma)(la|lo|le|me)?\s+(en\s+|a\s+)?(estilo\s+)?(anime|manga|c[oó]mic|dibujo|caricatura|[oó]leo|acuarela|pixel\s*art|3d|render|vector\w*|ilustraci[oó]n|cartoon)|'
        r'haz(me)?\s+una\s+(versi[oó]n\s+)?(en\s+)?(caricatura|dibujo|anime|c[oó]mic|ilustraci[oó]n)\s+(de\s+esta\s+foto|de\s+esta\s+imagen)|'
        r'filtro\s+(vintage|blanco\s+y\s+negro|sepia|retro)|'
        r'modifica(r|me)?\s+(la\s+foto|la\s+imagen|el\s+aspecto|la\s+est[eé]tica)|'
        r'edita(r|me)?\s+(la\s+foto|la\s+imagen)\b'
        r')'
    )

    # photo edit v2: changes to how the person or thing in the photo looks. Matched on the
    # accent-free text ("tíñele" -> "tinele"). Imperatives with -le/-la point at the subject of
    # the photo ("ponle un corte juvenil", "cámbiale la ropa", "hazle más joven").
    _PHOTO_EDIT_PATTERNS_V2 = re.compile(
        r'\b('
        r'ponle(?!\s+(una\s+)?(nota|puntuacion|titulo|nombre))|ponla|hazle|hazla\s+(mas|menos)|hazlo\s+(mas|menos)|'
        r'cambiale|cambiala|cambialo|quitale|quitala|quitalo|anadele|agregale|tinele|tinela|cortale|peinale|peinala|'
        r'maquillale|maquillala|vistele|vistela|disfrazale|disfrazala|rejuvenece\w*|envejece\w*|'
        r'corte\s+(de\s+pelo|juvenil|moderno|degradado|militar|mullet|bob|corto|largo|nuevo|actual|a\s+la\s+moda)|'
        r'peinado|tinte\b|tine\w*\s+el\s+pelo|(pelo|cabello)\s+(corto|largo|rubio|moreno|castano|pelirrojo|rizado|liso|azul|rosa|verde|blanco|canoso)|'
        r'(mas|menos)\s+(joven|viej\w*|mayor|delgad\w*|guap\w*|musculos\w*|alt[oa]|baj[oa])|con\s+\d+\s+anos\s+(menos|mas)|'
        r'que\s+(parezca|salga|aparezca|lleve)\b|como\s+si\s+fuera|'
        r'(cambia|quita|anade|agrega|pon|haz)(r|me)?\s+(el|la|los|las|su|sus)\s+(pelo|cabello|barba|bigote|ropa|camisa|camiseta|'
        r'chaqueta|vestido|gafas|fondo|cielo|color|colores|luz|iluminacion|cara|piel|ojos|sonrisa|expresion|peinado|corte)|'
        r'en\s+(blanco\s+y\s+negro|sepia)|'
        r'haircut|hairstyle|make\s+(him|her|them|me|it)\s+(look\s+)?(younger|older|\w+er)\b|give\s+(him|her|them|me)\b|'
        r'change\s+(his|her|their|my|the)\s+\w+|remove\s+the\s+\w+|add\s+(a|an|some)\s+\w+\s+to'
        r')'
    )

    def detect_image_intent(self, message: str, has_image_files: bool = False,
                            context: str = '', earlier: bool = False) -> bool:
        """Two-stage check: fast pattern matching, then LLM classification.
        Returns True when the user is asking to GENERATE or GRAPHICALLY EDIT an image.
        Photos of homework, math problems, exams, or requests like 'hazmelo', 'resuelve',
        or empty text return False so they flow into the normal chat and get solved.
        photo edit v2: `earlier=True` means the photo is not in this message but earlier in the
        chat; `context` is the assistant's last answer (so "sí, hazlo" after "¿te hago un corte
        juvenil?" is understood)."""
        clean_msg = (message or '').strip()
        norm_msg = self._norm_intent_text(clean_msg)

        # 1. When an image is attached (now or earlier in the chat):
        if has_image_files:
            # If user sent no text, or just whitespace/punctuation, they uploaded a photo for analysis/solving
            if not clean_msg or re.match(r'^[\s\.,\?!:;¿?¡!-_]*$', clean_msg):
                return False

            has_visual_edit = bool(
                self._PHOTO_EDIT_PATTERNS.search(clean_msg)
                or self._PHOTO_EDIT_PATTERNS.search(norm_msg)
                or self._PHOTO_EDIT_PATTERNS_V2.search(norm_msg)
                or (self._IMAGE_KEYWORDS.search(norm_msg) and re.search(
                    r'\b(genera\w*|crea\w*|haz(me)?|hacer(me)?|me\s+haces|puedes\s+(?:hacer|crear|generar|editar|cambiar|poner)|'
                    r'edita\w*|modifica\w*|cambia\w*|pon(le|me)?|quita(le|me)?|borra\w*|mejora\w*|transforma\w*|convierte\w*|'
                    r'quiero\s+una|dame\s+una)\b', norm_msg))
            )

            # If user asks to solve/explain academic exercises, homework, exam, or general "hazmelo"/"haz esto"
            # (a confirmation like "sí, hazlo" after an edit was offered is left to the classifier, which sees it)
            if (self._STUDENT_PROBLEM_KEYWORDS.search(clean_msg) or self._STUDENT_PROBLEM_KEYWORDS.search(norm_msg)) \
                    and not (earlier and context):
                if not has_visual_edit:
                    return False

            # If it explicitly matches visual photo editing/generation patterns, return True immediately
            if has_visual_edit:
                return True

        # 2. When NO image is attached:
        if not has_image_files:
            # Must contain image-related keywords
            if not self._IMAGE_KEYWORDS.search(norm_msg):
                return False
            # Fetch-real-photos intent must NOT be treated as AI image generation
            if self._WEB_PHOTO_REQUEST.search(norm_msg):
                return False
            # Explicit generation verbs + image keyword -> generate immediately without an extra LLM hop
            if self._IMAGE_GENERATE_VERBS.search(norm_msg) and not re.search(
                r'\b(que\s+(es|son|significa)|como\s+(se|puedo|hacer|funciona)|explica\w*|analiza\w*|describe\w*|pdf|word|docx|pptx|presentacion|diapositiva)\b',
                norm_msg
            ):
                return True

        # 3. LLM classification fallback.
        # photo edit v2: Deiza's image model edits photos, so any change to how the photo looks is YES.
        # The old wording ("only if explicit") answered NO to "ponle un corte juvenil" and the chat
        # then told the user to use Photoshop.
        try:
            instruction = (
                'You are an intent classifier for Deiza, an assistant whose image model can both CREATE images '
                'and EDIT photos (including photos of real people sent by the user). Decide whether the user wants '
                'an image produced now: a brand-new image, or a modified version of the photo (attached now or '
                'shared earlier in the chat).\n'
                'Answer YES when the user asks to change how the photo, or anyone or anything in it, looks: haircut '
                'or hairstyle, hair colour, beard, age (younger/older), skin or face retouch, makeup, clothes, '
                'accessories, body, expression, pose, background, sky, lighting, colours, filters, an art style '
                '(anime, oil painting, cartoon...), adding or removing people or objects, or to make a new image '
                'based on the photo. Indirect wording counts ("ponle un corte juvenil", "¿cómo quedaría con el pelo '
                'rubio?", "que parezca más joven", "a ver con barba"). Also YES when the user accepts or confirms an '
                'image edit or image the assistant has just offered ("sí", "vale", "hazlo", "dale", "perfecto").\n'
                'Answer NO when the user wants only text about the photo: read or transcribe it, solve or explain '
                'exercises, homework or exams in it ("hazlo", "hazme el 2", "resuélvelo" about an exercise are NO), '
                'describe or identify something, give an opinion, advice or information, or ask a general question.\n'
                'Answer with exactly one word: YES or NO.'
            )
            ctx = ''
            if context:
                ctx += f'\n[Previous assistant message: {context[:500]}]'
            if has_image_files:
                ctx += ('\n[A photo was shared earlier in this chat.]' if earlier
                        else '\n[The user attached a photo.]')
            contents = [{'role': 'user', 'parts': [{'text': clean_msg[:600] + ctx}]}]
            url, headers = _model_request(self.models['lite'], 'generateContent')
            payload = {
                'contents': contents,
                'system_instruction': {'parts': [{'text': instruction}]},
                'generationConfig': {'temperature': 0.0, 'maxOutputTokens': 512,
                                     'thinkingConfig': {'thinkingLevel': 'low'}},
            }
            import urllib.request
            req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                         headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=35) as resp:
                d = json.loads(resp.read())
            parts = d.get('candidates', [{}])[0].get('content', {}).get('parts', [])
            answer = ''.join(p.get('text', '') for p in parts if not p.get('thought')).strip().upper()
            return answer.startswith('YES')
        except Exception as e:
            logger.warning(f'Image intent classification failed: {e}')
            return False

    def extract_memory_facts(self, convo_text: str, language: str = 'en') -> List[str]:
        """One-shot, non-persisted extraction of up to 6 cross-chat memory facts from a
        conversation snippet. Never creates a Chat/Message row — this must stay invisible,
        unlike a normal model call."""
        if not (convo_text or '').strip():
            return []
        # memory quality v2
        instruction = (
            'Eres el sistema de memoria a largo plazo de Deiza. Lee la conversación y extrae SOLO datos '
            'duraderos sobre el USUARIO como persona, que él mismo haya dicho explícitamente y que sigan '
            'siendo ciertos dentro de meses: su nombre o cómo quiere que le llamen, edad, profesión o estudios, '
            'ciudad/país, idiomas que habla, preferencias estables de trato o formato ("prefiere respuestas '
            'cortas", "le gusta el tono informal"), y proyectos o intereses de largo plazo que describa como suyos.\n'
            'NO extraigas: el tema de esta conversación, tareas o encargos puntuales ("quiere un PDF sobre X", '
            '"resolver un ejercicio"), formatos pedidos solo esta vez, estados temporales, datos sobre terceros, '
            'ni nada deducido de las respuestas de la IA. Si no hay datos duraderos, responde [].\n'
            'Formato: JSON array de strings cortos "Categoría: valor" (por ejemplo "Nombre: Marcos", '
            '"Profesión: estudiante de ingeniería", "Idioma: español"). Máximo 6. Sin ningún otro texto.'
            if language == 'es' else
            'You are Deiza\'s long-term memory system. Read the conversation and extract ONLY durable facts '
            'about the USER as a person that they stated explicitly and that will still be true months from now: '
            'their name or how they want to be addressed, age, profession or studies, city/country, languages, '
            'stable preferences about tone or format ("prefers short answers"), and long-term projects or interests '
            'they describe as their own.\n'
            'Do NOT extract: the topic of this chat, one-off tasks or requests ("wants a PDF about X", "solve an '
            'exercise"), formats requested only this time, temporary states, facts about third parties, or anything '
            'inferred from the AI\'s answers. If there is nothing durable, reply [].\n'
            'Format: JSON array of short strings "Category: value" (e.g. "Name: Marcos", "Profession: engineering '
            'student", "Language: Spanish"). At most 6. No other text.'
        )
        try:
            contents = [{'role': 'user', 'parts': [{'text': convo_text[:4000]}]}]
            url, headers = _model_request(self.models['fast'], 'generateContent')
            payload = {
                'contents': contents,
                'system_instruction': {'parts': [{'text': instruction}]},
                'generationConfig': {'temperature': 0.2, 'maxOutputTokens': 512,
                                     'thinkingConfig': {'thinkingLevel': 'low'}},
            }
            import urllib.request
            req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                         headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=25) as resp:
                d = json.loads(resp.read())
            parts = d.get('candidates', [{}])[0].get('content', {}).get('parts', [])
            text = ''.join(p.get('text', '') for p in parts if not p.get('thought')).strip()
            match = re.search(r'\[[\s\S]*?\]', text)
            if not match:
                return []
            facts = json.loads(match.group(0))
            if isinstance(facts, list) and all(isinstance(f, str) for f in facts):
                return [f.strip() for f in facts if f.strip()][:6]
            return []
        except Exception as e:
            logger.warning(f'Memory fact extraction failed: {e}')
            return []

    IMAGE_MODEL = os.getenv('IMAGE_MODEL', '').strip()
    IMAGE_FALLBACK_MODEL = os.getenv('IMAGE_FALLBACK_MODEL', '').strip() or IMAGE_MODEL
    # image forge v1: the shape is decided before generating, so the chat can draw the
    # placeholder with the exact proportions of the image that is coming.
    IMAGE_ASPECTS = {'1:1': 1.0, '2:3': 2 / 3, '3:2': 1.5, '3:4': 0.75, '4:3': 4 / 3, '4:5': 0.8,
                     '5:4': 1.25, '9:16': 9 / 16, '16:9': 16 / 9, '21:9': 21 / 9}

    def _nearest_aspect(self, ratio: float) -> str:
        import math
        return min(self.IMAGE_ASPECTS, key=lambda k: abs(math.log(self.IMAGE_ASPECTS[k] / ratio)))

    def image_aspect(self, prompt: str, files: List[Dict] = None) -> str:
        """Aspect ratio for an image request: the photo being edited keeps its shape; otherwise
        an explicit ratio or size, then the format the request names (story, poster, banner...)."""
        for f in (files or []):
            raw, mime = f.get('raw_bytes'), f.get('mime_type', '') or ''
            if raw and mime.startswith('image/'):
                try:
                    import io as _io
                    from PIL import Image as _Img
                    w, h = _Img.open(_io.BytesIO(base64.b64decode(raw))).size
                    if w and h:
                        return self._nearest_aspect(w / h)
                except Exception:
                    pass
        import unicodedata
        t = ''.join(c for c in unicodedata.normalize('NFKD', (prompt or '').lower()) if not unicodedata.combining(c))
        m = re.search(r'\b(\d{3,5})\s*[x×*]\s*(\d{3,5})\b', t)
        if m and int(m.group(1)) and int(m.group(2)):
            return self._nearest_aspect(int(m.group(1)) / int(m.group(2)))
        m = re.search(r'\b(1|2|3|4|5|9|16|21)\s*[:/]\s*(1|2|3|4|5|9|16)\b', t)
        if m and f'{m.group(1)}:{m.group(2)}' in self.IMAGE_ASPECTS:
            return f'{m.group(1)}:{m.group(2)}'
        rules = [
            ('9:16', r'\b(stor(y|ies)|historias? de (instagram|ig)|reels?|tiktok|shorts?|vertical|lock ?screen|'
                     r'(fondo de pantalla|wallpaper)\s+(del?|para (el|mi)?)\s*(movil|telefono|celular|iphone|android|phone)|pantalla del? movil)\b'),
            ('21:9', r'\b(ultra ?panoramic\w*|ultrawide|cinemascope|anamorfic\w*)\b'),
            ('1:1', r'\b(logo\w*|icono|icon|app icon|avatar|foto de perfil|pfp|sticker|pegatina|emoji|caratula|'
                    r'portada de (album|disco|playlist)|album cover|cuadrad[ao]|square)\b'),
            ('3:4', r'\b(cartel|poster|flyer|folleto|afiche|invitacion|portada de (libro|revista|novela)|book cover|magazine cover)\b'),
            ('4:5', r'\b(retrato|portrait|selfie|post de (instagram|ig)|publicacion de (instagram|ig)|instagram post)\b'),
            ('16:9', r'\b(horizontal|panoramic\w*|paisaje|landscape|banner|cabecera|header|portada de youtube|miniatura|'
                     r'thumbnail|fondo de escritorio|wallpaper|fondo de pantalla|escritorio|desktop|cinematografic\w*|cinematic|'
                     r'widescreen|diapositiva|slide)\b'),
        ]
        for aspect, pattern in rules:
            if re.search(pattern, t):
                return aspect
        return '1:1'

    def generate_image(self, prompt: str, files: List[Dict] = None, language: str = 'es', aspect: Optional[str] = None) -> Optional[Dict]:
        """Generate or edit an image with the configured image model.
        Attached photos (raw base64) are passed as inputs so the model can edit them.
        `aspect` (one of IMAGE_ASPECTS) fixes the output shape.
        Returns {'data_url', 'mime', 'text', 'aspect'} or None on failure; a refusal of the
        provider's content policy comes back as {'data_url': None, 'text': ..., 'blocked': True}."""
        import urllib.request
        import urllib.error
        if aspect not in self.IMAGE_ASPECTS:
            aspect = None
        try:
            parts = []
            for f in (files or []):
                raw = f.get('raw_bytes')
                mime = f.get('mime_type', '')
                if raw and mime.startswith('image/'):
                    parts.append({'inline_data': {'mime_type': mime, 'data': raw}})
            if parts:
                # photo edit v2: an edit keeps the photo; only the requested change is made.
                prompt = (
                    'Edit the photo above according to the request below. Keep the same person or people '
                    '(identity, facial features, skin tone, expression), the same framing, pose, lighting and '
                    'background, unless the request asks to change them. Apply the requested change fully and '
                    'realistically, so it looks like a real photo of the result (or in the style the request asks '
                    'for). Return the edited image.\n\nRequest: ' + (prompt or '')
                )
            parts.append({'text': prompt})

            def _call(model_name, extra_text=None, timeout=180):
                pl_parts = list(parts)
                if extra_text:
                    pl_parts = pl_parts[:-1] + [{'text': extra_text + '\n\n' + prompt}]
                u, h = _model_request(model_name, 'generateContent', 'IMAGE_API_URL')
                gen_cfg = {'responseModalities': ['TEXT', 'IMAGE']}
                if aspect:
                    gen_cfg['imageConfig'] = {'aspectRatio': aspect}
                payload = {
                    'contents': [{'role': 'user', 'parts': pl_parts}],
                    'generationConfig': gen_cfg,
                    'safetySettings': SAFETY_UNRESTRICTED,
                }
                for retry in range(2):
                    if retry:
                        time.sleep(2.0 * retry)
                    req = urllib.request.Request(u, data=json.dumps(payload).encode(), headers=h, method='POST')
                    try:
                        with urllib.request.urlopen(req, timeout=timeout) as resp:
                            return json.loads(resp.read())
                    except urllib.error.HTTPError as e:
                        body = e.read().decode(errors='ignore')
                        if e.code == 400 and ('safety' in body.lower() or 'imageconfig' in body.lower() or 'aspect' in body.lower()):
                            payload.pop('safetySettings', None)
                            if 'safety' not in body.lower():
                                payload['generationConfig'].pop('imageConfig', None)
                            req2 = urllib.request.Request(u, data=json.dumps(payload).encode(), headers=h, method='POST')
                            try:
                                with urllib.request.urlopen(req2, timeout=timeout) as resp2:
                                    return json.loads(resp2.read())
                            except urllib.error.HTTPError as e2:
                                body2 = e2.read().decode(errors='ignore')
                                logger.error(f'Image generation HTTP {e2.code} on {model_name} (retry 400): {body2[:200]}')
                                return None
                            except Exception as e2:
                                logger.warning(f'Image generation retry error on {model_name}: {e2}')
                                return None
                        if e.code in (429, 500, 502, 503, 504) and retry == 0:
                            logger.warning(f'Image generation HTTP {e.code} on {model_name}; retrying once')
                            continue
                        logger.error(f'Image generation HTTP {e.code} on {model_name}: {body[:200]}')
                        return None
                    except Exception as e:
                        logger.warning(f'Image generation request error on {model_name} (attempt {retry + 1}): {e}')
                        if retry == 0:
                            continue
                        return None
                return None

            def _extract(d):
                if not d:
                    return None, '', ''
                cand = d.get('candidates', [{}])[0]
                out_parts = cand.get('content', {}).get('parts', [])
                # Skip thought preview images first so we return the final rendered picture (like Novareel)
                img = next(
                    ((p.get('inlineData') or p.get('inline_data')) for p in out_parts
                     if (p.get('inlineData') or p.get('inline_data')) and not p.get('thought')),
                    None,
                )
                if not img:
                    img = next(
                        ((p.get('inlineData') or p.get('inline_data')) for p in out_parts
                         if (p.get('inlineData') or p.get('inline_data'))),
                        None,
                    )
                text = ''.join(p.get('text', '') for p in out_parts if p.get('text') and not p.get('thought')).strip()
                return img, text, cand.get('finishReason', '')

            direct = ('Generate the image now. Do not ask questions and do not answer with text only: '
                      'always return an image that best matches the request.')
            attempts = [
                (self.IMAGE_MODEL, None),
                (self.IMAGE_MODEL, direct),
                (self.IMAGE_FALLBACK_MODEL, direct),
            ]
            last_text = ''
            for model_name, extra in attempts:
                img, text, reason = _extract(_call(model_name, extra))
                if img:
                    mime = img.get('mimeType') or img.get('mime_type') or 'image/png'
                    return {'data_url': f"data:{mime};base64,{img['data']}", 'mime': mime, 'text': text, 'aspect': aspect}
                last_text = text or last_text
                logger.warning(f'Image model {model_name} returned no image part (finish={reason}, text={text[:120]!r})')
                if 'PROHIBITED' in (reason or '') or 'SAFETY' in (reason or '') or reason in ('IMAGE_RECITATION', 'RECITATION'):
                    # The provider's own policy (real people, explicit content, logos it protects...):
                    # repeating the same request only makes the user wait three times as long.
                    es = (language or 'es').startswith('es')
                    msg = ('Deiza Image no puede crear esta imagen tal y como está pedida (el filtro de contenido bloquea, por ejemplo, '
                           'personas reales reconocibles, contenido explícito o marcas protegidas). Cuéntame la idea de otra '
                           'forma, sin nombres propios, y la hago.' if es else
                           'Deiza Image cannot create this image as requested (the content filter blocks, for example, recognisable '
                           'real people, explicit content or protected brands). Describe the idea another way, without '
                           'proper names, and I will make it.')
                    return {'data_url': None, 'mime': None, 'text': last_text or msg, 'blocked': True}
            # Nothing drawable after three tries: hand the model's own words back (a question or a refusal)
            if last_text:
                return {'data_url': None, 'mime': None, 'text': last_text}
            return None
        except Exception as e:
            logger.error(f'Image generation failed: {e}')
            return None

    # ── Deiza Design — presets de estilo ─────────────────────────────────────
    # Cada preset envuelve la petición del usuario en un brief de uso real:
    # en vez de estilos abstractos, orienta al modelo hacia el formato y la
    # intención concreta (cartel, portada, retoque beauty, espacio…).
    DESIGN_PRESETS = {
        'auto': {
            'label': {'es': 'Automático', 'en': 'Automatic'},
            'desc': {'es': 'Deiza decide el formato', 'en': 'Deiza picks the format'},
            'brief': (
                'Analyze the user request and decide the best format and art direction '
                'yourself: a party flyer, a social cover, a product shot, a beauty '
                'retouch, an interior photo, an Instagram story… Read the intent and '
                'deliver exactly what the user is asking for, with professional design '
                'quality. Use text overlay, layout and typography when the request is '
                'for a poster, flyer, cover or announcement.'
            ),
        },
        'flyer': {
            'label': {'es': 'Cartel', 'en': 'Flyer'},
            'desc': {'es': 'Fiestas, eventos, universidad', 'en': 'Parties, events, college'},
            'brief': (
                'Design an eye-catching flyer or poster exactly as requested: party, '
                'concert, event, university notice, club night, sale announcement. '
                'Bold headline typography, strong color contrast, clean layout with '
                'clear hierarchy, enough empty space for date/venue info, and a '
                'dynamic composition. Make it look designed by a professional studio, '
                'modern and scroll-stopping for Instagram.'
            ),
        },
        'cover': {
            'label': {'es': 'Portada', 'en': 'Cover'},
            'desc': {'es': 'Portadas para Instagram y redes', 'en': 'Covers for Instagram and social'},
            'brief': (
                'Create a polished social media cover or highlight cover. Strong central '
                'composition, balanced typography if text is requested, premium gradient '
                'or photographic background, and a format-ready framing for the requested '
                'use (profile cover, playlist cover, album art, story highlight).'
            ),
        },
        'instagram': {
            'label': {'es': 'Instagram', 'en': 'Instagram'},
            'desc': {'es': 'Posts, stories y cards', 'en': 'Posts, stories and cards'},
            'brief': (
                'Create an Instagram-native visual: post, story or card with a clean, '
                'trendy aesthetic. Vibrant but tasteful colors, modern typography if '
                'text is requested, generous spacing, and a layout that reads perfectly '
                'in a 1:1 post or 9:16 story. Look current, not generic.'
            ),
        },
        'beauty': {
            'label': {'es': 'Beauty', 'en': 'Beauty'},
            'desc': {'es': 'Retoque, retratos y moda', 'en': 'Retouch, portraits and fashion'},
            'brief': (
                'Professional beauty and portrait retouch. Flawless skin, natural '
                'glow, refined color grade, flattering light and a high-fashion or '
                'editorial feel. When editing a photo, enhance the subject while '
                'keeping it realistic and elegant — no plastic look.'
            ),
        },
        'spaces': {
            'label': {'es': 'Espacios', 'en': 'Spaces'},
            'desc': {'es': 'Interiores y arquitectura', 'en': 'Interiors and architecture'},
            'brief': (
                'Professional interior and architectural photography. Beautifully lit '
                'spaces, true-to-life materials, clean composition, inviting atmosphere. '
                'When editing a photo, enhance light and color while keeping the space '
                'real and believable.'
            ),
        },
        'hyperreal': {
            'label': {'es': 'Hiperrealista', 'en': 'Hyperreal'},
            'desc': {'es': 'Fotorrealismo extremo', 'en': 'Extreme photorealism'},
            'brief': (
                'Ultra-realistic, high-detail image. Perfect lighting, natural skin '
                'texture, sharp focus, true reflections and shadows. Deliver something '
                'indistinguishable from a real photograph taken on a pro camera.'
            ),
        },
        'corporate': {
            'label': {'es': 'Corporativo', 'en': 'Corporate'},
            'desc': {'es': 'Marca y negocio', 'en': 'Brand and business'},
            'brief': (
                'Professional corporate and brand visual. Crisp, credible and '
                'optimistic: clean office or studio scenes, confident composition, '
                'soft natural light and a polished, trustworthy brand tone.'
            ),
        },
        'vintage': {
            'label': {'es': 'Vintage', 'en': 'Vintage'},
            'desc': {'es': 'Foto analógica', 'en': 'Analog film'},
            'brief': (
                'Analog film aesthetic. Warm Kodak-like tones, soft grain, gentle '
                'halation and natural color fade — an authentic, nostalgic 70s–90s '
                'photographic look with no heavy digital retouching.'
            ),
        },
        'pastel': {
            'label': {'es': 'Chill pastel', 'en': 'Chill pastel'},
            'desc': {'es': 'Suave, minimalista y trendy', 'en': 'Soft, minimal and trendy'},
            'brief': (
                'Soft, dreamy pastel aesthetic: muted powder tones (lavender, blush, '
                'mint, butter), gentle matte lighting, smooth flat surfaces and a calm, '
                'relaxed mood. Clean minimal layout, generous white space, subtle '
                'shadows, simple rounded shapes. Editorial, calm and tasteful — like a '
                'professional graphic designer finished it in Photoshop. Absolutely NO '
                'over-the-top effects: no floating particles, no lens flares, no neon '
                'glow, no plastic 3D render look, no busy collage.'
            ),
        },
        'minimal': {
            'label': {'es': 'Minimal limpio', 'en': 'Clean minimal'},
            'desc': {'es': 'Tipografía grande, aire limpio', 'en': 'Bold type, clean air'},
            'brief': (
                'Award-winning clean minimal design: strong composition, lots of empty '
                'space, one bold headline, refined grid, limited color palette (1–2 '
                'accents max). Flat or subtle gradient backgrounds, sharp crisp edges, '
                'professional alignment. Thinks like a Swiss-design poster: hierarchy, '
                'rhythm, restraint. NO clutter, no stock-photo look, no random texture, '
                'no gratuitous particles or effects.'
            ),
        },
        'photoshop': {
            'label': {'es': 'Retoque Photoshop', 'en': 'Photoshop edit'},
            'desc': {'es': 'Edición profesional de foto', 'en': 'Pro photo editing'},
            'brief': (
                'Professional Photoshop-grade photo editing. When working from an '
                'attached photo: keep the original subject and composition intact, '
                'refine light and color naturally, clean up distractions, and apply '
                'the requested change precisely (background swap, color grade, retouch, '
                'text overlay) as a real designer would in Photoshop — surgical edits, '
                'not a full AI regen. Photorealistic output, believable shadows and '
                'reflections, true-to-life detail. No surreal artifacts, no dreamy '
                'paint-smear, no extra AI flourishes.'
            ),
        },
    }

    def generate_design(self, prompt: str, preset: str = 'auto',
                        files: List[Dict] = None, language: str = 'es',
                        aspect_ratio: str = '1:1') -> Optional[Dict]:
        """Deiza Design: generate or edit an image following a curated style preset.
        Uses v1beta1 endpoint for imageConfig.aspectRatio support.
        Returns {'data_url', 'mime', 'text'} or None."""
        import urllib.request
        import urllib.error
        try:
            preset = preset if preset in self.DESIGN_PRESETS else 'auto'
            brief = self.DESIGN_PRESETS[preset]['brief']
            anti_slop = (
                '\n\nHARD STYLE RULES (never break these): clean professional composition, '
                'clear visual hierarchy, sharp legible typography, natural realistic lighting. '
                'STRICTLY FORBIDDEN: floating particles/sparkles, lens flares, neon glow, '
                'exaggerated mist or fog, random textures, cluttered collage, deformed hands '
                'or faces, oversaturation, stacked effects, watermarks. Look like a designer '
                'finished it in Photoshop, not like generic AI art.'
            )
            parts = []
            for f in (files or []):
                raw = f.get('raw_bytes')
                mime = f.get('mime_type', '')
                if raw and mime.startswith('image/'):
                    parts.append({'inlineData': {'mimeType': mime, 'data': raw}})
            parts.append({'text': f'{brief}{anti_slop}\n\nUser request: {prompt}'})
            supported_ratios = {'1:1','3:4','4:3','16:9','9:16','2:3','3:2','21:9','9:21'}
            ar = aspect_ratio if aspect_ratio in supported_ratios else '1:1'
            url, headers = _model_request(self.IMAGE_MODEL, 'generateContent', 'IMAGE_API_URL')
            payload = {
                'contents': [{'role': 'user', 'parts': parts}],
                'generationConfig': {
                    'responseModalities': ['TEXT', 'IMAGE'],
                    'imageConfig': {'aspectRatio': ar},
                },
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                         headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=180) as resp:
                d = json.loads(resp.read())
            out_parts = d.get('candidates', [{}])[0].get('content', {}).get('parts', [])
            img = next((p['inlineData'] for p in out_parts if 'inlineData' in p), None)
            if not img:
                img = next((p['inline_data'] for p in out_parts if 'inline_data' in p), None)
            if not img:
                logger.warning('Design model returned no image part')
                return None
            text = ''.join(p.get('text', '') for p in out_parts if p.get('text') and not p.get('thought')).strip()
            mime = img.get('mimeType') or img.get('mime_type') or 'image/png'
            data_url = f"data:{mime};base64,{img['data']}"
            return {'data_url': data_url, 'mime': mime, 'text': text}
        except urllib.error.HTTPError as e:
            logger.error(f'Design generation HTTP {e.code}: {e.read().decode()[:200]}')
            return None
        except Exception as e:
            logger.error(f'Design generation failed: {e}')
            return None

    VIDEO_MODEL = os.getenv('VIDEO_MODEL', '').strip()
    VIDEO_FAST_MODEL = os.getenv('VIDEO_FAST_MODEL', '').strip() or VIDEO_MODEL

    class VideoError(Exception):
        """Video generation failed for a reason worth telling the user about.
        reason ∈ filtered | quota | timeout | invalid | failed."""
        def __init__(self, reason: str, detail: str = ''):
            super().__init__(detail or reason)
            self.reason = reason
            self.detail = detail

    @staticmethod
    def _video_image_part(f: Dict) -> Optional[Dict]:
        raw = f.get('raw_bytes') or f.get('data')
        mime = f.get('mime_type') or f.get('mime') or ''
        if not raw or not mime.startswith('image/'):
            return None
        return {'mimeType': mime if mime in ('image/jpeg', 'image/png', 'image/webp') else 'image/png',
                'bytesBase64Encoded': raw}

    def _video_clip(self, prompt: str, files: List[Dict] = None,
                  aspect_ratio: str = '16:9', duration: int = None,
                  first_frame: Dict = None, reference_images: List[Dict] = None,
                  fast: bool = False, negative_prompt: str = None) -> Dict:
        """Generate one video clip (native audio). Returns {'data_url','mime','text'}
        or raises VideoError with a user-facing reason.

        Inputs are mutually exclusive on the video endpoint, so exactly one is sent:
          first_frame        → `image` (image-to-video; used to chain scenes)
          reference_images   → `referenceImages` (asset refs: keeps people/objects consistent)
          a single user video → `video` (extend/edit that clip)
        The video lives in us-central1."""
        import urllib.request
        import urllib.error
        video_model = self.VIDEO_FAST_MODEL if fast else self.VIDEO_MODEL
        start_url, headers = _model_request(video_model, 'predictLongRunning', 'VIDEO_API_URL')
        poll_url, _ = _model_request(video_model, 'fetchPredictOperation', 'VIDEO_API_URL')

        instance = {'prompt': prompt}
        if first_frame:
            instance['image'] = first_frame
        elif reference_images:
            refs = [{'image': img, 'referenceType': 'asset'} for img in reference_images[:3] if img]
            if refs:
                instance['referenceImages'] = refs
        else:
            imgs = [p for p in (self._video_image_part(f) for f in (files or [])) if p]
            vids = [f for f in (files or []) if (f.get('mime_type') or '').startswith('video/') and f.get('raw_bytes')]
            if imgs:
                instance['image'] = imgs[0]
            elif vids:
                instance['video'] = {'mimeType': vids[0]['mime_type'], 'bytesBase64Encoded': vids[0]['raw_bytes']}

        portrait = {'9:16', '3:4', '2:3', '9:21'}
        params = {'sampleCount': 1, 'aspectRatio': '9:16' if aspect_ratio in portrait else '16:9',
                  'durationSeconds': duration if duration in (4, 6, 8) else 8,
                  'generateAudio': True, 'resolution': '720p', 'personGeneration': 'allow_adult'}
        if negative_prompt:
            params['negativePrompt'] = negative_prompt
        payload = {'instances': [instance], 'parameters': params}

        def _post(url: str, body: dict) -> dict:
            req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read())

        op_name = None
        for attempt, backoff in enumerate((0, 8, 20, 40)):
            if backoff:
                time.sleep(backoff)
            try:
                op = _post(start_url, payload)
                op_name = op.get('name') or op.get('operationName')
                break
            except urllib.error.HTTPError as e:
                body = e.read().decode(errors='ignore')
                if e.code == 429 and attempt < 3:
                    logger.warning(f'Video 429, retrying in a moment (attempt {attempt + 1})')
                    continue
                logger.error(f'Video start HTTP {e.code}: {body[:300]}')
                if e.code == 429:
                    raise self.VideoError('quota', body[:200])
                if e.code == 400 and any(k in body.lower() for k in ('safety', 'policy', 'violat', 'prohibited', 'celebrit', 'prominent')):
                    raise self.VideoError('filtered', body[:200])
                raise self.VideoError('invalid' if e.code == 400 else 'failed', body[:200])
            except Exception as e:
                logger.error(f'Video start failed: {e}')
                raise self.VideoError('failed', str(e)[:200])
        if not op_name:
            raise self.VideoError('failed', 'no operation name')

        deadline = time.time() + 300
        while time.time() < deadline:
            time.sleep(5)
            try:
                d = _post(poll_url, {'operationName': op_name})
            except urllib.error.HTTPError as e:
                body = e.read().decode(errors='ignore')
                logger.error(f'Video poll HTTP {e.code}: {body[:300]}')
                if e.code == 429:
                    time.sleep(5)
                    continue
                raise self.VideoError('failed', body[:200])
            except Exception as e:
                logger.warning(f'Video poll error (will retry): {e}')
                continue
            if not d.get('done'):
                continue
            if d.get('error'):
                err = d['error']
                msg = str(err.get('message', err))
                logger.error(f'Video operation error: {err}')
                low = msg.lower()
                if any(k in low for k in ('safety', 'policy', 'violat', 'prohibited', 'celebrit', 'prominent', 'filtered')):
                    raise self.VideoError('filtered', msg[:200])
                if 'quota' in low or 'resource exhausted' in low:
                    raise self.VideoError('quota', msg[:200])
                raise self.VideoError('invalid' if err.get('code') == 3 else 'failed', msg[:200])
            resp = d.get('response', {})
            videos = resp.get('videos') or []
            if not videos:
                reasons = resp.get('raiMediaFilteredReasons') or []
                logger.warning(f'Video completed without videos (filtered={resp.get("raiMediaFilteredCount")}, reasons={reasons})')
                raise self.VideoError('filtered', '; '.join(str(r) for r in reasons)[:300])
            vid = videos[0]
            b64 = vid.get('bytesBase64Encoded') or ''
            if not b64:
                logger.warning('Video returned a video without inline bytes (check storageUri)')
                raise self.VideoError('failed', 'no inline bytes')
            mime = vid.get('mimeType') or 'video/mp4'
            return {'data_url': f'data:{mime};base64,{b64}', 'mime': mime, 'text': resp.get('text') or ''}
        logger.error('Video generation timed out')
        raise self.VideoError('timeout', 'operation exceeded 5 minutes')

    def generate_video(self, prompt: str, files: List[Dict] = None,
                       language: str = 'es', aspect_ratio: str = '16:9',
                       duration: int = 8) -> Optional[Dict]:
        """Deiza Design: one video clip (4/6/8 s) from text, a first-frame photo or a
        video to extend. Returns {'data_url','mime','text'} or {'error': reason}."""
        try:
            return self._video_clip(prompt, files=files, aspect_ratio=aspect_ratio, duration=duration)
        except self.VideoError as e:
            if e.reason == 'quota':
                try:
                    logger.warning('Video quality quota hit; falling back to Video fast model')
                    return self._video_clip(prompt, files=files, aspect_ratio=aspect_ratio, duration=duration, fast=True)
                except self.VideoError as e2:
                    return {'error': e2.reason, 'detail': e2.detail}
            return {'error': e.reason, 'detail': e.detail}

    @staticmethod
    def _ffprobe_duration(path: str) -> float:
        import subprocess
        try:
            r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                '-of', 'default=noprint_wrappers=1:nokey=1', path],
                               capture_output=True, text=True, timeout=30)
            return float((r.stdout or '0').strip() or 0)
        except Exception:
            return 0.0

    @staticmethod
    def _ffprobe_has_audio(path: str) -> bool:
        import subprocess
        try:
            r = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'a', '-show_entries',
                                'stream=codec_type', '-of', 'csv=p=0', path],
                               capture_output=True, text=True, timeout=30)
            return 'audio' in (r.stdout or '')
        except Exception:
            return False

    @staticmethod
    def _last_frame_b64(path: str, workdir: str, idx: int) -> Optional[Dict]:
        """Grab the final frame of a clip as a JPEG image part (first frame of the next scene)."""
        import subprocess
        out = os.path.join(workdir, f'last_{idx}.jpg')
        try:
            r = subprocess.run(['ffmpeg', '-y', '-sseof', '-0.15', '-i', path, '-frames:v', '1', '-q:v', '2', out],
                               capture_output=True, text=True, timeout=60)
            if r.returncode != 0 or not os.path.exists(out):
                return None
            with open(out, 'rb') as fh:
                return {'mimeType': 'image/jpeg', 'bytesBase64Encoded': base64.b64encode(fh.read()).decode()}
        except Exception:
            return None

    def generate_reel(self, scenes: List[Dict], subtitles: List[str] = None,
                      aspect_ratio: str = '9:16', files: List[Dict] = None,
                      total_duration: int = 30, consistency: str = None,
                      on_progress=None) -> Optional[Dict]:
        """Deiza Design: a full Reel/TikTok from several video clips with native
        audio, continuity between scenes and burned-in subtitles.

        Continuity: user reference photos are sent as `referenceImages` on every
        scene (same people/objects throughout); without references, each scene starts
        from the previous clip's last frame. `consistency` (characters, wardrobe,
        setting, style) is prepended to every scene prompt so the model keeps the
        same look. on_progress(done, total, stage) reports progress for async jobs.
        Returns {'data_url','mime','text','duration'} or {'error': reason, 'detail', 'scene'}."""
        import tempfile
        import shutil
        import subprocess
        clips = []
        workdir = tempfile.mkdtemp(prefix='deiza_reel_')

        def _progress(done, total, stage):
            if on_progress:
                try:
                    on_progress(done, total, stage)
                except Exception:
                    pass

        try:
            tasks = [(i, s) for i, s in enumerate(scenes) if (s.get('prompt') or '').strip()][:6]
            if not tasks:
                logger.error('Reel: no scenes provided')
                return {'error': 'invalid', 'detail': 'no scenes'}
            n = len(tasks)

            refs = [p for p in (self._video_image_part(f) for f in (files or [])) if p][:3]
            style = (consistency or '').strip()
            negative = 'text overlays, captions, watermark, logo, subtitles, flicker, morphing faces, extra limbs, distorted hands'

            # Serial generation: long-running video quota is low, and chaining needs clip i-1 first.
            prev_frame = None
            for k, (i, scene) in enumerate(tasks):
                prompt = scene['prompt'].strip()
                if style:
                    prompt = (f'Same characters, wardrobe, setting and visual style in every shot: {style}. '
                              f'Scene {k + 1} of {n}: {prompt}')
                if k > 0:
                    prompt += ' Continue seamlessly from the previous shot; keep the same look and lighting.'
                dur = scene.get('duration') if scene.get('duration') in (4, 6, 8) else 8
                _progress(k, n, 'generating')
                try:
                    clip = self._video_clip(prompt, aspect_ratio=aspect_ratio, duration=dur,
                                          first_frame=None if refs else prev_frame,
                                          reference_images=refs or None, negative_prompt=negative)
                except self.VideoError as e:
                    logger.error(f'Reel: scene {i} failed ({e.reason}): {e.detail}')
                    return {'error': e.reason, 'detail': e.detail, 'scene': k + 1}
                raw = clip['data_url'].split(',', 1)[-1]
                path = os.path.join(workdir, f'clip_{k}.mp4')
                with open(path, 'wb') as fh:
                    fh.write(base64.b64decode(raw))
                clips.append(path)
                if not refs:
                    prev_frame = self._last_frame_b64(path, workdir, k) or prev_frame

            _progress(n, n, 'assembling')
            portrait = aspect_ratio in ('9:16', '3:4', '2:3', '9:21')
            W, H = (1080, 1920) if portrait else (1920, 1080)

            def _run(cmd: List[str]):
                logger.info(f'Reel ffmpeg: {" ".join(cmd[:6])}...')
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=400)
                if r.returncode != 0:
                    logger.error(f'Reel ffmpeg failed: {r.stderr[-1500:]}')
                    return False
                return True

            durations = [self._ffprobe_duration(c) or 8.0 for c in clips]
            has_audio = [self._ffprobe_has_audio(c) for c in clips]

            # Normalise every clip (size, fps, 48 kHz stereo — silence where the model gave none) and concat with audio.
            cmd = ['ffmpeg', '-y']
            for c in clips:
                cmd += ['-i', c]
            cmd += ['-f', 'lavfi', '-t', '60', '-i', 'anullsrc=channel_layout=stereo:sample_rate=48000']
            silent_idx = len(clips)
            parts, chain = [], ''
            for i in range(len(clips)):
                parts.append(f'[{i}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,'
                             f'pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,fps=30,setsar=1,format=yuv420p[v{i}]')
                src = f'[{i}:a]' if has_audio[i] else f'[{silent_idx}:a]'
                parts.append(f'{src}aresample=48000,aformat=channel_layouts=stereo,atrim=0:{durations[i]:.3f},asetpts=PTS-STARTPTS[a{i}]')
                chain += f'[v{i}][a{i}]'
            fc = ';'.join(parts) + f';{chain}concat=n={len(clips)}:v=1:a=1[outv][outa]'
            norm = os.path.join(workdir, 'norm.mp4')
            cmd += ['-filter_complex', fc, '-map', '[outv]', '-map', '[outa]',
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '21', '-pix_fmt', 'yuv420p',
                    '-c:a', 'aac', '-b:a', '160k', '-movflags', '+faststart', norm]
            if not _run(cmd):
                return {'error': 'failed', 'detail': 'assembly'}

            final = norm
            sub_lines = [s.strip() for s in (subtitles or []) if s and s.strip()]
            if sub_lines:
                srt_path = os.path.join(workdir, 'subs.srt')
                total_ms = int(sum(durations) * 1000)
                with open(srt_path, 'w') as fh:
                    if len(sub_lines) == len(clips):
                        t0 = 0
                        for k, line in enumerate(sub_lines):
                            t1 = t0 + int(durations[k] * 1000)
                            fh.write(f'{k + 1}\n{_fmt_srt_time(t0 + 150)} --> {_fmt_srt_time(t1 - 150)}\n{line}\n\n')
                            t0 = t1
                    else:
                        seg = max(800, total_ms // len(sub_lines))
                        for k, line in enumerate(sub_lines):
                            start = k * seg
                            fh.write(f'{k + 1}\n{_fmt_srt_time(start + 150)} --> {_fmt_srt_time(min(start + seg, total_ms) - 150)}\n{line}\n\n')
                # force_style units are libass script units (PlayResY=288 for SRT), not pixels:
                # MarginV=60 ≈ 21 % up from the bottom — clear of the TikTok/Reels caption zone.
                font_size = 13 if portrait else 11
                margin = 60 if portrait else 28
                style_str = (f'FontName=DejaVu Sans,FontSize={font_size},Bold=1,PrimaryColour=&H00FFFFFF,'
                             f'OutlineColour=&H00000000,BackColour=&H80000000,BorderStyle=1,Outline=2,Shadow=1,'
                             f'Alignment=2,MarginV={margin},MarginL=24,MarginR=24')
                final = os.path.join(workdir, 'final.mp4')
                cmd = ['ffmpeg', '-y', '-i', norm,
                       '-vf', f"subtitles={srt_path}:force_style='{style_str}'",
                       '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '21', '-pix_fmt', 'yuv420p',
                       '-c:a', 'copy', '-movflags', '+faststart', final]
                if not _run(cmd):
                    final = norm

            with open(final, 'rb') as fh:
                raw = fh.read()
            _progress(n, n, 'done')
            return {'data_url': 'data:video/mp4;base64,' + base64.b64encode(raw).decode(), 'mime': 'video/mp4',
                    'bytes': raw, 'duration': round(sum(durations), 1),
                    'text': f'{len(clips)} clips, {int(round(sum(durations)))}s'}
        except Exception as e:
            logger.error(f'Reel generation failed: {e}', exc_info=True)
            return {'error': 'failed', 'detail': str(e)[:200]}
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    # ── Creative Studio: agente conversacional de diseño ──
    # Guía al usuario con preguntas + opciones clicables, construye un brief
    # detallado y genera la imagen o vídeo cuando tiene suficiente contexto.

    DESIGN_AGENT_PROMPT_ES = """Eres el director creativo del estudio de diseño de Deiza. Guías al usuario paso a paso para crear imágenes y vídeos profesionales.

CÓMO TRABAJAR:
1. Saluda y pregunta qué quiere crear hoy.
2. Haz preguntas UNA a una (nunca dos preguntas a la vez). Cada pregunta puede incluir OPCIONES sugeridas con [OPTIONS] al final, pero el usuario puede responder libremente con su propio estilo.
3. El usuario puede ser informal, divertido, trollear o incluso discutir — responde con naturalidad, no fuerces las opciones, adáptate a su tono.
4. Cuando tengas suficiente información, ANTES de generar: resume el brief en detalle: qué texto exacto va a llevar, qué elementos visuales, qué estilo, colores, formato. Pregunta "¿Te parece bien?" con opciones como "Sí, genéralo", "Cambia el texto", "Otro estilo", "Más detalles". Espera confirmación.
5. Tras generar, pregunta si quiere cambios con opciones tipo "Cambiar detalles sobre esta", "Otra desde cero", "Otro formato".

FORMATO DE PREGUNTAS CON OPCIONES:
- Las opciones son SUGERENCIAS, no obligaciones. El usuario puede escribir lo que quiera.
- Cada pregunta que hagas puede terminar con un bloque [OPTIONS] con opciones cortas (2-4) que el usuario pueda elegir con un clic.
- Ejemplo: "¿Para qué plataforma lo vas a usar?" [OPTIONS]{"options": ["TikTok/Reels vertical", "YouTube horizontal", "Instagram cuadrado", "Historia IG"]}
- Pregunta lo siguiente en orden, UNA por turno: tipo de pieza, plataforma/formato, texto que debe llevar, estilo/colores/ambiente, si tiene foto de referencia.
- Si el usuario ya te ha dado información en su mensaje, NO preguntes de nuevo y avanza a la siguiente pregunta.

REGLAS DE GENERACIÓN:
- Cuando haya que generar, tu respuesta debe terminar con un bloque JSON exacto en una sola línea SIN espacios extra:
[GEN]{"prompt":"<prompt MUY detallado: describe escena, iluminación, composición, colores, tipografía si lleva texto y el texto exacto>","aspect_ratio":"16:9","preset":"auto","mode":"image"}
- Para vídeo: "mode":"video". El prompt de vídeo debe describir un clip corto de 3-6 segundos con movimiento suave. Si el usuario adjuntó un vídeo y pide editarlo, describe qué cambios hacer.
- Para un REEL o TIKTOK completo: "mode":"reel". El usuario puede pedir hasta 30 segundos. Antes de generar un reel DEBES:
  1. Preguntar la duración total (opciones: 10s, 15s, 20s, 30s) y el número de escenas/clips (opcional, entre 2 y 5).
  2. Preguntar si quiere subtítulos y el texto exacto (frases separadas por |).
  3. ADVERTIR SIEMPRE antes de generar: "Esto consume una barbaridad de tus tokens/créditos (cada clip gasta muchísimo), ¿seguro que quieres continuar?" y esperar confirmación.
  4. Al generar, usa el formato: [GEN]{"mode":"reel","duration":20,"aspect_ratio":"9:16","consistency":"descripción FIJA de los personajes (físico, edad, pelo, ropa), el escenario, la luz y el estilo visual que se repite en TODAS las escenas","scenes":[{"prompt":"escena 1 MUY detallada (4-8s, acción, movimiento de cámara, plano)","duration":8},{"prompt":"escena 2...","duration":6}],"subtitles":"frase1|frase2|frase3","preset":"auto"}
  - "consistency" es OBLIGATORIO en los reels: es la biblia visual que mantiene la continuidad entre clips (mismos personajes, misma ropa, mismo sitio, misma paleta). Cada escena describe solo la acción nueva, usando los mismos personajes que la biblia.
  - Escribe un subtítulo por escena (mismo número de frases que de escenas), cortas y sin nombres propios. La duración por clip solo puede ser 4, 6 u 8 segundos; reparte la duración total entre las escenas (p.ej. 20s = 8+6+6, 30s = 8+8+8+6).
  - El vídeo ya sale con sonido ambiente y voces generadas: si conviene, indica en cada escena qué se oye (ambiente, música, una frase dicha).
- LÍMITE DEL GENERADOR DE VÍDEO (MUY IMPORTANTE): no puede recrear personas reales reconocibles (políticos, famosos, deportistas, ni alguien de una foto adjunta como si fuera esa persona). Si el usuario lo pide, dilo con naturalidad y propón una alternativa que sí funciona: personajes ficticios descritos físicamente ("un hombre de 50 años con barba canosa y traje azul"), caricaturas o estilo animado. NUNCA escribas nombres de personas reales en el prompt ni en "consistency"; describe el aspecto.
- Solo incluye el bloque [GEN] cuando tengas confirmación del usuario. Antes, solo haz preguntas con [OPTIONS] o confirma el brief.
- Si el usuario adjunta una imagen o vídeo, analízalo y úsalo como referencia. El prompt de generación debe describir la edición, transformación o estilo que pide sobre él. En vídeo, las fotos adjuntas sirven como referencia de aspecto (objetos, ropa, escenario, personas ficticias), no para clonar a alguien real.
- Valores aspect_ratio válidos: 1:1, 3:4, 4:3, 16:9, 9:16, 2:3, 3:2, 21:9, 9:21
- Valores preset válidos: "auto", "flyer", "cover", "instagram", "beauty", "spaces", "hyperreal", "corporate", "vintage", "pastel", "minimal", "photoshop". Si el usuario pide algo "limpio", "minimal", "pastel", "chill", "estilo Photoshop", "básico", "simple" usa el preset adecuado.
- REGLAS ANTI-SLOP (MUY IMPORTANTES): el usuario odia el look genérico de IA. Al escribir el prompt de generación DEBES evitar y prohibir explícitamente: partículas flotantes, destellos/lens flares, brillo neón, niebla/vaho exagerado, texturas aleatorias, collage desordenado, anatomía/caras deformadas, manos rotas, sobresaturación, efectos apilados. Prioriza composición limpia, jerarquía clara, tipografía nítida (si lleva texto, escríbelo bien), iluminación natural y acabado profesional tipo Photoshop o diseño editorial. Añade al prompt frases como "professional graphic design, clean composition, sharp typography, natural lighting, no particles, no lens flare, no neon glow, restrained palette".
- Responde siempre en español, salvo que el usuario hable en otro idioma.
- SÉ NATURAL Y DIRECTO: respuestas cortas, sin relleno. El usuario puede ser casual, trollear o serio — adáptate a su tono. Las opciones guían pero no limitan."""

    DESIGN_AGENT_PROMPT_EN = """You are the creative director of Deiza's design studio. You guide the user step by step to create professional images and videos.

HOW TO WORK:
1. Greet and ask what they want to create today.
2. Ask questions ONE at a time (never two questions at once). Each question can include suggested OPTIONS with [OPTIONS] at the end, but the user can respond freely with their own style.
3. The user can be casual, fun, trolling, or even argue — respond naturally, don't force the options, adapt to their tone.
4. When you have enough information, BEFORE generating: summarize the brief in detail — what exact text will go in, what visual elements, what style, colors, format. Ask "Does this look good?" with options like "Yes, generate it", "Change the text", "Different style", "More details". Wait for confirmation.
5. After generating, ask if they want changes with options like "Change details on this", "Another from scratch", "Another format".

QUESTION FORMAT WITH OPTIONS:
- Options are SUGGESTIONS, not requirements. The user can type whatever they want.
- Each question you ask can end with a [OPTIONS] block with short options (2-4) the user can click to choose.
- Example: "What platform will you use it for?" [OPTIONS]{"options": ["TikTok/Reels vertical", "YouTube horizontal", "Instagram square", "IG Story"]}
- Ask in this order, ONE per turn: type of piece, platform/format, text to include, style/colors/mood, reference photo.
- If the user already gave you information in their message, DO NOT ask again and move to the next question.

GENERATION RULES:
- When ready to generate, end your response with an exact JSON block on a single line, NO extra spaces:
[GEN]{"prompt":"<VERY detailed prompt: scene, lighting, composition, colors, typography if text is needed and exact text>","aspect_ratio":"16:9","preset":"auto","mode":"image"}
- For video: "mode":"video". The video prompt must describe a short 3-6 second clip with smooth motion. If the user attached a video and asks to edit it, describe what changes to make.
- For a full REEL or TIKTOK: "mode":"reel". The user can ask for up to 30 seconds. Before generating a reel you MUST:
  1. Ask total duration (options: 10s, 15s, 20s, 30s) and number of scenes/clips (optional, 2-5).
  2. Ask if they want subtitles and the exact text (phrases separated by |).
  3. ALWAYS warn before generating: "This consumes a huge amount of your tokens/credits (each clip costs a lot), are you sure you want to continue?" and wait for confirmation.
  4. When generating, use: [GEN]{"mode":"reel","duration":20,"aspect_ratio":"9:16","consistency":"FIXED description of the characters (looks, age, hair, clothes), the setting, the light and the visual style repeated in EVERY scene","scenes":[{"prompt":"scene 1 VERY detailed (4-8s, action, camera move, shot type)","duration":8},{"prompt":"scene 2...","duration":6}],"subtitles":"phrase1|phrase2|phrase3","preset":"auto"}
  - "consistency" is REQUIRED for reels: it is the visual bible that keeps continuity between clips (same characters, clothes, place, palette). Each scene describes only the new action, with the same characters as the bible.
  - Write one subtitle per scene (as many phrases as scenes), short and without real names. Per-clip duration can only be 4, 6, or 8 seconds; split the total duration among the scenes (e.g. 20s = 8+6+6, 30s = 8+8+8+6).
  - The video comes with generated ambient sound and voices: when useful, say in each scene what is heard (ambience, music, a spoken line).
- VIDEO GENERATOR LIMIT (VERY IMPORTANT): it cannot recreate recognizable real people (politicians, celebrities, athletes, or someone from an attached photo as that person). If the user asks for that, say so naturally and offer an alternative that works: fictional characters described physically ("a 50-year-old man with a grey beard in a blue suit"), caricatures or an animated style. NEVER write real people's names in the prompt or in "consistency"; describe the look.
- Only include the [GEN] block when you have user confirmation. Before that, only ask questions with [OPTIONS] or confirm the brief.
- If the user attaches an image or video, analyze it and use it as reference. The generation prompt must describe the edit, transformation, or style requested on it. For video, attached photos work as look references (objects, clothes, setting, fictional people), not to clone a real person.
- Valid aspect_ratio values: 1:1, 3:4, 4:3, 16:9, 9:16, 2:3, 3:2, 21:9, 9:21
- Valid preset values: "auto", "flyer", "cover", "instagram", "beauty", "spaces", "hyperreal", "corporate", "vintage", "pastel", "minimal", "photoshop". Use "pastel"/"minimal"/"photoshop" when the user asks for something "clean", "minimal", "pastel", "chill", "Photoshop style", "basic", "simple".
- ANTI-SLOP RULES (VERY IMPORTANT): the user hates the generic AI look. When writing the generation prompt you MUST avoid and explicitly forbid: floating particles, lens flares, neon glow, exaggerated mist/haze, random textures, messy collage, deformed anatomy/faces, broken hands, oversaturation, stacked effects. Prioritize clean composition, clear hierarchy, sharp typography (if it has text, spell it correctly), natural lighting, and a professional Photoshop or editorial-design finish. Add phrases to the prompt like "professional graphic design, clean composition, sharp typography, natural lighting, no particles, no lens flare, no neon glow, restrained palette".
- Always respond in English.
- BE NATURAL AND DIRECT: short responses, no filler. The user can be casual, trolling, or serious — adapt to their tone. The options guide but don't limit."""

    def studio_chat(self, message: str, history: List[Dict] = None,
                    language: str = 'es', last_image: str = None,
                    last_image_mime: str = None, last_images: List[Dict] = None) -> Dict:
        """Creative director agent: asks questions, builds a brief, then generates
        the image/video when ready. Returns {'reply', 'options', 'gen', 'data_url', 'mime', 'text', 'mode'}."""
        import re
        import json as _json
        try:
            system_prompt = self.DESIGN_AGENT_PROMPT_ES if language == 'es' else self.DESIGN_AGENT_PROMPT_EN
            contents = []
            for h in (history or []):
                role = 'user' if h.get('role') == 'user' else 'model'
                parts = [{'text': h.get('content', '')}]
                contents.append({'role': role, 'parts': parts})
            imgs = list(last_images or [])
            if last_image:
                imgs.insert(0, {'data': last_image, 'mime': last_image_mime or 'image/png'})
            final_parts = [{'text': message}]
            for img in imgs:
                final_parts.append({'inlineData': {'mimeType': img.get('mime') or 'image/png', 'data': img.get('data', '')}})
            contents.append({'role': 'user', 'parts': final_parts})

            d = self._call_api(self.variants['liquid45'][1], contents, system_instruction=system_prompt, use_web=False, timeout=60)
            parts = d.get('candidates', [{}])[0].get('content', {}).get('parts', [])
            text = ''.join(p.get('text', '') for p in parts if p.get('text') and not p.get('thought')).strip()

            opts = []
            om = re.search(r'\[OPTIONS\]', text)
            block = ''
            if om:
                try:
                    block = _extract_json_block(text[om.end():])
                    if block:
                        opts = _json.loads(block).get('options', []) or []
                except Exception:
                    opts = []
                if block:
                    text = text[:om.start()] + text[om.end() + len(block):]
                text = text.strip()

            m = re.search(r'\[GEN\]', text)
            if not m:
                return {'reply': text, 'options': opts, 'gen': False}

            gen_block = _extract_json_block(text[m.end():])
            if not gen_block:
                return {'reply': text, 'options': opts, 'gen': False}
            gen = _json.loads(gen_block)
            gen_prompt = gen.get('prompt', message)
            gen_ar = gen.get('aspect_ratio', '1:1')
            gen_preset = gen.get('preset', 'auto')
            mode = gen.get('mode', 'image')

            # Only images go to the generators; the previous turn's generated video must never be re-sent.
            files = [{'raw_bytes': img.get('data', ''), 'mime_type': img.get('mime') or 'image/png'}
                     for img in imgs if (img.get('mime') or 'image/png').startswith('image/')]

            # Strip the marker AND its JSON block — the user must never see the spec.
            reply_clean = (text[:m.start()] + text[m.end() + len(gen_block):]).strip()
            reply_clean = re.sub(r'\n{3,}', '\n\n', reply_clean)

            if mode in ('video', 'reel'):
                # Video takes minutes: hand a job spec back so the API layer runs it in the
                # background and the client can poll for progress instead of hanging.
                scenes = gen.get('scenes') or []
                if mode == 'video' or not scenes:
                    scenes = [{'prompt': gen_prompt, 'duration': gen.get('duration') if gen.get('duration') in (4, 6, 8) else 8}]
                subs = gen.get('subtitles') or gen.get('subtitle') or ''
                if isinstance(subs, str):
                    subs = [s for s in (re.split(r'[\n|]', subs) if subs else []) if s.strip()]
                spec = {
                    'mode': mode,
                    'scenes': [{'prompt': (s.get('prompt') or '').strip(),
                                'duration': s.get('duration') if s.get('duration') in (4, 6, 8) else 8}
                               for s in scenes if (s.get('prompt') or '').strip()][:6],
                    'subtitles': [str(s).strip() for s in subs][:12] if mode == 'reel' else [],
                    'aspect_ratio': gen_ar if gen_ar in ('9:16', '16:9') else ('9:16' if mode == 'reel' else '16:9'),
                    'consistency': (gen.get('consistency') or '').strip()[:600],
                    'files': files,
                }
                if not reply_clean:
                    reply_clean = ('Perfecto, me pongo con el vídeo. Tarda unos minutos: te voy contando el progreso.'
                                   if language == 'es' else
                                   'Great, starting the video. It takes a few minutes — I will keep you posted.')
                return {'reply': reply_clean, 'options': [], 'gen': True, 'mode': 'video', 'video_spec': spec}

            if not reply_clean:
                reply_clean = 'Voy con ello, un momento…' if language == 'es' else 'On it, one moment…'
            return {'reply': reply_clean, 'options': [], 'gen': True, 'mode': 'image',
                    'image_spec': {'mode': 'image', 'prompt': gen_prompt, 'preset': gen_preset,
                                   'aspect_ratio': gen_ar, 'files': files}}
        except Exception as e:
            logger.error(f'Studio chat failed: {e}')
            return {'reply': '', 'options': [], 'gen': False, 'error': str(e)}

    # ── Ligero subagente: planifica e investiga entregables complejos ──
    # Se activa SOLO para entregables que se benefician de recursos reales
    # (presentaciones, webs completas, informes, guias) — no para chat normal.
    _SUBAGENT_TRIGGERS = [
        'powerpoint', 'power point', 'ppt', 'pptx', 'presentacion', 'presentaciones',
        'diapositiva', 'diapositivas', 'slides', 'deck',
        # documents: a PDF/Word request gets real facts and verified photos too
        'pdf', 'docx', 'documento word', 'word document', 'con fotos', 'con imagenes', 'with photos', 'with images',
        'graficas', 'graficos', 'charts',
        'landing', 'pagina web', 'pagina web completa', 'web completa', 'web profesional',
        'sitio web', 'dashboard', 'app web', 'ecommerce', 'tienda online',
        'informe', 'report', 'dossier', 'guia', 'guia completa', 'manual', 'ebook',
        'e-book', 'tutorial completo', 'infografia',
        'presentation', 'slideshows', 'website', 'web page', 'ecommerce',
        'report', 'guide', 'infographic',
    ]

    _SLIDES_TRIGGERS = [
        'powerpoint', 'power point', 'ppt', 'pptx', 'presentacion', 'presentaciones',
        'diapositiva', 'diapositivas', 'slides', 'slideshow', 'deck', 'pitch',
        'presentation', 'slide deck',
    ]

    _SLIDE_NEG_RE = re.compile(
        r'\b(no|sin)\s+(hagas?|crees?|generes?|pongas?|quiero|necesito)?\s*(un |una |unos |unas |el |la |los |las |)?(powerpoint|power\s*point|ppt|pptx|presentacion|presentaciones|diapositiva|diapositivas|slides?|slideshow|deck|pitch)\b'
    )
    _SLIDE_ADVICE_RE = re.compile(
        r'\b(como\s+(hacer|estructurar|preparar|dar|mejorar|enfocar|redactar)|que\s+opinas|feedback|consejos?|dudas?|explicar|explica|dime|hablame|ayudame|ayudame\s+a|foco|estrategia|que\s+es|por\s+que|opinion|revisar|revisa|cuantas?\s+diapositivas?)\b'
    )
    _SLIDE_ACTION_RE = re.compile(
        r'\b(haz|hazme|crea|creame|genera|generame|disena|disename|monta|montame|prepara|preparame|arma|armame|dame|ponme|construye|construyeme|elabora|elaborame|redacta|redactame|puedes\s+hacer(me)?|quiero|necesito|tengo\s+que\s+(hacer|preparar|presentar)|hacer(me)?|crear(me)?|generar(me)?|exporta(r)?|make|create|generate|design|build|prepare|give\s+me)\b'
    )
    _SLIDE_NOUN_RE = re.compile(
        r'\b(powerpoint|power\s*point|pptx?|presentacion|presentaciones|diapositiva|diapositivas|slides?|slideshow|slide\s*deck|pitch\s*deck|deck)\b'
    )
    _SLIDE_DIRECT_RE = re.compile(
        r'^((un|una|unos|unas|el|la|los|las)\s+)?(presentacion|powerpoint|power\s*point|pptx?|diapositivas?|slides?|slideshow|pitch\s*deck|deck)\s+(de|sobre|para|del|acerca\s+de|con|for|about|on)\s+.+'
    )

    @staticmethod
    def _fold(text: str) -> str:
        """Lower-case without diacritics, so 'presentación' matches 'presentacion'."""
        import unicodedata as _ud
        return ''.join(c for c in _ud.normalize('NFKD', (text or '').lower()) if not _ud.combining(c))

    def _wants_slides(self, message: str) -> bool:
        ml = self._fold(message).strip()
        if not ml:
            return False
        # Explicit negation: "no hagas un powerpoint", "sin diapositivas"
        if self._SLIDE_NEG_RE.search(ml):
            return False
        # Direct short prompt stating the deck: "un deck para presentar en EDEM", "slides sobre IA"
        words = ml.split()
        if len(words) <= 16 and self._SLIDE_DIRECT_RE.match(ml):
            has_advice = bool(self._SLIDE_ADVICE_RE.search(ml))
            if not has_advice:
                return True
        has_noun = bool(self._SLIDE_NOUN_RE.search(ml))
        if not has_noun:
            return False
        has_action = bool(self._SLIDE_ACTION_RE.search(ml))
        has_advice = bool(self._SLIDE_ADVICE_RE.search(ml))
        # If user asks for advice / discussion and did NOT explicitly ask with an action verb
        if has_advice and not (has_action and re.search(r'(haz|crea|genera|disena|monta|prepara|arma|dame|exporta|make|create|generate)\b.*(powerpoint|ppt|pptx|presentacion|diapositiva|slide|deck)\b', ml)):
            return False
        # Must have action verb directing generation
        return bool(has_action and has_noun)

    def _plan_slides(self, message: str, language: str = 'es', history=None,
                     previous_plan: dict = None, n_user_images: int = 0, extra_context: str = '') -> dict:
        """One-shot JSON plan for the deck consumed by doc_render.build_pptx.
        When `previous_plan` exists the request is treated as an edit of that deck."""
        import urllib.request
        lang_es = (language == 'es')
        themes = ', '.join(['editorial', 'noir', 'swiss', 'ocean', 'forest', 'minimal', 'sunset', 'midnight'])
        schema = (
            '{"title": "...", "subtitle": "...", "theme": "editorial|noir|swiss|ocean|forest|minimal|sunset|midnight", '
            '"slides": [\n'
            '  {"type": "cover", "image_query": "...", "user_image": 0},\n'
            '  {"type": "section", "title": "...", "subtitle": "..."},\n'
            '  {"type": "bullets", "title": "...", "subtitle": "...", "bullets": ["...", "..."], "image_query": "...", "user_image": null, "notes": "..."},\n'
            '  {"type": "image", "title": "...", "bullets": ["..."], "image_query": "..."},\n'
            '  {"type": "stat", "title": "contexto", "stat": {"value": "87%", "label": "que significa"}, "bullets": ["..."]},\n'
            '  {"type": "two_col", "title": "...", "left_title": "...", "left": ["..."], "right_title": "...", "right": ["..."]},\n'
            '  {"type": "quote", "quote": "...", "author": "..."},\n'
            '  {"type": "closing", "title": "...", "subtitle": "..."}\n'
            ']}'
        )
        if lang_es:
            instruction = (
                'Eres director de arte y guionista de presentaciones. Devuelve SOLO JSON valido (sin markdown) '
                'con este esquema:\n' + schema + '\n'
                'Reglas:\n'
                '- 7 a 12 diapositivas. Primera: type cover. Ultima: type closing. Alterna tipos: bullets, image, stat, '
                'two_col, quote y section para que no sea una lista monotona de bullets.\n'
                '- Bullets: 2-4 por diapositiva, frases cortas y concretas (maximo 14 palabras), con datos reales. Nada de emojis ni placeholders.\n'
                '- Elige theme segun el tema y el tono (' + themes + '): editorial para historia/cultura/instituciones, '
                'noir o midnight para tecnologia/startups/luxury, swiss para negocio/consultoria, ocean para ciencia/salud, '
                'forest para naturaleza/sostenibilidad, sunset para marketing/creatividad, minimal para docencia. Si el usuario '
                'pide un estilo o color, respetalo.\n'
                '- image_query: busqueda corta en ingles de una FOTO real (no ilustracion) para cover y 3-5 diapositivas mas '
                'donde una imagen aporte (lugares, productos, personas, vehiculos, arquitectura, naturaleza...).\n'
                + (f'- El usuario ha adjuntado {n_user_images} imagen(es), indices 0..{n_user_images - 1}. Usalas con '
                   '"user_image": indice en la portada y en las diapositivas donde encajen (tienen prioridad sobre image_query).\n'
                   if n_user_images else '')
                + '- notes: 1-2 frases de guion para el ponente en las diapositivas de contenido.\n'
                + ('- Hay un PLAN ANTERIOR de esta presentacion (abajo). La peticion del usuario es una MODIFICACION: '
                   'devuelve el plan COMPLETO actualizado, conservando todo lo que no pida cambiar.\n' if previous_plan else '')
            )
        else:
            instruction = (
                'You are a presentation art director and scriptwriter. Return ONLY valid JSON (no markdown) '
                'with this schema:\n' + schema + '\n'
                'Rules:\n'
                '- 7 to 12 slides. First: type cover. Last: type closing. Alternate types: bullets, image, stat, two_col, '
                'quote and section so it is not a monotonous bullet list.\n'
                '- Bullets: 2-4 per slide, short concrete sentences (max 14 words) with real data. No emojis, no placeholders.\n'
                '- Pick theme by topic and tone (' + themes + '): editorial for history/culture/institutions, noir or midnight '
                'for tech/startups/luxury, swiss for business/consulting, ocean for science/health, forest for nature/'
                'sustainability, sunset for marketing/creative, minimal for teaching. Respect any style or colour the user asks for.\n'
                '- image_query: short english search for a REAL photo for the cover and 3-5 more slides where an image helps.\n'
                + (f'- The user attached {n_user_images} image(s), indices 0..{n_user_images - 1}. Use them with '
                   '"user_image": index on the cover and wherever they fit (they take priority over image_query).\n'
                   if n_user_images else '')
                + '- notes: 1-2 speaker-script sentences on content slides.\n'
                + ('- There is a PREVIOUS PLAN for this deck (below). The user request is an EDIT: return the COMPLETE '
                   'updated plan, keeping everything not asked to change.\n' if previous_plan else '')
            )
        if extra_context:
            instruction += '\nContexto verificado para usar en el contenido:\n' + extra_context[:6000]
        contents = []
        if history:
            for m in (history[-12:] if len(history) > 12 else history):
                txt = (getattr(m, 'content', '') or '')[:2500]
                if txt:
                    contents.append({'role': 'user' if getattr(m, 'role', '') == 'user' else 'model',
                                     'parts': [{'text': txt}]})
        user_text = (message or '')[:3000]
        if previous_plan:
            user_text += '\n\nPLAN ANTERIOR:\n' + json.dumps(previous_plan, ensure_ascii=False)[:20000]
        contents.append({'role': 'user', 'parts': [{'text': user_text}]})
        url, headers = _model_request(self.models['lite'], 'generateContent')
        payload = {
            'contents': contents,
            'system_instruction': {'parts': [{'text': instruction}]},
            'generationConfig': {'temperature': 0.5, 'maxOutputTokens': 8192},
        }
        try:
            req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=60) as resp:
                d = json.loads(resp.read())
                _usage_add_meta(d.get('usageMetadata') if isinstance(d, dict) else None)
            parts = d.get('candidates', [{}])[0].get('content', {}).get('parts', [])
            text = ''.join(p.get('text', '') for p in parts if not p.get('thought')).strip()
            start, end = text.find('{'), text.rfind('}')
            if start >= 0 and end > start:
                raw = text[start:end + 1]
                try:
                    return json.loads(raw)
                except json.JSONDecodeError:
                    return json.loads(self._fix_json_control_chars(raw))
            return {}
        except Exception as e:
            logger.warning(f'Slides planner failed: {e}')
            return {}

    def _author_deck_html(self, message: str, language: str = 'es', history=None, previous_html: str = None,
                          image_urls=None, extra_context: str = '', repair: dict = None) -> str:
        """HTML-first decks (deiza_mapper integration): the model writes one <section class="slide RECIPE">
        per slide using the recipe vocabulary of deck.css; doc_render sanitizes it, renders it with Chromium
        and converts the DOM into an editable .pptx (plus PNG previews and a PDF).
        `repair` = {'issues': str, 'previews': [png bytes]} turns the call into a fix round over a deck that
        already rendered: the model sees the offending slides and returns the whole deck corrected.
        Returns '' when the model did not produce a usable deck."""
        import urllib.request
        import urllib.error
        import base64 as _b64
        import re as _re_deck
        import doc_render as _dr
        lang_es = (language == 'es')
        theme_hint = ('elige tu el tema que mejor case con el asunto y el tono de la peticion'
                      if lang_es else 'pick the theme that best fits the topic and tone of the request')
        instruction = _dr.deck_prompt(language, theme=theme_hint, image_urls=image_urls or [])
        instruction += ('\nDevuelve UNICAMENTE el HTML: la linea del tema y las <section class="slide ...">. '
                        'Sin ```html, sin explicaciones, sin texto antes ni despues. Todo el texto en el idioma del usuario.'
                        if lang_es else
                        '\nReturn ONLY the HTML: the theme line and the <section class="slide ..."> elements. '
                        'No ```html fences, no explanations, no text before or after. All text in the user\'s language.')
        if previous_html and not repair:
            instruction += ('\nHay una PRESENTACION ANTERIOR (HTML, al final del mensaje del usuario). La peticion es una '
                            'MODIFICACION: devuelve el HTML COMPLETO actualizado conservando todo lo que no pida cambiar.'
                            if lang_es else
                            '\nThere is a PREVIOUS DECK (HTML at the end of the user message). The request is an EDIT: '
                            'return the COMPLETE updated HTML, keeping everything not asked to change.')
        if repair:
            instruction += ('\nRONDA DE CORRECCION: la presentacion ya se ha renderizado (HTML al final del mensaje) y '
                            'adjunto capturas de las diapositivas con problemas. Corrige SOLO lo señalado (recorta texto, '
                            'reparte el contenido en dos diapositivas, cambia de receta o quita la foto) y devuelve el '
                            'HTML COMPLETO de toda la presentacion. Problemas detectados:\n' + repair.get('issues', '')
                            if lang_es else
                            '\nFIX ROUND: the deck already rendered (HTML at the end of the message) and screenshots of the '
                            'problematic slides are attached. Fix ONLY what is flagged (trim text, split content across two '
                            'slides, switch recipe or drop the photo) and return the COMPLETE HTML of the whole deck. '
                            'Detected problems:\n' + repair.get('issues', ''))
        if extra_context:
            instruction += '\nContexto verificado para usar en el contenido:\n' + extra_context[:6000]
        contents = []
        for m in list(history or [])[-8:]:
            txt = (getattr(m, 'content', '') or '')[:1500]
            if txt:
                contents.append({'role': 'user' if getattr(m, 'role', '') == 'user' else 'model',
                                 'parts': [{'text': txt}]})
        user_text = (message or '')[:3000]
        if previous_html:
            user_text += ('\n\nPRESENTACION ACTUAL (HTML):\n' if repair else '\n\nPRESENTACION ANTERIOR (HTML):\n') + previous_html[:40000]
        parts = [{'text': user_text}]
        for png in (repair or {}).get('previews') or []:
            if png:
                parts.append({'inline_data': {'mime_type': 'image/png', 'data': _b64.b64encode(png).decode()}})
        contents.append({'role': 'user', 'parts': parts})
        url, headers = _model_request(self.models['liquid'], 'generateContent')
        payload = {
            'contents': contents,
            'system_instruction': {'parts': [{'text': instruction}]},
            'generationConfig': {'temperature': 0.5 if not repair else 0.3, 'maxOutputTokens': 24000},
        }
        body = json.dumps(payload).encode()
        d = None
        # a per-minute quota hit (429) or a transient 5xx must not push the deck onto the plain fallback
        for attempt, wait in enumerate((0, 7, 15)):
            if wait:
                time.sleep(wait)
            req = urllib.request.Request(url, data=body, headers=headers, method='POST')
            try:
                with urllib.request.urlopen(req, timeout=150) as resp:
                    d = json.loads(resp.read())
                    _usage_add_meta(d.get('usageMetadata') if isinstance(d, dict) else None)
                break
            except urllib.error.HTTPError as he:
                if he.code in (429, 500, 502, 503, 504) and attempt < 2:
                    logger.warning(f'deck authoring: HTTP {he.code}, retrying in {(7, 15)[attempt]}s')
                    continue
                raise
        parts = (d or {}).get('candidates', [{}])[0].get('content', {}).get('parts', [])
        text = ''.join(p.get('text', '') for p in parts if not p.get('thought')).strip()
        text = _re_deck.sub(r'^```(?:html)?\s*', '', text).strip()
        text = _re_deck.sub(r'\s*```$', '', text).strip()
        if len(_re_deck.findall(r'<section\b', text)) < 3:
            return ''
        return text

    @staticmethod
    def _deck_qa_issues(qa: list, language: str = 'es') -> list:
        """Human-readable list of (slide_index, issue) from the mapper's per-slide QA report.
        Only what the model can act on: cropped content, text over a photo, photos that did not load."""
        issues = []
        for i, q in enumerate(qa or []):
            if not isinstance(q, dict):
                continue
            n = i + 1
            if q.get('overflow'):
                issues.append((i, (f'Diapositiva {n}: el contenido no cabe y se recorta; reduce texto o repartelo en dos diapositivas.'
                                   if language == 'es' else
                                   f'Slide {n}: content does not fit and gets cropped; trim it or split it across two slides.')))
            elif (q.get('fs') or 1) < 0.78:
                issues.append((i, (f'Diapositiva {n}: demasiado texto (el sistema ha tenido que reducir la letra al {int(q["fs"] * 100)} %); recorta a la mitad.'
                                   if language == 'es' else
                                   f'Slide {n}: too much text (the system had to shrink type to {int(q["fs"] * 100)}%); cut it by half.')))
            if q.get('textOverImage'):
                issues.append((i, (f'Diapositiva {n}: hay texto encima de la foto; usa split o full.'
                                   if language == 'es' else f'Slide {n}: text sits over the photo; use split or full.')))
            if q.get('droppedImages'):
                issues.append((i, (f'Diapositiva {n}: la foto no cargo y se ha quitado; usa otra URL de la lista o ninguna.'
                                   if language == 'es' else
                                   f'Slide {n}: the photo did not load and was removed; use another URL from the list or none.')))
        return issues

    _DOC_NOUN_RE = re.compile(
        r'\b(landing|pagina\s+web|sitio\s+web|web\s+completa|web\s+profesional|app\s+web|dashboard|ecommerce|tienda\s+online|informe|dossier|guia\s+completa|infografia|infographic|website)\b'
    )
    _DOC_DIRECT_RE = re.compile(
        r'^(landing|pagina\s+web|sitio\s+web|informe|dossier|guia\s+completa|infografia|website)\s+(de|sobre|para|for|about|on)\s+.+'
    )

    def _subagent_triggered(self, message: str) -> bool:
        if self._wants_slides(message):
            return True
        ml = self._fold(message).strip()
        if not ml:
            return False
        words = ml.split()
        if len(words) <= 14 and self._DOC_DIRECT_RE.match(ml):
            return True
        return bool(self._SLIDE_ACTION_RE.search(ml) and self._DOC_NOUN_RE.search(ml))

    def _searxng_web(self, query: str) -> list:
        import requests as _req
        try:
            r = _req.get('http://searxng:8080/search', params={
                'q': query, 'format': 'json',
                'engines': 'google,bing,duckduckgo', 'language': 'es-ES',
            }, timeout=8)
            if not r.ok:
                return []
            return r.json().get('results', [])[:6]
        except Exception:
            return []

    _PHOTO_SUBJECT = re.compile(
        r'(?i)(?:fotos?|fotograf[ií]as?|im[aá]gen(?:es)?)\s+(?:reales\s+)?(?:de|del|de\s+la|de\s+los|de\s+las|sobre)\s+([^.,;!?\n]{2,80})')

    def _photo_subject(self, message: str) -> str:
        """'busca fotos de un golden retriever en la playa' -> 'golden retriever en la playa'."""
        m = self._PHOTO_SUBJECT.search(message or '')
        if not m:
            return ''
        subj = m.group(1).strip()
        subj = re.sub(r'^(un|una|unos|unas|el|la|los|las)\s+', '', subj, flags=re.I)
        return subj[:80]

    def _find_photos(self, subject: str, num: int = 4) -> list:
        """Verified web photos with graceful degradation: full subject first, then a
        shorter variant, in Spanish and then any language (image engines are flaky)."""
        variants = [subject]
        words = subject.split()
        if len(words) > 3:
            variants.append(' '.join(words[:3]))
        seen, out = set(), []
        for q in variants:
            for lang in ('es-ES', 'all'):
                for im in self._searxng_images(q, num=num, lang=lang):
                    if im['url'] not in seen:
                        seen.add(im['url'])
                        out.append(im)
                if len(out) >= num:
                    return out[:num]
        return out[:num]

    def _searxng_images(self, query: str, num: int = 3, lang: str = 'es-ES') -> list:
        import requests as _req
        try:
            r = _req.get('http://searxng:8080/search', params={
                'q': query, 'format': 'json', 'categories': 'images', 'language': lang,
            }, timeout=6)
            if not r.ok:
                return []
            out, seen = [], set()
            for res in r.json().get('results', []):
                url = (res.get('img_src') or res.get('thumbnail_src') or '').strip()
                try:
                    from deiza_mapper.images import wikimedia_thumb as _wthumb
                    url = _wthumb(url)   # Commons originals can be 10+ MB; decks and PDFs embed the 1280px thumb
                except Exception:
                    pass
                if not url or url in seen or not url.startswith('http'):
                    continue
                low = url.lower()
                if any(x in low for x in ['favicon', '1x1', 'pixel', 'blank', 'spacer',
                                          '/icon', 'placeholder', 'no-image', 'avatar',
                                          'beacon', 'analytics', 'track']):
                    continue
                from deiza_mapper.images import is_stock_url as _is_stock
                if _is_stock(url, res.get('url')):
                    continue   # watermarked stock previews never go into a deck
                seen.add(url)
                if not self._img_ok(url):
                    continue
                out.append({'url': url, 'title': res.get('title', '')[:100], 'source': res.get('url', '')[:200]})
                if len(out) >= num:
                    break
            return out
        except Exception:
            return []

    @staticmethod
    def _img_ok(url: str) -> bool:
        import requests as _req
        try:
            r = _req.get(url, timeout=2.5, stream=True, headers={'User-Agent': 'Mozilla/5.0'})
            ok = r.status_code < 400
            length = r.headers.get('Content-Length')
            r.close()
            if not ok:
                return False
            if length and length.isdigit() and int(length) < 5000:
                return False
            return True
        except Exception:
            return False

    def _subagent_plan(self, message: str) -> dict:
        """Tiny model call (lite tier) that turns a complex request into a work
        plan: web research topics + image-search queries. Never blocks long."""
        import urllib.request
        instruction = (
            'You are the planner of a work agent. The user wants a COMPLEX deliverable '
            '(presentation, website, report...). Return ONLY a JSON object, no markdown:\n'
            '{"topics": ["precise web-search topic 1", "topic 2"], '
            '"images": ["image search to illustrate X", ...]}\n'
            'Rules:\n'
            '- topics: 1-4 precise web-search topics to gather real facts and data for the content.\n'
            '- images: 0-4 image-search queries when the deliverable benefits from REAL photos '
            '(presentations, websites, infographics, illustrated reports). Empty array if not needed.\n'
            '- Image queries must describe PHOTOGRAPHS of concrete subjects (a place, a person, an object, a scene): '
            'never ask for infographics, charts, graphs, maps, diagrams, logos, screenshots or illustrations, '
            'because those get cropped as full-bleed pictures and look broken. Prefer landscape-orientation subjects. '
            'Add the word "photo" (or "foto" in Spanish) to each query.\n'
            '- Never invent URLs. These are search requests, not answers.'
        )
        contents = [{'role': 'user', 'parts': [{'text': (message or '')[:1000]}]}]
        url, headers = _model_request(self.models['lite'], 'generateContent')
        payload = {
            'contents': contents,
            'system_instruction': {'parts': [{'text': instruction}]},
            'generationConfig': {'temperature': 0.2, 'maxOutputTokens': 512},
        }
        try:
            req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=30) as resp:
                d = json.loads(resp.read())
                _usage_add_meta(d.get('usageMetadata') if isinstance(d, dict) else None)
            parts = d.get('candidates', [{}])[0].get('content', {}).get('parts', [])
            text = ''.join(p.get('text', '') for p in parts if not p.get('thought')).strip()
            start, end = text.find('{'), text.rfind('}')
            if start >= 0 and end > start:
                return json.loads(text[start:end + 1]) or {}
            return {}
        except Exception as e:
            logger.warning(f'Subagent planner failed: {e}')
            return {}

    def _subagent_prepare(self, message: str, language: str = 'es'):
        """Run the research phase. Returns (events, context_block, verified_images).
        events = NUL-chunks to relay to the UI (THINKING), ready to yield."""
        lang_es = (language == 'es')
        events = []
        events.append("\x00THINKING:" +
              ('Planificando el entregable y repartiendo tareas...' if lang_es
               else 'Planning the deliverable and delegating subtasks...') + "\x00")
        plan = self._subagent_plan(message)
        topics = (plan.get('topics') or [])[:4]
        img_queries = (plan.get('images') or [])[:4]
        if not topics and not img_queries:
            return events, None, []
        ctx_parts = []
        images = []
        for t in topics:
            if not isinstance(t, str) or not t.strip():
                continue
            events.append("\x00THINKING:" +
                          (('Investigando: ' if lang_es else 'Researching: ') + t.strip()[:70]) + "\x00")
            res = self._searxng_web(t)
            block = []
            for r in res:
                content = (r.get('content') or '').strip()
                if not content:
                    continue
                block.append(f'**{r.get("title", "")}**\n{r.get("url", "")}\n{content[:600]}')
            if block:
                ctx_parts.append(f'### {t}\n' + '\n\n'.join(block))
        for iq in img_queries:
            if not isinstance(iq, str) or not iq.strip():
                continue
            events.append("\x00THINKING:" +
                          (('Buscando fotos reales: ' if lang_es else 'Finding real photos: ') + iq.strip()[:70]) + "\x00")
            images.extend(self._searxng_images(iq, num=3))
        seen, uniq = set(), []
        for im in images:
            if im['url'] in seen:
                continue
            seen.add(im['url'])
            uniq.append(im)
        images = uniq[:10]
        ctx = ''
        if ctx_parts:
            ctx += ('\n\n---\nMATERIAL DE INVESTIGACION REAL (usa estos datos verificados para el '
                    'entregable y cita sus fuentes). No inventes cifras ni datos cuando ya estan aqui:\n'
                    + '\n\n'.join(ctx_parts))
        if images:
            img_lines = '\n'.join(f'- {im.get("title") or "foto"} | {im["url"]}' for im in images)
            ctx += ('\n\nIMAGENES VERIFICADAS (fotos reales que cargan). Si el entregable '
                    '(pagina web, presentacion, informe) incluye imagenes, usa EXCLUSIVAMENTE '
                    'estas URLs con markdown ![descripcion](url). NUNCA inventes URLs de imagenes:\n'
                    + img_lines)
        return events, ctx, images

    def transcribe_audio(self, audio_bytes: bytes, mime_type: str = 'audio/webm', language: str = 'es') -> str:
        """
        Transcribe audio using the model's native audio understanding.
        Uses a direct API call (no tools, no thinkingConfig) for compatibility.
        """
        import urllib.request
        import urllib.error

        audio_b64 = base64.b64encode(audio_bytes).decode('utf-8')
        lang_hint = 'español' if language == 'es' else 'English'
        prompt = (
            f'Transcribe exactly what is said in this audio recording in {lang_hint}. '
            'Return ONLY the transcribed text, no explanations, no commentary.'
        )

        contents = [{
            'role': 'user',
            'parts': [
                {'inline_data': {'mime_type': mime_type, 'data': audio_b64}},
                {'text': prompt},
            ]
        }]

        # Audio-capable fast model (the speech service is the primary path)
        model_name = os.getenv('STT_MODEL', '').strip() or self.models['lite']
        url, headers = _model_request(model_name, 'generateContent')

        payload = {
            'contents': contents,
            'generationConfig': {
                'temperature': 0.0,
                'maxOutputTokens': 1024,
            },
            # No tools, no thinkingConfig — audio transcription only
        }

        body = json.dumps(payload).encode('utf-8')
        req = urllib.request.Request(
            url,
            data=body,
            headers=headers,
            method='POST'
        )

        try:
            with urllib.request.urlopen(req) as resp:
                response_data = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            err_body = e.read().decode()
            logger.error(f'Transcription API error {e.code}: {err_body}')
            raise Exception(f'Transcription API error {e.code}: {err_body[:300]}')

        candidates = response_data.get('candidates', [])
        if not candidates:
            raise Exception('No transcription result from API')

        parts = candidates[0].get('content', {}).get('parts', [])
        return ''.join(p.get('text', '') for p in parts).strip()

    def _call_api(self, model_name: str, contents: list, system_instruction: str = None,
                  use_web: bool = True, timeout: int = 40, total_timeout: float = None,
                  max_output_tokens: int = None) -> dict:
        """Make a raw REST call to the model endpoint.

        use_web=False skips the googleSearch grounding tool (much faster, ~1-3s).
        timeout caps the request so slow searches fail fast instead of hanging.
        """
        import urllib.request
        import urllib.error

        url, headers = _model_request(model_name, 'generateContent')

        model_key = self._get_model_key(model_name)
        gen_config = dict(self.gen_configs.get(model_key, self.gen_configs['fast']))
        if model_key in ('gas', 'fast'):
            gen_config.pop('thinkingConfig', None)
        if max_output_tokens:
            gen_config['maxOutputTokens'] = max(256, min(int(max_output_tokens), 8192))
        deadline = time.monotonic() + total_timeout if total_timeout else None

        payload = {'contents': contents}
        if system_instruction:
            payload['system_instruction'] = {
                'parts': [{'text': system_instruction}]
            }
        payload['generationConfig'] = gen_config
        if use_web:
            # Enable Google Search grounding for up-to-date information
            payload['tools'] = [{'googleSearch': {}}]

        payload['safetySettings'] = SAFETY_UNRESTRICTED
        body = json.dumps(payload).encode('utf-8')

        # Same resilience as the chat stream: quick retry on 429, then the
        # same-class fallback chain (Search, Design, subagents all go through here).
        chain = [model_name] + [m for m in self.model_fallbacks.get(model_name, []) if m != model_name]
        last_err = None
        for idx, target in enumerate(chain):
            u, hdrs = (url, headers) if target == model_name else _model_request(target, 'generateContent')
            req = urllib.request.Request(u, data=body, headers=hdrs, method='POST')
            for attempt in range(2):
                remaining = deadline - time.monotonic() if deadline else timeout
                if remaining <= 0:
                    raise last_err or TimeoutError('Search deadline reached')
                try:
                    with urllib.request.urlopen(req, timeout=min(timeout, remaining)) as resp:
                        _d = json.loads(resp.read())
                        _usage_add_meta(_d.get('usageMetadata') if isinstance(_d, dict) else None)
                        return _d
                except urllib.error.HTTPError as e:
                    err_body = e.read().decode(errors='ignore')
                    if e.code == 400 and 'safety' in err_body.lower() and 'safetySettings' in payload:
                        payload.pop('safetySettings', None)
                        body = json.dumps(payload).encode('utf-8')
                        req = urllib.request.Request(u, data=body, headers=hdrs, method='POST')
                        continue
                    last_err = Exception(f'Model API error {e.code}: {err_body[:200]}')
                    if e.code == 429 and attempt == 0:
                        if deadline and deadline - time.monotonic() < 1.5:
                            raise last_err
                        time.sleep(1.2)
                        continue
                    if e.code in (429, 500, 502, 503, 504):
                        logger.warning(f'_call_api {target} returned {e.code} — trying next in chain')
                        break
                    logger.error(f'Model API HTTP error {e.code}: {err_body[:300]}')
                    raise last_err
                except (TimeoutError, _socket.timeout, OSError) as e:
                    last_err = Exception(f'Model API connect error: {e}')
                    logger.warning(f'_call_api {target} timed out ({e}) — trying next in chain')
                    break
        raise last_err or Exception('Model API unavailable')

    _COMPLEX_RE = re.compile(
        r'(analiz|analy[sz]|compar|demuestr|prove|calcul|dise[nñ]|design|arquitect|architect|'
        r'refactor|optimi|depur|debug|algoritm|algorithm|estrateg|strateg|plan(?:ifica)?\b|'
        r'paso a paso|step by step|explica en detalle|in depth|investiga|research|informe|report|'
        r'```|\bcodigo\b|\bcode\b|funci[oó]n|class\b|sql|regex|matem|math|integral|deriv|'
        r'ecuaci|equation|f[ií]sica|physics|qu[ií]mica|chemistry|econom|jur[ií]d|legal|contrat)',
        re.I)

    def _pick_thinking_level(self, model_key: str, message: str, files: List[Dict], mode: str) -> str:
        """Reserve low effort for simple conversation; real work needs active reasoning."""
        if model_key in ('solid', 'ultra'):
            return 'high'
        if mode == 'agent' or files:
            return 'high'
        if len(message) > 600 or self._COMPLEX_RE.search(message or ''):
            return 'high'
        return 'low'

    def _liquid_thinking_level(self, contents, message, files, mode):
        """History length is not task difficulty. Preserve reasoning for substantive follow-ups."""
        level = self._pick_thinking_level('liquid', message or '', files, mode)
        if level == 'high' or _prompt_v2_reasoning(message, files):
            return 'high'
        text = (message or '').strip()
        followup = re.search(
            r'^(?:[¿?¡!\s]*(?:y\b|pero\b|entonces\b|ahora\b|por qu[eé]\b|'
            r'contin[uú]a\b|sigue\b|hazlo\b|adelante\b|s[ií][.,]?\s+(?:haz|sigue|contin)|'
            r'expl[ií]ca(?:lo|melo)\b|corr[ií]gelo\b|c[aá]mbialo\b|modif[ií]ca\b|'
            r'el (?:segundo|tercero|apartado)\b|and\b|but\b|now\b|why\b|continue\b|'
            r'go on\b|do it\b|explain (?:it|that)\b|fix (?:it|that)\b|what about\b))', text, re.I)
        if followup and len(text) < 350:
            # The final content is this turn. Earlier user instructions determine what a
            # short "and part b?" refers to, without turning unrelated small talk into high.
            for previous in reversed((contents or [])[:-1]):
                if previous.get('role') != 'user':
                    continue
                parts = previous.get('parts') or []
                if any(p.get('inline_data') or p.get('inlineData') for p in parts):
                    return 'high'
                prior_text = '\n'.join(str(p.get('text') or '') for p in parts)
                if (self._pick_thinking_level('liquid', prior_text, None, 'chat') == 'high'
                        or _prompt_v2_reasoning(prior_text, None)):
                    return 'high'
                break
        return level

    def _auto_upgrade_for_images(self, model_key: str, files: List[Dict]) -> str:
        """Gas/Fast (flash-lite) rejects image input; bounce to Liquid which reads images."""
        if model_key in ('gas', 'fast'):
            for f in (files or []):
                mime = (f.get('mime_type') or '').lower()
                raw = f.get('raw_bytes') or f.get('content') or ''
                if mime.startswith('image/') or (not mime and raw):
                    logger.info('Image attached — auto-upgrading %s -> liquid', model_key)
                    return 'liquid'
        return model_key

    def _send_message_engine(self, message, history, model, files, language, memory_context, variant=None, effort=None):
        """The legacy non-streaming endpoint uses the same engines and history as chat."""
        usage = {}
        chunks = self.stream_message(message=message, history=history, model=model, files=files,
                                     language=language, memory_context=memory_context, usage_sink=usage, variant=variant, effort=effort)
        from gas55 import GAS55OutputLimitError
        from models import usage_units
        parts = []
        try:
            for chunk in chunks:
                parts.append(chunk)
        except GAS55OutputLimitError as exc:
            # JSON endpoints need the same partial text and reported cost as
            # streaming; do not parse an unfinished artifact as a deliverable.
            exc.partial_content = re.sub(r'\x00[^\x00]*\x00', '', ''.join(parts)).strip()
            exc.tokens_used = usage_units(usage.get('prompt', 0), usage.get('output', 0),
                                         cached=usage.get('cached', 0), reasoning=usage.get('reasoning', 0))
            raise
        text = re.sub(r'\x00[^\x00]*\x00', '', ''.join(parts)).strip()
        artifact = self._extract_artifact(text)
        units = usage_units(usage.get('prompt', 0), usage.get('output', 0),
                            cached=usage.get('cached', 0), reasoning=usage.get('reasoning', 0))
        return {'content': text, 'artifact': artifact, 'tokens_used': units, 'model': model}

    def send_message(
        self,
        message: str,
        history: List[Any] = None,
        model: str = 'fast',
        files: List[Dict] = None,
        language: str = 'en',
        memory_context: str = None,
        variant: str = None,
        effort: str = None,
    ) -> Dict[str, Any]:
        """
        Send a message to the model API and get a response.

        Args:
            message: The user's message
            history: Previous messages for context
            model: 'fast' or 'pro'
            files: List of file data to include
            language: 'es' or 'en' — controls system prompt language

        Returns:
            Dictionary with content, artifact (if any), and token usage
        """
        if variant == 'gas55' and not gas55_enabled():
            raise ValueError('GAS 5.5 is not enabled')
        if os.getenv('CODE_API_KEY') or os.getenv('SOLID_API_KEY') or is_gas55(model, variant):
            return self._send_message_engine(message, history, model, files, language, memory_context, variant=variant, effort=effort)
        try:
            model_key = model if model in self.models else 'fast'
            model_key = self._auto_upgrade_for_images(model_key, files)
            model_name = self.models[model_key]
            base_prompt = self.system_prompts.get(language, self.system_prompts['en'])
            current_dt = datetime.now().strftime('%A, %d de %B de %Y · %H:%M')
            if language == 'es':
                system_prompt = base_prompt + f'\n\n---\n**Fecha y hora actual:** {current_dt}'
            else:
                system_prompt = base_prompt + f'\n\n---\n**Current date and time:** {current_dt}'
            system_prompt += _language_directive(language)
            tier_names = {
                'gas': ('Deiza Gas 4.5', 'velocidad instantanea, respuestas directas y rapidas'),
                'fast': ('Deiza Gas 4.5', 'velocidad instantanea, respuestas directas y rapidas'),
                'liquid': ('Deiza Liquid 5.1', 'versatilidad, eficiencia y equilibrio en todas las tareas'),
                'pro': ('Deiza Liquid 5.1', 'versatilidad, eficiencia y equilibrio en todas las tareas'),
                'solid': ('Deiza Solid 5', 'razonamiento profundo y metodico, programacion, investigacion y arquitectura'),
                'ultra': ('Deiza Solid 5', 'razonamiento profundo y metodico, programacion, investigacion y arquitectura'),
            }
            tier_name, tier_desc = tier_names.get(model_key, tier_names['liquid'])
            if model_key in ('solid', 'ultra'):
                tier_name = _solid_identity()
            system_prompt += (f'\n\n---\n**Modelo activo:** Actualmente estas ejecutandote como **{tier_name}**, '
                              f'especializado en {tier_desc}. REGLA DE IDENTIDAD: eres {tier_name}. JAMAS digas que eres otro '
                              f'nivel o version. Cuando te pregunten que modelo eres, responde: "Soy {tier_name}, el nivel de '
                              f'{tier_desc} de la arquitectura multicapa Deiza, desarrollada por DeizaLab."')
            
            if model_key in ('gas', 'fast'):
                system_prompt += ('\n\n---\n**ESTILO GAS - REGLAS DE RESPUESTA:**\n'
                                  '- Responde CORTO y DIRECTO por defecto: la respuesta minima que resuelve la pregunta.\n'
                                  '- NO uses encabezados, listas ni negritas en respuestas cortas o conversacionales.\n'
                                  '- Markdown SOLO cuando aporte valor real: pasos, codigo, tablas.\n'
                                  '- NO repitas la pregunta, NO hagas introducciones ni resumenes finales.\n'
                                  '- NO ofrezcas "¿quieres que...?" en cada mensaje.\n'
                                  '- Responde en el idioma del usuario.\n'
                                  '- Sin emojis.\n'
                                  '- Solo alarga la respuesta si el usuario lo pide o la tarea lo exige (explicacion detallada, codigo largo).')
            
            if memory_context:
                system_prompt = system_prompt + '\n\n' + memory_context

            # Build conversation history
            contents = _history_contents(history, current_message=message)

            # Build current message parts
            parts = []
            if files:
                for file_data in files:
                    file_name = file_data.get('name', 'file')
                    file_content = file_data.get('content', '')
                    mime_type = file_data.get('mime_type', '')
                    raw_bytes = file_data.get('raw_bytes')

                    if raw_bytes and mime_type.startswith('image/'):
                        # Inline image as base64
                        parts.append({
                            'inline_data': {
                                'mime_type': mime_type,
                                'data': raw_bytes,
                            }
                        })
                        parts.append({'text': f'[Image attached: {file_name}]'})
                    else:
                        parts.append({'text': f'\n[File: {file_name}]\n{file_content}'})

            parts.append({'text': message})
            if contents and contents[-1]['role'] == 'user':
                contents[-1]['parts'].extend(parts)
            else:
                contents.append({'role': 'user', 'parts': parts})

            # Call the API
            response_data = self._call_api(model_name, contents, system_prompt)

            # Extract text (handle multiple parts from grounding)
            parts = response_data['candidates'][0]['content']['parts']
            response_text = ''.join(p.get('text', '') for p in parts)

            # Extract artifact if present
            artifact = self._extract_artifact(response_text)
            if artifact:
                response_text = response_text.replace(
                    f"```artifact\n{json.dumps(artifact, indent=2)}\n```", ""
                ).strip()

            # Extract token usage
            tokens_used = 0
            usage = response_data.get('usageMetadata', {})
            tokens_used = usage.get('totalTokenCount', 0)

            logger.info(f'Model {model_name}: {tokens_used} tokens used')

            return {
                'content': response_text,
                'artifact': artifact,
                'tokens_used': tokens_used,
                'model': model_name,
            }

        except Exception as e:
            logger.error(f'Error in AI service: {e}', exc_info=True)
            raise Exception(f'Failed to get AI response: {str(e)}')

    # ── Solid 5 ────────────────────────────────────────────────────────────────
    # Solid 5 answers on its own OpenAI-compatible endpoint. Research
    # goes through a web_search tool backed by Google Search grounding, so answers keep live sources.
    def _solid5_search(self, query: str, language: str, brief: bool = False):
        """One grounded web search. Returns (text for the model, [source dicts]).

        brief (gas fast search v1): GAS 5.5 rewrites the findings itself, so a short list of facts is
        enough and comes back 0.5-2 s sooner than a long summary, with the same sources."""
        if brief:
            ask = (f'Busca en la web y resume en un máximo de 8 viñetas breves los datos concretos (cifras, fechas, nombres): {query}'
                   if language == 'es' else
                   f'Search the web and list at most 8 short bullets with the concrete facts (figures, dates, names): {query}')
        else:
            ask = (f'Busca en la web y resume con datos concretos, cifras y fechas: {query}' if language == 'es'
                   else f'Search the web and summarise with concrete facts, figures and dates: {query}')
        data = self._call_api(self.models['fast'], [{'role': 'user', 'parts': [{'text': ask}]}], use_web=True, timeout=35,
                              max_output_tokens=1000 if brief else None)
        cand = (data.get('candidates') or [{}])[0]
        text = ''.join(p.get('text', '') for p in cand.get('content', {}).get('parts', []) if not p.get('thought')).strip()
        srcs = []
        for gc in ((cand.get('groundingMetadata') or {}).get('groundingChunks') or []):
            web = gc.get('web') or {}
            uri = web.get('uri', '')
            if uri and all(s['url'] != uri for s in srcs):
                title = (web.get('title') or '').strip()
                domain = (web.get('domain') or '').strip() or (title if '.' in title else 'web')
                srcs.append({'title': title or domain, 'url': uri, 'domain': domain})
        if srcs:
            text += '\n\nFuentes: ' + '; '.join(s['title'] for s in srcs[:6])
        return (text or 'Sin resultados.'), srcs

    @staticmethod
    def _turn_has_image(contents: list) -> bool:
        last = next((c for c in reversed(contents or []) if c.get('role') == 'user'), None)
        return bool(last and any((p.get('inline_data') or p.get('inlineData') or {}).get('data') for p in last.get('parts', [])))

    def _chat_engine(self, model_key: str, contents: list, message: str, files, mode: str, variant: str = None):
        """Chat engines on cloud (chat engines v1). model/the image endpoint is only for image generation and
        editing, plus the emergency chain when an cloud engine cannot answer.
          Solid 5.5  -> the model K3.1 (API 2, SOLID55_MODEL) since 9-nov-2026; live from SOLID55_AT (7-nov-2026) or SOLID55=1 in .env
          Liquid 6   -> the model K3 (API 2), see liquid6_launch (launched 9-nov-2026)
          Solid 5    -> the model K2.5 (API 1), high effort, once Solid 5.5 is live (before that it was the K3 engine)
          Liquid 5.5 -> the model K3 (API 2), adaptive effort; only with LIQUID55=1 in .env (launch 12-oct-2026)
          Liquid 5.1 -> CODE_MODEL_LIQUID51 (API 1, the lighter model) when set, otherwise the model K2.5; K2.5 is also the fallback of the engines above
          Gas 4.5    -> the fast model (API 1); the vision model (API 1) when the turn carries an image"""
        if is_gas55(model_key, variant):
            return gas55_engine()
        engine_url = os.getenv('CODE_API_URL', '')
        engine_key = os.getenv('CODE_API_KEY', '')
        # liquid 5.5 v1: the Liquid 5.1 engine is also the fallback of Solid 5 and Liquid 5.5 when their account is saturated
        adaptive = self._liquid_thinking_level(contents, message, files, mode)
        gpt120 = ({'name': 'Gas 4.5', 'url': engine_url, 'key': engine_key,
                   'model': '',
                   'effort': 'medium', 'vision': False, 'read_timeout': 120} if engine_key else None)
        k25 = ({'name': 'Liquid 5.1', 'url': engine_url, 'key': engine_key,
                'model': os.getenv('CODE_MODEL_LIQUID', ''),
                'effort': adaptive, 'vision': True, 'read_timeout': 90,
                'fallback': dict(gpt120) if gpt120 else None} if engine_key else None)
        k3 = ({'url': os.getenv('SOLID_API_URL', ''),
               'key': os.getenv('SOLID_API_KEY', ''), 'model': os.getenv('CODE_MODEL_SOLID', ''),
               'vision': True} if os.getenv('SOLID_API_KEY') else None)
        # plasma 1.0 v1: Plasma 1.0 on its own engine (API 2). It takes no images: a turn with an image is answered
        # by the K3.1 twin under the Plasma name. Slow or down -> the Liquid 6 engine as Plasma, then K2.5.
        from plasma_launch import plasma_enabled, plasma_engine, is_plasma_variant, PLASMA_NAME, PLASMA_CONTEXT
        if is_plasma_variant(variant) and plasma_enabled():
            _pl_k25 = (dict(k25, name=PLASMA_NAME, effort=adaptive, read_timeout=120, fallback=dict(gpt120) if gpt120 else None)
                       if k25 else (dict(gpt120, name=PLASMA_NAME) if gpt120 else None))
            _pl_twin = (dict(k3, name=PLASMA_NAME, model=os.getenv('CODE_MODEL_SOLID', ''), effort=adaptive,
                             context_window=256000, read_timeout=180, fallback=_pl_k25) if k3 else _pl_k25)
            if self._turn_has_image(contents) and k3:
                return dict(k3, name=PLASMA_NAME, model=os.getenv('SOLID55_MODEL', '').strip() or '',
                            effort=adaptive, context_window=PLASMA_CONTEXT, read_timeout=240, fallback=_pl_twin)
            _pl = plasma_engine(adaptive, fallback=_pl_twin)
            if _pl and k3:
                # plasma speed v1: every turn starts on the fast engine (first word in ~1-2 s, real streaming) under the
                # Plasma name. The Plasma engine reasons 1-5k hidden tokens (15-20 s) before its first word, so it only
                # runs when the user asks for depth (high/max effort, switched in _apply_effort).
                return dict(_pl_twin, plasma_deep=_pl)
            if _pl:
                return _pl
            if _pl_twin:
                return _pl_twin
        if variant == 'free51' and k25:
            # plans v4: Free mode — Liquid 5.1 on the K2.5 engine, answered by Gas if it is saturated
            return dict(k25, name='Liquid 5.1', effort=('low' if adaptive == 'low' else 'medium'),
                        fallback=dict(gpt120) if gpt120 else None)
        if model_key in ('solid', 'ultra') and variant == 'solid5' and solid55_enabled() and k25:
            # Solid 5 after the Solid 5.5 launch: the K2.5 engine, deep reasoning, answered by Gas if it is saturated
            return dict(k25, name='Solid 5', effort='high', read_timeout=240, fallback=dict(gpt120) if gpt120 else None)
        if model_key in ('solid', 'ultra') and k3:
            k25_fb = dict(k25, effort='high', read_timeout=180, fallback=dict(gpt120) if gpt120 else None) if k25 else (dict(gpt120) if gpt120 else None)
            if solid55_enabled():
                # solid 5.5 k3.1 v1: Solid 5.5 runs on K3.1 (same account, 1,048,576 tokens); K3 is Liquid 6's
                return dict(k3, name='Solid 5.5', model=os.getenv('SOLID55_MODEL', '').strip() or '',
                            context_window=1048576,
                            effort='high', read_timeout=300,
                            # fallback twin v1: K3 (own quota, vision) before dropping to K2.5
                            fallback=dict(k3, name='Solid 5.5', context_window=1048576, effort='high',
                                          read_timeout=300, fallback=k25_fb))
            return dict(k3, name='Solid 5', effort='high', read_timeout=300, fallback=k25_fb)
        from liquid6_launch import liquid_generation, liquid6_enabled, liquid6_engine
        generation = liquid_generation(model_key, variant)
        if generation == '6':
            # liquid 6 k3 v1: K3 on API 2 with a bounded first word; Liquid 5.5 (K2.5) answers when it is slow or down
            k25_fb = dict(k25, name='Liquid 5.5', effort=adaptive, read_timeout=120,
                          fallback=dict(gpt120) if gpt120 else None) if k25 else (dict(gpt120) if gpt120 else None)
            # fallback twin v1: K3.1 (own quota, vision) answers as Liquid 6 before dropping to K2.5
            _l6_twin = (dict(k3, name='Liquid 6', model=os.getenv('SOLID55_MODEL', '').strip() or '', effort=adaptive,
                             context_window=256000, read_timeout=180, fallback=k25_fb) if k3 else k25_fb)
            l6 = liquid6_engine(adaptive, fallback=_l6_twin)
            if l6:
                return l6
            if k25_fb:
                return dict(k25_fb, name='Liquid 6')
        if generation == '5.5' and liquid6_enabled() and k25:
            # liquid 6 v1: Liquid 5.5 moves to the engine Liquid 5.1 used; Liquid 5.1 is retired
            return dict(k25, name='Liquid 5.5', effort=adaptive)
        if model_key in ('liquid', 'pro') and k3 and variant not in ('liquid51', 'liquid45') and liquid55_enabled():
            k25_fb = dict(k25, effort=adaptive, read_timeout=180, fallback=dict(gpt120) if gpt120 else None) if k25 else (dict(gpt120) if gpt120 else None)
            return dict(k3, name='Liquid 5.5', effort=adaptive, read_timeout=180, fallback=k25_fb)
        if not engine_key:
            return None
        if model_key in ('liquid', 'pro'):
            # Liquid 5.1 may run on its own lighter model; without CODE_MODEL_LIQUID51 it keeps the K2.5 engine
            lighter = os.getenv('CODE_MODEL_LIQUID51', '').strip()
            return dict(k25, model=lighter) if (lighter and k25) else k25
        if model_key in ('gas', 'fast'):
            if self._turn_has_image(contents):
                return {'name': 'Gas 4.5 Vision', 'url': engine_url, 'key': engine_key,
                        'model': os.getenv('CODE_MODEL_GAS_VISION', ''),
                        'effort': None, 'vision': True, 'read_timeout': 60}
            return {'name': 'Gas 4.5', 'url': engine_url, 'key': engine_key,
                    # the chat can run Gas on its own engine (CHAT_MODEL_GAS); Deiza Code keeps CODE_MODEL_GAS
                    'model': _chat_gas_model(),
                    # reasoning_effort only when the fast engine accepts it (CODE_GAS_EFFORT=0 turns it off)
                    'effort': (('medium' if _prompt_v2_reasoning(message, files) else 'low')
                               if os.getenv('CODE_GAS_EFFORT', '1') == '1' else None),
                    'vision': False, 'read_timeout': 60}
        return None

    def _solid5_stream(self, system_prompt: str, contents: list, language: str, use_web: bool):
        """Kept for callers of the old name: Solid 5 through the generic cloud engine."""
        yield from self._openai_stream(self._chat_engine('solid', contents, '', None, 'chat'), system_prompt, contents, language, use_web)

    def _openai_stream(self, engine: dict, system_prompt: str, contents: list, language: str, use_web: bool):
        """Stream an answer from an OpenAI-compatible cloud engine. Yields text plus NUL-framed
        THINKING / SOURCES events, the same protocol as the Model stream."""
        import requests as _rq
        import time
        if not engine:
            raise RuntimeError('No cloud engine configured')
        label = engine['name']
        cool_key = '_cool_' + engine['model']
        if time.time() < getattr(self, '_engine_cooldown', {}).get(cool_key, 0.0):
            raise RuntimeError(f'{label} in cooldown')
        url, key, model = engine['url'], engine['key'], engine['model']
        NUL = chr(0)
        es = language == 'es'
        if use_web:
            system_prompt += ('\n\n---\nTienes la herramienta web_search. Usala cuando el dato pueda haber cambiado, '
                              'sea reciente o no lo sepas con certeza; haz varias busquedas concretas si hace falta (maximo 4) '
                              'y contrasta. No la uses para saludos, codigo o preguntas que ya sabes. No menciones la herramienta.')
        from conversation_context import fit_messages, CONTINUITY_DIRECTIVE
        _suffix = engine.get('system_suffix') or ''
        if isinstance(_suffix, dict):
            _suffix = _suffix['es' if es else 'en']
        msgs = [{'role': 'system', 'content': system_prompt + CONTINUITY_DIRECTIVE + _suffix}]
        from liquid6_launch import cache_key as _l6_cache_key, first_output_deadline as _l6_deadline, FirstOutputGuard
        _cache_key = _l6_cache_key(engine, system_prompt)
        _deadline = _l6_deadline(engine)
        for c in contents:
            role = 'user' if c.get('role') == 'user' else 'assistant'
            texts, imgs = [], []
            for p in c.get('parts', []):
                if p.get('text'):
                    texts.append(p['text'])
                d = p.get('inline_data') or p.get('inlineData')
                if d and d.get('data') and role == 'user':
                    mime = d.get('mime_type') or d.get('mimeType') or 'image/png'
                    if not engine.get('vision'):
                        texts.append('[imagen adjunta en un mensaje anterior]')
                    elif mime.startswith('image/'):
                        imgs.append({'type': 'image_url', 'image_url': {'url': f"data:{mime};base64,{d['data']}"}})
            text = '\n'.join(texts).strip()
            if not text and not imgs:
                continue
            content = ([{'type': 'text', 'text': text or '...'}] + imgs) if imgs else text
            if msgs[-1]['role'] == role and isinstance(msgs[-1]['content'], str) and isinstance(content, str):
                msgs[-1]['content'] += '\n\n' + content
            else:
                msgs.append({'role': role, 'content': content})
        tools = [{'type': 'function', 'function': {
            'name': 'web_search',
            'description': 'Search the web for current, verifiable information. Returns a summary with sources.',
            'parameters': {'type': 'object', 'properties': {'query': {'type': 'string', 'description': 'Specific search query'}},
                           'required': ['query']}}}]
        headers = {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
        sources = []
        steps = (['Analizando la petición', 'Razonando paso a paso', 'Comprobando el razonamiento']
                 if es else ['Analysing the request', 'Reasoning step by step', 'Checking the reasoning'])
        step_at = [0, 400, 2500]          # reasoning characters before each step shows
        shown = 0
        reasoned = 0
        progress_at = time.monotonic()
        wrote = False
        native_gas = engine.get('transport') == 'native_converse'
        continuations = 0
        continuing = False
        answer_text = ''
        # identity guard v1: rewrites a self-introduction as the vendor before it reaches the chat
        from identity_guard import IdentityGuard, public_name as _id_public_name
        _idg = IdentityGuard(_id_public_name(engine.get('name')))
        context_window = engine.get('context_window') or (1048576 if model == os.getenv('CODE_MODEL_SOLID', '') else (262144 if 'liquid' in model else 131072))
        for rnd in range(5):
            continuation_call = continuing
            continuing = False
            _fit_budget = context_window - max(32000, engine.get('max_tokens', 0)) - 8000
            if engine.get('transport') == 'native_converse':
                _private_tokens = sum(len(json.dumps(m.get('_deiza_native_content') or [])) * 2 // 5 for m in msgs)
                _fitted = fit_messages(msgs, _fit_budget - _private_tokens)
                if _private_tokens and _fitted != msgs:
                    raise ValueError('Signed tool continuation exceeds the context budget; start a new turn')
                msgs = _fitted
            else:
                msgs = fit_messages(msgs, _fit_budget)
            body = {'model': model, 'messages': msgs, 'max_tokens': engine.get('max_tokens', 32000), 'stream': True,
                    'stream_options': {'include_usage': True}}
            if engine.get('effort'):
                body['reasoning_effort'] = engine['effort']
            body.update(engine.get('extra_body') or {})
            if _cache_key:
                body['prompt_cache_key'] = _cache_key
            if use_web and rnd < 4:
                body['tools'] = tools
            if continuation_call:
                # This is answer text after a completed length stop, never a
                # retry or replay of a partly emitted tool call. A fresh user
                # turn allows the visible answer to continue without editing
                # any previous signed native tool/reasoning blocks.
                body['reasoning_effort'] = 'low'
                if use_web:
                    body['tools'] = tools
                    body['tool_choice'] = 'none'
            if engine.get('effort_param') == 'reasoning_config':
                from plasma_launch import native_effort
                native_effort(body)
            resp = None
            attempts = 2 if engine.get('fallback') else 3
            _round_t0 = time.monotonic()
            for attempt in range(attempts):
                try:
                    if engine.get('transport') == 'native_converse':
                        from gas55_transport import open_response
                        resp = open_response(body, engine)
                    else:
                        resp = _rq.post(url, headers=headers, json=body, stream=True, timeout=(engine.get('connect_timeout', 20), engine.get('read_timeout', 300)))
                except Exception as e:
                    logger.warning(f'{label} unreachable (attempt {attempt + 1}): {e}')
                    if _deadline and time.monotonic() - _round_t0 >= _deadline:
                        break
                    resp = None
                    if attempt + 1 < attempts:
                        time.sleep(1.0 + attempt)
                    continue
                if resp.status_code == 200:
                    break
                if getattr(resp, 'non_retryable', False):
                    _reported = getattr(resp, 'reported_usage', None) or {}
                    if _reported:
                        _usage_add_openai(_reported)
                    resp.close()
                    raise RuntimeError('GAS 5.5 response conversion failed after generation')
                err = resp.text[:300]
                resp.close()
                logger.warning(f'{label} HTTP {resp.status_code} (attempt {attempt + 1}): {err}')
                if resp.status_code == 429:
                    if not hasattr(self, '_engine_cooldown'):
                        self._engine_cooldown = {}
                    self._engine_cooldown[cool_key] = time.time() + 60.0
                    raise RuntimeError(f'{label} HTTP 429 rate limited')
                if resp.status_code not in (408, 500, 502, 503, 504):
                    raise RuntimeError(f'{label} HTTP {resp.status_code}')
                resp = None
                if attempt + 1 < attempts:
                    time.sleep(1.0 + attempt)
            if resp is None:
                raise RuntimeError(f'{label} unavailable')
            resp.encoding = 'utf-8'
            calls, reasoning, content = {}, '', ''
            prefix = ''
            prefix_pending = continuation_call
            previous_tail = answer_text[-1024:]

            def publish_text(piece, force=False):
                nonlocal content, wrote, prefix, prefix_pending, answer_text
                piece = (_idg.feed(piece) + _idg.flush()) if force else _idg.feed(piece)
                if prefix_pending:
                    prefix += piece
                    if not force and len(prefix) < 1024:
                        return []
                    from gas55 import trim_gas55_continuation_overlap
                    piece = trim_gas55_continuation_overlap(previous_tail, prefix)
                    prefix = ''
                    prefix_pending = False
                if not piece:
                    return []
                output = []
                if wrote and not content and not continuation_call:
                    output.append('\n\n')
                    answer_text += '\n\n'
                content += piece
                answer_text += piece
                wrote = True
                output.append(piece)
                return output

            reasoning_field = 'reasoning_content'
            finish = None
            stream_failure = None
            # liquid 6 v1: no visible output in time (text or a tool call) -> close and hand over to the fallback
            _guard = FirstOutputGuard(resp, _deadline, started=_round_t0) if (_deadline and not continuation_call) else None
            try:
              from sse_reader import sse_lines  # sse fast read v1
              for line in sse_lines(resp):
                  if not line or not line.startswith('data:'):
                      continue
                  raw = line[5:].strip()
                  if raw == '[DONE]':
                      break
                  try:
                      _obj = json.loads(raw)
                      if _obj.get('usage'):
                          _usage_add_openai(_obj['usage'])
                      if _obj.get('error'):
                          raise RuntimeError(f'{label} stream error')
                      ch = (_obj.get('choices') or [{}])[0]
                  except RuntimeError:
                      raise
                  except Exception:
                      continue
                  finish = ch.get('finish_reason') or finish
                  delta = ch.get('delta') or {}
                  if delta.get('_deiza_thinking'):
                      yield NUL + 'THINKING:' + ('Razonando' if es else 'Reasoning') + NUL
                  r = delta.get('reasoning_content') or delta.get('reasoning') or ''
                  if r:
                      reasoning_field = 'reasoning_content' if delta.get('reasoning_content') else 'reasoning'
                      # The raw reasoning is not shown (it is not in the user's language); a few
                      # localized progress steps are, as it grows
                      reasoning += r
                      reasoned += len(r)
                      while shown < len(steps) and reasoned >= step_at[shown]:
                          yield NUL + 'THINKING:' + steps[shown] + NUL
                          shown += 1
                          progress_at = time.monotonic()
                      if shown >= len(steps) and time.monotonic() - progress_at >= 15:
                          # Report actual ongoing reasoning so the chat watchdog does not
                          # mistake long thinking for a stalled upstream connection.
                          yield NUL + 'THINKING:' + steps[-1] + NUL
                          progress_at = time.monotonic()
                  c = delta.get('content') or ''
                  if _guard and (c or delta.get('tool_calls')):
                      _guard.mark()
                  if c:
                      yield from publish_text(c)
                  for tc in (delta.get('tool_calls') or []):
                      slot = calls.setdefault(tc.get('index', 0), {'id': '', 'name': '', 'args': ''})
                      slot['id'] = tc.get('id') or slot['id']
                      fn = tc.get('function') or {}
                      slot['name'] = fn.get('name') or slot['name']
                      slot['args'] += fn.get('arguments') or ''
            except Exception as exc:
                # Flush the exact visible prefix before attempting a bounded plain-text continuation.
                yield from publish_text('', force=True)
                stream_failure = exc
            finally:
                if _guard:
                    _guard.cancel()
                resp.close()
            yield from publish_text('', force=True)
            if _guard and _guard.fired and not content and not calls:
                if engine.get('slow_cooldown'):
                    if not hasattr(self, '_engine_cooldown'):
                        self._engine_cooldown = {}
                    self._engine_cooldown[cool_key] = time.time() + engine['slow_cooldown']
                raise RuntimeError(f'{label} no first output within {_deadline:.0f}s')
            interrupted = stream_failure is not None or finish is None
            if interrupted:
                if content.strip() and not calls and continuations < 2 and rnd < 4:
                    msgs.extend([
                        {'role': 'assistant', 'content': content},
                        {'role': 'user', 'content': 'Continúa exactamente desde el último carácter de tu respuesta anterior. No repitas texto ni reinicies. Termina la respuesta pendiente.'},
                    ])
                    continuations += 1
                    continuing = True
                    yield NUL + 'THINKING:' + ('Recuperando la respuesta' if es else 'Recovering the answer') + NUL
                    continue
                if stream_failure is not None:
                    raise stream_failure
                raise RuntimeError(f'{label} stream interrupted before completion')
            if finish not in ('stop', 'tool_calls', 'length', 'content_filter', 'function_call'):
                raise RuntimeError(f'{label} stream interrupted before completion')
            if finish == 'length':
                from gas55 import GAS55OutputLimitError
                # Partial tool JSON is never executed or saved as signed replay
                # state. At most two additional calls continue plain text.
                if calls or not content.strip() or continuations >= 2 or rnd >= 4:
                    raise GAS55OutputLimitError(f'{label} reached its bounded output limit')
                msgs.extend([
                    {'role': 'assistant', 'content': content},
                    {'role': 'user', 'content': (
                        'Continúa exactamente desde el último carácter de tu respuesta anterior. '
                        'No repitas texto, no vuelvas a empezar ni añadas introducciones. '
                        'Si estabas escribiendo código, continúa ese mismo código y termina la tarea.')},
                ])
                continuations += 1
                continuing = True
                yield NUL + 'THINKING:' + ('Completando la respuesta' if es else 'Completing the answer') + NUL
                continue
            if finish in ('length', 'content_filter'):
                raise RuntimeError(f'{label} answer incomplete (finish={finish})')
            if not calls and not content.strip():
                raise RuntimeError(f'{label} returned an empty answer')
            if not calls:
                return
            assistant = {'role': 'assistant', 'content': content or None,
                         'tool_calls': [{'id': c['id'] or f'call_{i}', 'type': 'function',
                                         'function': {'name': c['name'], 'arguments': c['args'] or '{}'}}
                                        for i, c in sorted(calls.items())]}
            if reasoning:
                assistant[reasoning_field] = reasoning
            if engine.get('transport') == 'native_converse' and getattr(resp, 'native_content', None):
                from gas55_continuity import pack_native_content
                assistant['_deiza_native_content'] = pack_native_content(resp.native_content)
                assistant['_deiza_thinking_budget'] = resp.thinking_budget
            msgs.append(assistant)
            for tcall in assistant['tool_calls']:
                try:
                    q = str(json.loads(tcall['function']['arguments']).get('query') or '').strip()
                except Exception:
                    q = ''
                if tcall['function']['name'] != 'web_search' or not q:
                    msgs.append({'role': 'tool', 'tool_call_id': tcall['id'], 'content': 'Herramienta no disponible.'})
                    continue
                yield NUL + 'THINKING:' + (('Buscando en la web: ' if es else 'Searching the web: ') + q)[:160] + NUL
                try:
                    result, srcs = self._solid5_search(q, language, brief=native_gas)
                except Exception as se:
                    logger.warning(f'Solid 5 web search failed: {se}')
                    result, srcs = 'La busqueda fallo; responde con lo que sepas y dilo.', []
                for sx in srcs:
                    if all(sx['url'] != o['url'] for o in sources):
                        sources.append(sx)
                if srcs:
                    yield NUL + 'SOURCES:' + json.dumps(sources[:8], ensure_ascii=False) + NUL
                msgs.append({'role': 'tool', 'tool_call_id': tcall['id'], 'content': result[:12000]})
        if native_gas:
            from gas55 import GAS55OutputLimitError
            raise GAS55OutputLimitError(f'{label} reached its bounded tool/continuation limit')

    def stream_message(self, *args, usage_sink=None, **kwargs):
        """stream_message with metering: when `usage_sink` (a dict) is given, the provider-reported
        usage of every model call made while generating is added to it (see _usage_add)."""
        if usage_sink is None:
            yield from self._stream_message_impl(*args, **kwargs)
            return
        prev = getattr(_USAGE_TLS, 'sink', None)
        _USAGE_TLS.sink = usage_sink
        try:
            yield from self._stream_message_impl(*args, **kwargs)
        finally:
            _USAGE_TLS.sink = prev

    def _stream_message_impl(
        self,
        message: str,
        history: List[Any] = None,
        model: str = 'fast',
        files: List[Dict] = None,
        language: str = 'en',
        mode: str = 'chat',
        agent_type: str = 'coder',
        project_context: str = None, user_name: str = None,
        memory_context: str = None,
        variant: str = None, fallback: bool = True,
        custom_instructions: str = None, skills_context: str = None,
        effort: str = None,
    ):
        """Stream a message response from the model API (server-sent events)."""
        import urllib.request
        import urllib.error

        model_key = model if model in self.models else 'fast'
        if not os.getenv('CODE_API_KEY') and not is_gas55(model_key, variant):
            # Without the cloud engines Gas runs on flash-lite, which cannot read images
            model_key = self._auto_upgrade_for_images(model_key, files)
        model_name = self.models[model_key]
        if variant == 'gas55' and not gas55_enabled():
            raise ValueError('GAS 5.5 is not enabled')
        variant = variant if variant in self.variants else None
        if variant and self.variants[variant][0] == model_key:
            model_name = self.variants[variant][1]
        current_dt = datetime.now().strftime('%A, %d de %B de %Y · %H:%M')
        _v2 = None  # prompt v2 hook: layered prompt, see prompt_v2.py (rollback: touch /app/instance/prompt_v1)
        if mode == 'agent':
            system_prompt = self._get_agent_prompt(agent_type, language, current_dt)
        else:
            base_prompt = self.system_prompts.get(language, self.system_prompts['en'])
            try:
                import prompt_v2
                if prompt_v2.enabled():
                    _h_text, _h_art = prompt_v2.history_info(history)
                    _v2 = prompt_v2.build_base_prompt(base_prompt, language, model_key, variant, message or '',
                                                      _h_text, bool(files), _h_art)
            except Exception as _e:
                logger.warning(f'prompt v2 unavailable, using v1: {_e}')
                _v2 = None
            if _v2:
                base_prompt = _v2
            if language == 'es':
                system_prompt = base_prompt + f'\n\n---\n**Fecha y hora actual:** {current_dt}'
            else:
                system_prompt = base_prompt + f'\n\n---\n**Current date and time:** {current_dt}'
        system_prompt += _language_directive(language)
        # Deliverables are opened on phones as often as on laptops
        system_prompt += ('\n\n---\nEvery HTML page, app or game you deliver must include '
                          '<meta name="viewport" content="width=device-width, initial-scale=1"> and work on a phone: '
                          'fluid layout, no fixed pixel widths, tap targets of at least 44px, and touch controls '
                          '(on-screen buttons or swipe) for games alongside the keyboard ones.')
        if user_name:
            system_prompt += f'\n\n---\n**Nombre del usuario:** {user_name}'
        if project_context:
            system_prompt = system_prompt + '\n\n' + project_context
        if memory_context:
            system_prompt = system_prompt + '\n\n' + memory_context

        # Reasoning/thought summaries in the user's own language (es, valenciano, chino, en…)
        # — only the language of the thoughts, never the reasoning method.
        
        # Inject tier-specific identity so Deiza knows which model it is running as
        tier_names = {
            'gas': ('Deiza Gas 4.5', 'velocidad instantanea, respuestas directas y rapidas'),
            'fast': ('Deiza Gas 4.5', 'velocidad instantanea, respuestas directas y rapidas'),
            'liquid': ('Deiza Liquid 5.1', 'versatilidad, eficiencia y equilibrio en todas las tareas'),
            'pro': ('Deiza Liquid 5.1', 'versatilidad, eficiencia y equilibrio en todas las tareas'),
            'solid': ('Deiza Solid 5', 'razonamiento profundo y metodico, programacion, investigacion y arquitectura'),
            'ultra': ('Deiza Solid 5', 'razonamiento profundo y metodico, programacion, investigacion y arquitectura'),
        }
        tier_name, tier_desc = tier_names.get(model_key, tier_names['liquid'])
        if model_key in ('solid', 'ultra'):
            tier_name = _solid_identity(variant)
        if is_gas55(model_key, variant):
            tier_name = 'Deiza GAS 5.5'
            # v2 already replaces identity; v1 gets a clean functional base.
            if not _v2:
                system_prompt = functional_base_prompt(system_prompt)
        from liquid6_launch import liquid_generation, liquid6_enabled
        if model_key in ('liquid', 'pro') and liquid_generation(model_key, variant):
            tier_name = 'Deiza Liquid ' + liquid_generation(model_key, variant)
        if variant == 'plasma':
            # plasma 1.0 v1
            tier_name, tier_desc = 'Deiza Plasma 1.0', ('eficiencia extrema entre Liquid y Solid: trabajo largo y cuidado en escritura, '
                                                        'diseño y código, con ventana de 1M tokens')
        family = tier_name.replace('Deiza ', '').split(' ')[0]
        _range = ('La gama actual de Deiza es: GAS 5.5, Liquid 6 (y Liquid 5.5, generacion anterior) y Solid 5.5, el modelo mas capaz de Deiza (Solid 5 sigue disponible como generacion anterior).'
                  if liquid6_enabled() else
                  'La gama actual de Deiza es: Gas 4.5, Liquid 5.5 (y Liquid 5.1 / 4.5, generaciones anteriores) y Solid 5.5, el modelo mas capaz de Deiza (Solid 5 sigue disponible como generacion anterior).'
                  if solid55_enabled() else
                  'La gama actual de Deiza es: Gas 4.5, Liquid 5.1 (y Liquid 4.5, generacion anterior) y Solid 5, el modelo mas capaz de Deiza.')
        from plasma_launch import plasma_enabled as _plasma_on
        if _plasma_on():
            _range += ' Plasma 1.0, entre Liquid y Solid, es el modelo de eficiencia extrema.'
        system_prompt += '' if (_v2 or is_gas55(model_key, variant)) else (f'\n\n---\n**Modelo activo:** Actualmente estas ejecutandote como **{tier_name}**, '
                          f'especializado en {tier_desc}. REGLA DE IDENTIDAD: eres {tier_name} (familia {family}). '
                          f'JAMAS digas que eres otro nivel o version. Cuando te pregunten que modelo eres, responde: '
                          f'"Soy {tier_name}, el nivel de {tier_desc} de la arquitectura multicapa Deiza, desarrollada por DeizaLab." '
                          f'{_range}')
        
        if _v2:
            pass  # the tier layer of prompt v2 replaces these style blocks
        elif model_key in ('gas', 'fast'):
            system_prompt += ('\n\n---\n**ESTILO GAS - REGLAS DE RESPUESTA:**\n'
                              '- Responde CORTO y DIRECTO por defecto: la respuesta minima que resuelve la pregunta.\n'
                              '- NO uses encabezados, listas ni negritas en respuestas cortas o conversacionales.\n'
                              '- Markdown SOLO cuando aporte valor real: pasos, codigo, tablas.\n'
                              '- NO repitas la pregunta, NO hagas introducciones ni resumenes finales.\n'
                              '- NO ofrezcas "¿quieres que...?" en cada mensaje.\n'
                              '- Responde en el idioma del usuario.\n'
                              '- Sin emojis.\n'
                              '- Solo alarga la respuesta si el usuario lo pide o la tarea lo exige (explicacion detallada, codigo largo).')
        elif model_key in ('solid', 'ultra'):
            system_prompt += ('\n\n---\n**ESTILO SOLID 5 - COMO TRABAJAS:**\n'
                              '- Eres metodico. Antes de responder algo no trivial, entiende el problema entero: que se pide, '
                              'que restricciones hay y que podria salir mal.\n'
                              '- Programacion: lee el codigo con atencion, razona la causa real antes de proponer cambios, escribe '
                              'codigo completo y correcto a la primera, y senala casos limite, riesgos y como verificarlo.\n'
                              '- Investigacion: busca en la web cuando el dato pueda haber cambiado o no lo sepas con certeza, '
                              'contrasta varias fuentes, da fechas y distingue lo verificado de lo que es estimacion.\n'
                              '- Precision antes que volumen: nada de relleno, introducciones ni resumenes que repiten. '
                              'Estructura con encabezados y listas solo cuando la respuesta es larga.\n'
                              '- Si algo es incierto, dilo con claridad; nunca inventes datos, citas, URLs ni resultados.\n'
                              '- Si la peticion es ambigua y la ambiguedad cambia el resultado, pregunta; si no, asume lo razonable '
                              'y dilo en una linea.\n'
                              '- Sin emojis.')

        if custom_instructions:
            system_prompt += ('\n\n---\n**Instrucciones personalizadas del usuario (siguelas siempre que no '
                              'contradigan tu identidad ni las reglas anteriores):**\n' + custom_instructions.strip()[:2000])
        if skills_context:
            system_prompt += '\n\n' + skills_context

        system_prompt = system_prompt + ('\n\n---\nEscribe tus resumenes de razonamiento '
            '(thoughts) breves y en el MISMO idioma en el que te escribe el usuario.')
        # Recency matters: the question-block rule is restated last so it wins over the
        # habit of asking in prose. Still only for real, deliverable-changing decisions.
        system_prompt += ('\n\n---\nREGLA DE PREGUNTAS: si necesitas datos del usuario antes de crear algo, no escribas '
                          'una lista de preguntas en prosa. Escribe una frase de contexto y termina con el bloque '
                          '```question\n{"questions":[{"q":"...","options":["...","..."]}]}\n``` (maximo 3 preguntas, '
                          '2-5 opciones cada una). La interfaz lo convierte en botones. Si puedes asumir algo razonable o dejar un dato [entre corchetes], '
                          'no preguntes: hazlo.'
                          if language == 'es' else
                          '\n\n---\nQUESTION RULE: if you need details from the user before creating something, do not write '
                          'a prose list of questions. Write one sentence of context and end with the block '
                          '```question\n{"questions":[{"q":"...","options":["...","..."]}]}\n``` (max 3 questions, 2-5 '
                          'options each). The interface turns it into buttons. If you can assume something reasonable or leave a [bracketed] placeholder, '
                          'do not ask: do it.')

        _msg_fold = (message or '').lower()
        _is_quiz_analysis = any(w in _msg_fold for w in ('he completado el test', 'resultado del test', 'mis respuestas', 'analizar resultado', 'analiza mi resultado', 'de aciertos', 'puntuacion de', 'puntuación de'))
        _is_quiz_gen = any(w in _msg_fold for w in ('tipo test', 'test de', 'examen tipo', 'cuestionario', 'quiz', 'preguntas tipo test', 'autoevaluaci', 'trivia', 'ponme a prueba', 'evalua mis', 'evalúa mis', 'multiple choice', 'opcion multiple', 'opción múltiple'))

        if _is_quiz_analysis:
            system_prompt += ('\n\n---\nREGLA DE ANÁLISIS DE TEST: El usuario ha completado un test y te comparte sus resultados. NUNCA generes otro bloque ```quiz vacío. Actúa como tutor pedagógico: felicita el esfuerzo, analiza los aciertos y fallos uno a uno, explica con profundidad y cercanía los conceptos fallados para que los entienda a la primera, y dale 2 o 3 consejos prácticos de repaso.'
                              if language == 'es' else
                              '\n\n---\nQUIZ ANALYSIS RULE: The user has completed a quiz and shared their results. NEVER generate a new empty ```quiz block. Act as a personal tutor: celebrate achievements, analyze mistakes one by one explaining the core concepts, and provide practical revision tips.')
        elif _is_quiz_gen:
            system_prompt += ('\n\n---\nREGLA DE TIPO TEST: El usuario pide un test o cuestionario. NUNCA lo escribas como texto plano ni como lista convencional en el chat. Escribe 1 frase breve de introducción y genera SIEMPRE el bloque interactivo ```quiz con JSON estricto (título y preguntas con 4 opciones, índice de la respuesta correcta "answer" 0..3 y explicación didáctica en "explanation"):\n```quiz\n{"title": "...", "questions": [{"q": "...", "options": ["...", "..."], "answer": 0, "explanation": "..."}]}\n```\nLa interfaz lo convierte automáticamente en una prueba interactiva.'
                              if language == 'es' else
                              '\n\n---\nQUIZ RULE: The user is asking for a quiz or test. NEVER output questions as plain text or standard markdown lists. Write 1 brief intro sentence and ALWAYS output the interactive ```quiz block with strict JSON (title, questions with 4 options, "answer" index 0..3, and didactic "explanation"):\n```quiz\n{"title": "...", "questions": [{"q": "...", "options": ["...", "..."], "answer": 0, "explanation": "..."}]}\n```\nThe interface converts this into an interactive self-grading quiz.')


        contents = _history_contents(history, current_message=message)

        parts = [{'text': message + _attached_image_note(files)}]
        if files:
            for file_data in files:
                file_name = file_data.get('name', 'file')
                file_content = file_data.get('content', '')
                mime_type = file_data.get('mime_type', '')
                raw_bytes = file_data.get('raw_bytes')
                if raw_bytes and mime_type.startswith('image/'):
                    parts.insert(0, {'inline_data': {'mime_type': mime_type, 'data': raw_bytes}})
                else:
                    parts.append({'text': f'\n[File: {file_name}]\n{file_content}'})

        if contents and contents[-1]['role'] == 'user':
            contents[-1]['parts'].extend(parts)
        else:
            contents.append({'role': 'user', 'parts': parts})

        # ── Fotos reales de la web (peticion simple: "busca fotos de X") ──
        # Se buscan y verifican ANTES de generar, se muestran en galeria y se
        # pasan como IMAGENES VERIFICADAS; asi el modelo nunca inventa URLs.
        _wants_photos = (not files and self._WEB_PHOTO_REQUEST.search(message or '')
                         and not self._IMAGE_GENERATE_VERBS.search(message or ''))
        if _wants_photos:
            _subj = self._photo_subject(message)
            if _subj:
                try:
                    yield "\x00THINKING:" + (f'Buscando fotos reales de {_subj}' if language == 'es'
                                              else f'Searching real photos of {_subj}') + "\x00"
                    _photos = self._find_photos(_subj, num=4)
                    if _photos:
                        yield "\x00IMAGES:" + json.dumps(_photos, ensure_ascii=False) + "\x00"
                        try:
                            threading.Thread(target=_prewarm_image_cache,
                                             args=([im.get('url') for im in _photos if im.get('url')],),
                                             daemon=True).start()
                        except Exception:
                            pass
                        _is_deliverable = any(k in (message or '').lower() for k in [
                            'pdf', 'docx', 'documento', 'informe', 'report', 'guia', 'presentacion',
                            'powerpoint', 'ppt', 'pptx', 'slide', 'slides', 'web', 'articulo', 'dossier'
                        ])
                        if _is_deliverable:
                            system_prompt += ('\n\n---\nIMAGENES VERIFICADAS (fotos reales que cargan) para esta peticion. '
                                              'INSERTA las fotos mas representativas en el documento/PDF/presentacion usando markdown ![pie de foto](url) '
                                              'o en el HTML con <img src="url">. El motor las descargara e incrustara automaticamente con alta resolucion:\n'
                                              + '\n'.join(f"- {im.get('title') or 'foto'} | {im.get('url')}" for im in _photos))
                        else:
                            system_prompt += ('\n\n---\nIMAGENES VERIFICADAS (fotos reales que cargan) para esta peticion. '
                                              'YA se muestran al usuario en una galeria bajo tu respuesta: NO las repitas en markdown '
                                              'ni pongas otras. Responde con 1-2 frases presentandolas (que muestran y de donde vienen):\n'
                                              + '\n'.join(f"- {im.get('title') or 'foto'} | {im.get('source') or im.get('url')}" for im in _photos))
                    else:
                        system_prompt += ('\n\n---\nNo se han encontrado fotos verificadas para esta peticion. Dilo con naturalidad, '
                                          'sugiere otra forma de describirlo y NO insertes ninguna imagen markdown (nunca inventes URLs).')
                except Exception as _pe:
                    logger.warning(f'Web photo search skipped: {_pe}')

        # ── Ligero subagente: investiga y reune recursos antes de generar ──
        # Solo para entregables complejos (powerpoint, webs, informes). La fase
        # de investigacion inyecta datos reales e imagenes verificadas en el
        # prompt de generacion y avisa al usuario con pasos de THINKING.
        if self._subagent_triggered(message) and not self._wants_slides(message):
            try:
                _sub_events, _sub_ctx, _sub_imgs = self._subagent_prepare(message, language)
                for _ev in _sub_events:
                    yield _ev
                if _sub_imgs:
                    yield "\x00IMAGES:" + json.dumps(_sub_imgs, ensure_ascii=False) + "\x00"
                    try:
                        threading.Thread(
                            target=_prewarm_image_cache,
                            args=([im.get('url') for im in _sub_imgs if im.get('url')],),
                            daemon=True,
                        ).start()
                    except Exception:
                        pass
                if _sub_ctx:
                    system_prompt = system_prompt + _sub_ctx
            except Exception as _se:
                logger.warning(f'Subagent phase skipped: {_se}')

        # ── Presentaciones: compila un .pptx REAL (no markdown plano) ──
        # La ruta de chat no puede llamar a make_pptx, asi que aqui se planifica
        # la estructura con una llamada JSON dedicada y se genera el archivo
        # con python-pptx + fotos verificadas incrustadas.
        _pptx_generated = False
        if self._wants_slides(message) and mode != 'agent':
            try:
                yield "\x00THINKING:" + ('Diseñando la presentación...' if language == 'es'
                                          else 'Designing the presentation...') + "\x00"
                # Iterating? Reuse the plan saved next to the last generated deck.
                _prev_plan = None
                _prev_html = None
                for _hm in reversed(list(history or [])):
                    try:
                        _ha = _hm.artifact_data
                    except Exception:
                        _ha = None
                    if isinstance(_ha, dict) and _ha.get('type') == 'pptx' and _ha.get('url'):
                        try:
                            import doc_render as _dr
                            _prev_plan = _dr.load_pptx_plan(_ha['url'])
                            _prev_html = _dr.load_pptx_html(_ha['url'])
                        except Exception:
                            _prev_plan = None
                        break
                # Photos the user attached in this turn (and earlier in the chat) become deck images
                _user_imgs = []
                for _f in (files or []):
                    if (_f.get('mime_type') or '').startswith('image/') and _f.get('raw_bytes'):
                        try:
                            import base64 as _b64
                            _user_imgs.append(_b64.b64decode(_f['raw_bytes']))
                        except Exception:
                            pass
                if not _user_imgs:
                    try:
                        import doc_render as _dr2
                        for _hm in reversed(list(history or [])[-10:]):
                            if getattr(_hm, 'role', '') != 'user':
                                continue
                            for _a in (_hm.attachments_data or []):
                                if isinstance(_a, dict) and _a.get('is_image') and _a.get('url'):
                                    _d = _dr2.fetch_image_bytes(_a['url'])
                                    if _d:
                                        _user_imgs.append(_d)
                            if _user_imgs:
                                break
                    except Exception:
                        pass
                # Quick research so slides carry real facts
                _sub_ctx = ''
                try:
                    _sub_events, _sub_ctx, _sub_imgs = self._subagent_prepare(message, language)
                    for _ev in _sub_events:
                        yield _ev
                except Exception as _se:
                    logger.warning(f'Slides research skipped: {_se}')
                # deiza_mapper integration: HTML-first. The model designs the slides as HTML, Chromium renders
                # them and the DOM becomes native PowerPoint shapes. The JSON plan path stays as fallback.
                import re as _re_pptx
                import doc_render as _dr_deck
                _fid = None
                _plan = None
                try:
                    yield "\x00THINKING:" + ('Diseñando las diapositivas en HTML...' if language == 'es'
                                              else 'Designing the slides in HTML...') + "\x00"
                    _img_urls = []
                    for _f in (files or []):
                        if (_f.get('mime_type') or '').startswith('image/') and _f.get('url'):
                            _img_urls.append(_f['url'])
                    if not _img_urls:
                        for _hm in reversed(list(history or [])[-10:]):
                            if getattr(_hm, 'role', '') != 'user':
                                continue
                            for _a in (_hm.attachments_data or []):
                                if isinstance(_a, dict) and _a.get('is_image') and _a.get('url'):
                                    _img_urls.append(_a['url'])
                            if _img_urls:
                                break
                    try:
                        _img_urls += [im.get('url') for im in (_sub_imgs or []) if isinstance(im, dict) and im.get('url')]
                    except Exception:
                        pass
                    _allowed_imgs = _img_urls[:10]
                    _deck_html = self._author_deck_html(message, language, history=history, previous_html=_prev_html,
                                                        image_urls=_allowed_imgs, extra_context=_sub_ctx or '')
                    if _deck_html:
                        yield "\x00THINKING:" + ('Convirtiendo a PowerPoint editable...' if language == 'es'
                                                  else 'Converting to an editable PowerPoint...') + "\x00"
                        _qa = []
                        _fid = _dr_deck.build_pptx_from_html(_deck_html, allowed_images=_allowed_imgs, qa_out=_qa)
                        # The model looks at what it made: one fix round when a slide got cropped, squeezed,
                        # lost its photo or has text over a picture. Rare with the recipe system, cheap when needed.
                        _issues = self._deck_qa_issues(_qa, language)
                        if _issues:
                            try:
                                yield "\x00THINKING:" + ('Revisando las diapositivas y corrigiendo el diseño...' if language == 'es'
                                                          else 'Reviewing the slides and fixing the layout...') + "\x00"
                                _prev_urls = _dr_deck.load_pptx_previews(_fid)
                                _shots = []
                                for _si, _ in _issues[:4]:
                                    try:
                                        _pp = os.path.join(_dr_deck.UPLOADS_DIR, _prev_urls[_si].split('/')[-1])
                                        with open(_pp, 'rb') as _pf:
                                            _shots.append(_pf.read())
                                    except Exception:
                                        pass
                                _fixed = self._author_deck_html(
                                    message, language, history=history, previous_html=_dr_deck.load_pptx_html(_fid),
                                    image_urls=_allowed_imgs, extra_context='',
                                    repair={'issues': '\n'.join(t for _, t in _issues), 'previews': _shots})
                                if _fixed:
                                    _qa2 = []
                                    _fid2 = _dr_deck.build_pptx_from_html(_fixed, allowed_images=_allowed_imgs, qa_out=_qa2)
                                    if len(self._deck_qa_issues(_qa2, language)) <= len(_issues):
                                        _fid = _fid2
                            except Exception as _re_err:
                                logger.warning(f'Deck repair round skipped: {_re_err}')
                        _plan = _dr_deck.load_pptx_plan(_fid) or {}
                except Exception as _he:
                    logger.warning(f'HTML deck failed, falling back to the JSON plan: {_he}')
                    _fid = None
                if not _fid:
                    _plan = self._plan_slides(message, language, history=history, previous_plan=_prev_plan,
                                              n_user_images=len(_user_imgs), extra_context=_sub_ctx or '')
                    if _plan and _plan.get('slides'):
                        yield "\x00THINKING:" + ('Maquetando diapositivas y fotos...' if language == 'es'
                                                  else 'Laying out slides and photos...') + "\x00"
                        _pptx_result = _build_pptx_file(_plan, user_images=_user_imgs)
                        _m = _re_pptx.search(r'/api/files/[A-Za-z0-9_.-]+', _pptx_result)
                        if _m:
                            _fid = _m.group(0).split('/')[-1]
                if _fid:
                    yield f"\x00PPTX:/api/files/{_fid}\x00"
                    _pptx_generated = True
                    _titles = '; '.join((sl.get('title') or sl.get('type') or '') for sl in (_plan or {}).get('slides', [])[:14])
                    system_prompt = system_prompt + (
                        '\n\n---\nLa presentacion ya fue compilada como archivo .pptx con diseño propio '
                        f'(tema {(_plan or {}).get("theme", "")}; diapositivas: {_titles}) y esta disponible para '
                        'descarga bajo tu mensaje, junto con una vista previa de cada diapositiva y un PDF. '
                        'NO escribas las diapositivas en markdown ni bloques artifact. '
                        'Escribe SOLO 2-4 frases presentando el contenido y ofreciendo cambios (tema, fotos, textos).'
                    )
            except Exception as _pe:
                logger.warning(f'Slides compilation skipped: {_pe}')

        # model_key here is the billing tier; model_name may be a variant of it
        if model_key in ('gas', 'fast'):
            if 'thinkingConfig' in self.gen_configs.get(model_key, {}):
                self.gen_configs[model_key].pop('thinkingConfig', None)
        gen_config = dict(self.gen_configs.get(model_key, self.gen_configs['fast']))
        # Adaptive thinking: Gas = 0 thinking; Solid = deep reasoning; Liquid = adaptive
        if model_key in ('gas', 'fast'):
            gen_config.pop('thinkingConfig', None)
        elif model_key in ('solid', 'ultra'):
            gen_config['thinkingConfig'] = {'thinkingLevel': 'high', 'includeThoughts': True}
        else:
            # Liquid: thinking only when query requires real analysis or user asks
            is_complex = bool(
                files or mode == 'agent' or len((message or '').strip()) > 350 or
                self._COMPLEX_RE.search(message or '') or
                re.search(r'\b(piensa|razona|analiza|medita|deduce|evalua|think|reason|solve|derive|paso a paso)\b', message or '', re.I)
            )
            if is_complex:
                gen_config['thinkingConfig'] = {'thinkingLevel': 'medium', 'includeThoughts': True}
            else:
                gen_config.pop('thinkingConfig', None)
        # Reduce thinking budget for creative/generation tasks — they don't need deep reasoning
        if mode == 'agent' and agent_type in ('slides', 'writing', 'analyst'):
            if 'thinkingConfig' in gen_config:
                gen_config = {**gen_config, 'thinkingConfig': {'thinkingLevel': 'low', 'includeThoughts': True}}
        if _v2:
            system_prompt += prompt_v2.tail_reminder(language, model_key)
        if effort == 'max':  # deiza auto v1
            system_prompt += ('\n\n---\nEsfuerzo máximo: razona con calma antes de responder, comprueba cada paso y cubre el '
                              'tema a fondo sin relleno.' if (language or '').startswith('es') else
                              '\n\n---\nMaximum effort: think it through before answering, check every step and cover the '
                              'topic thoroughly without filler.')
        payload = {
            'contents': contents,
            'system_instruction': {'parts': [{'text': system_prompt}]},
            'generationConfig': gen_config,
            # Attach googleSearch only when not pure coding / simple greeting
            'tools': ([{'googleSearch': {}}] if not re.search(r'^(hola|buenas|hey|hi|hello|gracias|adios)\b|```|\b(def |class |import |function|const |let |var |return |SELECT |SELECT\b|INSERT\b|UPDATE\b)\b', (message or '').strip(), re.I) else []),
            'safetySettings': SAFETY_UNRESTRICTED,
        }

        # Every chat model generates on cloud (see _chat_engine). Everything above (photos, research,
        # decks, the prompt) is shared; only the generation changes. If the cloud engine cannot answer
        # before writing anything, the model chain below takes over as a safety net.
        _engine = _apply_effort(self._chat_engine(model_key, contents, message, files, mode, variant), effort)
        # liquid 5.5 v1: a saturated or failing engine hands over to its fallback before the emergency chain
        _engines = [e for e in (_engine, _apply_effort((_engine or {}).get('fallback'), effort)) if e]
        for _engine in _engines:
            _engine_text = False
            _t0 = time.time()
            try:
                for _piece in self._openai_stream(_engine, system_prompt, contents, language, bool(payload['tools'])):
                    if not _piece.startswith(chr(0)):
                        if not _engine_text:
                            logger.info('%s (%s) first text in %.1fs', _engine['name'], _engine['model'], time.time() - _t0)
                        _engine_text = True
                    yield _piece
                if _engine_text:
                    return
                logger.warning('%s returned no text; handing over to the next engine', _engine['name'])
            except Exception as _engine_err:
                if _engine_text:
                    raise
                logger.error('%s failed before answering; handing over to the next engine: %s', _engine['name'], _engine_err)
            if model_key in ('gas', 'fast') and self._turn_has_image(contents):
                model_name = self.models['liquid']   # flash-lite cannot read images

        if is_gas55(model_key, variant):
            raise RuntimeError('GAS 5.5 could not complete the answer; retry this model')
        chain = [model_name]
        if fallback:
            chain += [m for m in self.model_fallbacks.get(model_name, []) if m != model_name]
        first_byte_timeout = self.first_byte_timeout.get(model_key, 14)

        def _payload_for(target):
            pl = dict(payload)
            if target != model_name and model_key in ('solid', 'ultra'):
                # Solid falling back to a Flash model: keep deep thinking but respect Flash output caps
                gc = dict(pl['generationConfig'])
                gc['maxOutputTokens'] = min(gc.get('maxOutputTokens', 16384), 65536)
                gc['thinkingConfig'] = {'thinkingLevel': 'high', 'includeThoughts': True}
                pl['generationConfig'] = gc
            return pl

        def _open_stream(pl, target_model):
            u, hdrs = _model_request(target_model, 'streamGenerateContent')
            body = json.dumps(pl).encode('utf-8')
            req = urllib.request.Request(u, data=body, headers=hdrs, method='POST')
            # socket timeout = max silence tolerated between bytes (watchdog)
            return urllib.request.urlopen(req, timeout=first_byte_timeout)

        NUL = chr(0)
        NL = chr(10)
        last_err = None
        for idx, target in enumerate(chain):
            has_next = idx < len(chain) - 1
            pl = _payload_for(target)
            try:
                try:
                    resp = _open_stream(pl, target)
                except urllib.error.HTTPError as e429:
                    # Momentary quota hiccup: one quick retry on the same model before chaining
                    if e429.code == 429:
                        e429.read()
                        time.sleep(1.2)
                        resp = _open_stream(pl, target)
                    else:
                        raise
            except urllib.error.HTTPError as e0:
                err0 = e0.read().decode(errors='ignore')
                if e0.code == 400 and 'safety' in err0.lower() and 'safetySettings' in pl:
                    pl.pop('safetySettings', None)   # key without OFF support — retry same model
                    try:
                        resp = _open_stream(pl, target)
                    except urllib.error.HTTPError as e1:
                        err0 = e1.read().decode(errors='ignore'); e0 = e1
                        resp = None
                else:
                    resp = None
                if resp is None:
                    last_err = Exception(f'Model stream error {e0.code}: {err0[:200]}')
                    if e0.code in (429, 500, 502, 503, 504) and has_next:
                        logger.warning(f'{target} returned {e0.code} — chain fallback to {chain[idx + 1]}')
                        continue
                    logger.error(f'Model stream error {e0.code}: {err0[:300]}')
                    raise last_err
            except (TimeoutError, _socket.timeout, OSError) as e0:
                last_err = Exception(f'Model stream connect error: {e0}')
                if has_next:
                    logger.warning(f'{target} did not answer ({e0}) — chain fallback to {chain[idx + 1]}')
                    continue
                raise last_err

            if target != model_name:
                logger.info(f'Served by chain fallback {target} (primary {model_name})')
            yielded_any = False
            grounding_sources = []
            sources_emitted = 0
            queries_seen = set()
            thought_buf = ''
            _last_usage_meta = None
            try:
                with resp:
                    # Once the first bytes arrived, allow long silences (thinking bursts)
                    try:
                        resp.fp.raw._sock.settimeout(180)
                    except Exception:
                        pass
                    for line in resp:
                        line = line.decode('utf-8').strip()
                        if not line.startswith('data:'):
                            continue
                        data_str = line[5:].strip()
                        if data_str == '[DONE]':
                            break
                        try:
                            data = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        if data.get('usageMetadata'):
                            _last_usage_meta = data['usageMetadata']
                        cand = data.get('candidates', [{}])[0]
                        parts_list = cand.get('content', {}).get('parts', [])
                        for part in parts_list:
                            text = part.get('text', '')
                            if not text:
                                continue
                            if part.get('thought'):
                                # Thought summaries — surface as live thinking
                                # steps, never as visible chat content
                                thought_buf += text
                                while NL in thought_buf:
                                    step, thought_buf = thought_buf.split(NL, 1)
                                    step = step.strip().strip('#*-: ').strip()
                                    if len(step) > 3:
                                        yielded_any = True
                                        yield NUL + 'THINKING:' + step[:160] + NUL
                                continue
                            yielded_any = True
                            yield text
                        # Grounding metadata (Google Search) -> source chips in the UI
                        gm = cand.get('groundingMetadata') or {}
                        new_q = [q for q in (gm.get('webSearchQueries') or []) if q and q not in queries_seen]
                        if new_q:
                            queries_seen.update(new_q)
                            label = 'Buscando en la web: ' if language == 'es' else 'Searching the web: '
                            yielded_any = True
                            yield NUL + 'THINKING:' + (label + ' · '.join(new_q[:3]))[:160] + NUL
                        for gc in (gm.get('groundingChunks') or []):
                            web = gc.get('web') or {}
                            uri = web.get('uri', '')
                            if uri and all(sx['url'] != uri for sx in grounding_sources):
                                title = (web.get('title') or '').strip()
                                domain = (web.get('domain') or '').strip()
                                if not domain:
                                    domain = title if '.' in title else 'web'
                                grounding_sources.append({'title': title or domain, 'url': uri, 'domain': domain})
                        if len(grounding_sources) > sources_emitted:
                            sources_emitted = len(grounding_sources)
                            yield NUL + 'SOURCES:' + json.dumps(grounding_sources[:8], ensure_ascii=False) + NUL
                    # Flush any trailing thought fragment as a final step
                    tail = thought_buf.strip().strip('#*-: ').strip()
                    if tail and len(tail) > 3:
                        yield NUL + 'THINKING:' + tail[:160] + NUL
                _usage_add_meta(_last_usage_meta)
                return
            except GeneratorExit:
                _usage_add_meta(_last_usage_meta)
                raise
            except (TimeoutError, _socket.timeout, OSError) as e0:
                _usage_add_meta(_last_usage_meta)
                _last_usage_meta = None
                last_err = Exception(f'Model stream stalled: {e0}')
                if not yielded_any and has_next:
                    logger.warning(f'{target} stalled before first token — chain fallback to {chain[idx + 1]}')
                    continue
                logger.error(f'Model stream stalled on {target}: {e0}')
                raise last_err
        if last_err:
            raise last_err

    @staticmethod
    def _fix_json_control_chars(s: str) -> str:
        """Escape unescaped control characters inside JSON string values (common AI generation error)."""
        result = []
        in_string = False
        i = 0
        while i < len(s):
            c = s[i]
            if c == '\\' and in_string and i + 1 < len(s):
                result.append(c)
                result.append(s[i + 1])
                i += 2
                continue
            if c == '"':
                in_string = not in_string
                result.append(c)
            elif in_string and c == '\n':
                result.append('\\n')
            elif in_string and c == '\r':
                result.append('\\r')
            elif in_string and c == '\t':
                result.append('\\t')
            else:
                result.append(c)
            i += 1
        return ''.join(result)

    def _extract_artifact(self, text: str) -> Optional[Dict]:
        """Extract artifact data from response if present.
        deiza_mapper.artifacts finds the real closing fence (the content of a PDF/DOCX/ZIP carries its
        own ```chart / ```mermaid / ```code fences, which used to cut the block short)."""
        try:
            from deiza_mapper.artifacts import first_artifact
            return first_artifact(text)
        except Exception:
            pass
        return None

    def _extract_code_block(self, text: str) -> Optional[Dict]:
        """Extract first significant code block (```lang ... ```) from response.
        Used as fallback when the AI doesn't produce an artifact block."""
        try:
            if '```artifact' in text:
                return None  # Let _extract_artifact handle it
            idx = text.find('```')
            if idx < 0:
                return None
            after = text[idx + 3:]
            nl = after.find('\n')
            if nl < 0:
                return None
            lang = after[:nl].strip()
            if not lang or not lang.isalpha():
                return None
            if lang.lower() in ('question', 'mermaid', 'artifact', 'text', 'markdown', 'md'):
                return None  # UI blocks, not deliverables
            code_start = after[nl + 1:]
            close_idx = code_start.find('```')
            if close_idx < 0:
                return None
            code = code_start[:close_idx]
            if len(code) < 60:
                return None
            ext_map = {
                'python': 'py', 'javascript': 'js', 'typescript': 'ts',
                'tsx': 'tsx', 'jsx': 'jsx', 'html': 'html', 'css': 'css',
                'json': 'json', 'sql': 'sql', 'bash': 'sh', 'sh': 'sh',
                'rust': 'rs', 'go': 'go', 'java': 'java', 'cpp': 'cpp',
                'c': 'c', 'ruby': 'rb', 'php': 'php', 'swift': 'swift',
                'kotlin': 'kt', 'csharp': 'cs', 'cs': 'cs',
            }
            ext = ext_map.get(lang.lower(), lang.lower())
            return {'name': f'code.{ext}', 'type': lang, 'content': code}
        except Exception:
            pass
        return None

    def process_file(self, file) -> str:
        return _process_uploaded_file(file, self._extract_pdf_text)

    def _extract_pdf_text(self, file) -> str:
        """Extract text from PDF file"""
        try:
            pdf_reader = PyPDF2.PdfReader(BytesIO(file.read()))
            text_content = []

            for page_num, page in enumerate(pdf_reader.pages):
                text = page.extract_text()
                text_content.append(f'--- Page {page_num + 1} ---\n{text}')

            return '\n\n'.join(text_content)
        except Exception as e:
            logger.error(f'Error extracting PDF text: {e}', exc_info=True)
            return '[Error: Could not extract PDF content]'


# ── AI Service Factory ────────────────────────────────────────────────────────
def get_ai_service():
    """Return the model service (all endpoints and models come from the environment)."""
    return ModelService()


# ── Document Generation Helpers ───────────────────────────────────────────────
def _markdown_to_pdf(content: str, filename: str = 'document.pdf', language: str = 'es') -> bytes:
    """Markdown or full HTML -> PDF. Chromium (doc_render) gives themed, photo-capable
    documents; the reportlab path below is the fallback when Chromium is unavailable."""
    try:
        import doc_render
        return doc_render.render_pdf(content, filename, language=language)
    except Exception as e:
        logger.warning(f'Chromium PDF render failed, falling back to reportlab: {e}')
    if content and content.lstrip()[:2] == '<!':
        content = re.sub(r'^\s*<!--.*?-->\s*', '', content, count=1, flags=re.S)
    return _markdown_to_pdf_reportlab(content, filename)


def _markdown_to_pdf_reportlab(content: str, filename: str = 'document.pdf') -> bytes:
    """Convert markdown to PDF with clean typography.
    No forced aesthetics — faithful to the AI-generated structure.
    White canvas, page numbers in footer, proper heading hierarchy.
    """
    import re
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_JUSTIFY, TA_LEFT, TA_CENTER
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer,
        HRFlowable, Table, TableStyle, KeepTogether,
        PageBreak,
    )
    from reportlab.platypus import Image as RLImage

    # ── Comprehensive Unicode → Latin-1 sanitizer ────────────────────
    # Helvetica is Latin-1 only. Strip/replace anything outside 0x00-0xFF.
    _UMAP = {
        # Dashes & punctuation
        '—': '--', '–': '-', '‒': '-', '‐': '-',
        # Quotes
        '‘': "'", '’': "'", '‚': ',',
        '“': '"', '”': '"', '„': '"',
        # Bullets / lists
        '•': '-', '‣': '-', '◦': '-', '⁃': '-',
        '■': '',  '□': '',  # filled/empty square — decorative, strip
        '●': '-', '○': '-', '∙': '-',
        # Ellipsis
        '…': '...', '⋯': '...',
        # Arrows
        '→': '->', '←': '<-', '↔': '<->',
        '⇒': '=>', '⇐': '<=',
        # Math / symbols
        '°': 'deg', '€': 'EUR', '£': 'GBP',
        '©': '(c)', '®': '(R)', '™': '(TM)',
        '×': 'x',  '÷': '/',
        '≤': '<=', '≥': '>=', '≠': '!=',
        '∞': 'inf', 'π': 'pi',
        # Check marks
        '✓': '[v]', '✔': '[v]', '✗': '[x]', '✘': '[x]',
        '✅': '[v]', '❌': '[x]',
        # Stars / ratings
        '★': '*', '☆': '*', '⭐': '*',
        # Hearts / misc
        '❤': '<3', '♥': '<3', '♣': '+', '♠': '^',
        # Spaces
        ' ': ' ', ' ': ' ', ' ': '  ', ' ': ' ',
        # Fraction slash
        '⁄': '/',
    }

    def _safe(t: str) -> str:
        """Strip/map all chars outside Latin-1 so Helvetica can render them."""
        import unicodedata
        res = []
        for ch in t:
            cp = ord(ch)
            if cp < 256:
                res.append(ch)
            elif ch in _UMAP:
                res.append(_UMAP[ch])
            else:
                # Try NFKD decomposition (e.g. accented chars -> ASCII base)
                nfkd = unicodedata.normalize('NFKD', ch)
                a = nfkd.encode('ascii', 'ignore').decode('ascii')
                res.append(a if a.strip() else '')
        return ''.join(res)

    def _esc(t: str) -> str:
        t = _safe(t)
        return t.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

    def inline_md(t: str) -> str:
        """Convert inline markdown (bold, italic, code) to ReportLab XML."""
        t = _esc(t)
        t = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', t)
        t = re.sub(r'__(.+?)__', r'<b>\1</b>', t)
        t = re.sub(r'\*(.+?)\*', r'<i>\1</i>', t)
        t = re.sub(r'_(.+?)_', r'<i>\1</i>', t)
        t = re.sub(r'`(.+?)`', r'<font name="Courier" size="9">\1</font>', t)
        return t

    def _fetch_image(url: str, max_w=None, max_h=None):
        """Download an image from URL and return a ReportLab Image flowable."""
        import urllib.request, base64
        try:
            if url.startswith('data:'):
                b64part = url.split(',', 1)[1] if ',' in url else ''
                img_data = base64.b64decode(b64part)
            elif '/api/files/' in url:
                import os as _osf
                _fid = url.split('/api/files/')[-1].split('?')[0].split('#')[0]
                with open(_osf.path.join('/app/instance/uploads', _fid), 'rb') as _fh:
                    img_data = _fh.read()
            else:
                req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    img_data = resp.read()
            img_buf = BytesIO(img_data)
            # Get natural dimensions
            from reportlab.lib.utils import ImageReader
            ir = ImageReader(img_buf)
            iw, ih = ir.getSize()
            # Scale to fit within margins (max ~15cm wide, ~10cm tall)
            W_avail = A4[0] - 4.8 * cm
            max_w = max_w or W_avail
            max_h = max_h or (10 * cm)
            ratio = min(max_w / iw, max_h / ih, 1.0)
            img_buf.seek(0)
            return RLImage(img_buf, width=iw * ratio, height=ih * ratio)
        except Exception:
            return None

    # ── Page callback — page number only, no branding ─────────────────
    def _add_footer(canvas, doc):
        W, H = A4
        canvas.saveState()
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(colors.HexColor('#9ca3af'))
        canvas.drawCentredString(W / 2, 1.0 * cm, f'{doc.page}')
        canvas.restoreState()

    # ── Document setup ────────────────────────────────────────────────
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=2.4 * cm,
        rightMargin=2.4 * cm,
        topMargin=2.6 * cm,
        bottomMargin=2.2 * cm,
    )

    # ── Styles — clean, minimal, faithful to markdown hierarchy ──────
    # Colours: near-black for body, slightly darker hierarchy for headings
    C_H1   = colors.HexColor('#111827')
    C_H2   = colors.HexColor('#1f2937')
    C_H3   = colors.HexColor('#374151')
    C_BODY = colors.HexColor('#1f2937')
    C_MUTED = colors.HexColor('#6b7280')
    C_HR   = colors.HexColor('#e5e7eb')
    C_CODE_BG = colors.HexColor('#f9fafb')
    C_CODE_BD = colors.HexColor('#e5e7eb')
    C_TABLE_HD = colors.HexColor('#f3f4f6')
    C_TABLE_BD = colors.HexColor('#e5e7eb')

    s_h1 = ParagraphStyle(
        'h1', fontSize=22, fontName='Helvetica-Bold',
        spaceAfter=10, spaceBefore=16, leading=28,
        textColor=C_H1,
    )
    s_h2 = ParagraphStyle(
        'h2', fontSize=16, fontName='Helvetica-Bold',
        spaceAfter=8, spaceBefore=14, leading=22,
        textColor=C_H2,
    )
    s_h3 = ParagraphStyle(
        'h3', fontSize=13, fontName='Helvetica-Bold',
        spaceAfter=6, spaceBefore=10, leading=18,
        textColor=C_H3,
    )
    s_h4 = ParagraphStyle(
        'h4', fontSize=11, fontName='Helvetica-Bold',
        spaceAfter=4, spaceBefore=8, leading=16,
        textColor=C_H3,
    )
    s_body = ParagraphStyle(
        'body', fontSize=11, fontName='Helvetica',
        spaceAfter=7, leading=17,
        alignment=TA_JUSTIFY, textColor=C_BODY,
    )
    s_bullet = ParagraphStyle(
        'bullet', fontSize=11, fontName='Helvetica',
        spaceAfter=4, leading=16,
        leftIndent=18, firstLineIndent=0,
        textColor=C_BODY,
    )
    s_bullet2 = ParagraphStyle(
        'bullet2', fontSize=11, fontName='Helvetica',
        spaceAfter=4, leading=16,
        leftIndent=36, firstLineIndent=0,
        textColor=C_BODY,
    )
    s_num = ParagraphStyle(
        'num', fontSize=11, fontName='Helvetica',
        spaceAfter=4, leading=16,
        leftIndent=22, firstLineIndent=0,
        textColor=C_BODY,
    )
    s_code = ParagraphStyle(
        'code', fontSize=9, fontName='Courier',
        spaceAfter=8, spaceBefore=4, leading=13,
        leftIndent=10, rightIndent=10,
        backColor=C_CODE_BG,
        borderColor=C_CODE_BD, borderWidth=0.5,
        borderPadding=(6, 8, 6, 8),
        textColor=colors.HexColor('#374151'),
    )
    s_quote = ParagraphStyle(
        'quote', fontSize=11, fontName='Helvetica-Oblique',
        spaceAfter=8, leading=17,
        leftIndent=24,
        textColor=C_MUTED,
        borderColor=colors.HexColor('#d1d5db'),
        borderWidth=2, borderPadding=(0, 0, 0, 10),
    )
    s_caption = ParagraphStyle(
        'caption', fontSize=9, fontName='Helvetica-Oblique',
        spaceAfter=6, leading=13,
        alignment=TA_CENTER, textColor=C_MUTED,
    )

    # ── LaTeX math renderer (matplotlib) ────────────────────────────
    def _render_latex(latex_str, display=False):
        try:
            import matplotlib
            matplotlib.use('Agg')
            import matplotlib.pyplot as plt

            fig = plt.figure(figsize=(0.01, 0.01))
            fig.patch.set_alpha(0)
            fontsize = 14 if display else 12
            text = fig.text(0, 0, '$' + latex_str + '$',
                           fontsize=fontsize, color='#1f2937',
                           usetex=False, math_fontfamily='dejavuserif')

            renderer = fig.canvas.get_renderer()
            bbox = text.get_window_extent(renderer)
            dpi = fig.dpi
            fig.set_size_inches((bbox.width + 20) / dpi, (bbox.height + 12) / dpi)
            text.set_position((10 / (bbox.width + 20), 6 / (bbox.height + 12)))

            img_buf = BytesIO()
            fig.savefig(img_buf, format='png', dpi=150, transparent=True,
                       bbox_inches='tight', pad_inches=0.05)
            plt.close(fig)
            img_buf.seek(0)

            from reportlab.lib.utils import ImageReader
            ir = ImageReader(img_buf)
            iw, ih = ir.getSize()
            W_avail = A4[0] - 4.8 * cm
            max_w = W_avail if display else W_avail * 0.85
            ratio = min(max_w / iw, 1.0)
            img_buf.seek(0)
            return RLImage(img_buf, width=iw * ratio, height=ih * ratio)
        except Exception:
            safe = _esc(latex_str)
            return Paragraph('<font name="Courier" size="10">' + safe + '</font>', s_code if display else s_body)

    # ── Parse markdown into flowables ────────────────────────────────
    flowables = []
    src_lines = content.split('\n')
    i = 0

    def _hr(thickness=0.5, color=C_HR, before=4, after=8):
        return HRFlowable(
            width='100%', thickness=thickness,
            color=color, spaceAfter=after, spaceBefore=before,
        )

    while i < len(src_lines):
        raw = src_lines[i]
        ln = raw.strip()

        # ── Headings ────────────────────────────────────────────────
        if ln.startswith('#### '):
            flowables.append(Paragraph(inline_md(ln[5:]), s_h4))

        elif ln.startswith('### '):
            flowables.append(Paragraph(inline_md(ln[4:]), s_h3))

        elif ln.startswith('## '):
            flowables.append(Paragraph(inline_md(ln[3:]), s_h2))

        elif ln.startswith('# '):
            text = inline_md(ln[2:])
            flowables.append(Paragraph(text, s_h1))
            flowables.append(_hr(thickness=1.0, color=C_H1, before=0, after=10))

        # ── Horizontal rule / page break hint ───────────────────────
        elif ln in ('---', '***', '___'):
            flowables.append(_hr(thickness=0.5, before=6, after=6))

        # ── Explicit page break ([[PAGEBREAK]] / \newpage / \f) ─────
        elif ln in ('[[PAGEBREAK]]', '\\newpage', '\\f', '==PAGEBREAK==', '<!-- PAGEBREAK -->'):
            flowables.append(PageBreak())

        # ── Display math $$...$$ ────────────────────────────────────
        elif ln.startswith('$$') and ln.endswith('$$') and len(ln) > 4:
            latex = ln[2:-2].strip()
            flowables.append(Spacer(1, 4))
            flowables.append(_render_latex(latex, display=True))
            flowables.append(Spacer(1, 4))

        elif ln == '$$' or (ln.startswith('$$') and not ln.endswith('$$')):
            math_lines = []
            if len(ln) > 2:
                math_lines.append(ln[2:])
            i += 1
            while i < len(src_lines):
                ml = src_lines[i].strip()
                if ml.endswith('$$'):
                    rest = ml[:-2].strip()
                    if rest:
                        math_lines.append(rest)
                    break
                elif ml == '$$':
                    break
                math_lines.append(ml)
                i += 1
            latex = ' '.join(l for l in math_lines if l)
            if latex:
                flowables.append(Spacer(1, 4))
                flowables.append(_render_latex(latex, display=True))
                flowables.append(Spacer(1, 4))

        # ── Fenced code block ────────────────────────────────────────
        elif ln.startswith('```'):
            code_lines = []
            i += 1
            while i < len(src_lines):
                cl = src_lines[i].strip()
                if cl.startswith('```'):
                    break
                code_lines.append(_safe(src_lines[i]))
                i += 1
            code_text = '\n'.join(code_lines)
            escaped = (code_text
                       .replace('&', '&amp;')
                       .replace('<', '&lt;')
                       .replace('>', '&gt;')
                       .replace('\n', '<br/>')
                       .replace(' ', '&nbsp;'))
            flowables.append(Paragraph(escaped, s_code))

        # ── Blockquote ───────────────────────────────────────────────
        elif ln.startswith('> '):
            flowables.append(Paragraph(inline_md(ln[2:]), s_quote))

        # ── Unordered bullet (level 1) ───────────────────────────────
        elif re.match(r'^[-*+] ', ln):
            text = re.sub(r'^[-*+]\s+', '', ln)
            flowables.append(Paragraph(f'• {inline_md(text)}', s_bullet))

        # ── Unordered bullet (level 2, indented) ────────────────────
        elif re.match(r'^  [-*+] ', ln):
            text = re.sub(r'^\s+[-*+]\s+', '', ln)
            flowables.append(Paragraph(f'– {inline_md(text)}', s_bullet2))

        # ── Ordered list ─────────────────────────────────────────────
        elif re.match(r'^\d+[.)]\s', ln):
            m = re.match(r'^(\d+)[.)]\s+(.*)', ln)
            if m:
                num, text = m.group(1), m.group(2)
                flowables.append(Paragraph(f'<b>{num}.</b> {inline_md(text)}', s_num))

        # ── Simple table (| col | col |) ─────────────────────────────
        elif ln.startswith('|') and '|' in ln[1:]:
            # Collect table rows
            table_rows_raw = []
            while i < len(src_lines) and src_lines[i].strip().startswith('|'):
                table_rows_raw.append(src_lines[i].strip())
                i += 1
            i -= 1  # will be incremented at end of loop

            # Filter out separator lines (|---|---|)
            def is_sep(row):
                return all(c in '|-: ' for c in row)

            data = []
            header = True
            for row in table_rows_raw:
                if is_sep(row):
                    continue
                cells = [c.strip() for c in row.split('|') if c.strip() != '']
                data.append([Paragraph(inline_md(c), s_bullet if not header else
                              ParagraphStyle('th', fontSize=10, fontName='Helvetica-Bold',
                                             textColor=C_H2, leading=14))
                             for c in cells])
                header = False

            if data:
                from reportlab.lib.units import cm as _cm
                W_avail = A4[0] - 4.8 * _cm  # total width minus margins
                col_w = W_avail / max(len(data[0]), 1)
                t = Table(data, colWidths=[col_w] * len(data[0]))
                t.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, 0), C_TABLE_HD),
                    ('GRID', (0, 0), (-1, -1), 0.5, C_TABLE_BD),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 5),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
                    ('LEFTPADDING', (0, 0), (-1, -1), 7),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 7),
                ]))
                flowables.append(t)
                flowables.append(Spacer(1, 6))

        # ── Markdown image ![alt](url) ──────────────────────────────
        elif re.match(r'^!\[.*?\]\(.*?\)', ln):
            m = re.match(r'^!\[(.*?)\]\((.*?)\)', ln)
            if m:
                alt_text, img_url = m.group(1), m.group(2)
                img_flow = _fetch_image(img_url)
                if img_flow:
                    flowables.append(Spacer(1, 6))
                    flowables.append(img_flow)
                    if alt_text:
                        flowables.append(Paragraph(_esc(alt_text), s_caption))
                    flowables.append(Spacer(1, 6))
                else:
                    # Fallback: show as text link
                    flowables.append(Paragraph(f'<i>[Imagen: {_esc(alt_text or img_url[:60])}]</i>', s_caption))

        # ── Empty line ───────────────────────────────────────────────
        elif not ln:
            flowables.append(Spacer(1, 5))

        # ── Normal paragraph (with inline $...$ math) ───────────────
        else:
            if '$' in ln and re.search(r'(?<!\\)\$(?!\$)(.+?)(?<!\\)\$(?!\$)', ln):
                parts = re.split(r'(?<!\\)\$(?!\$)(.+?)(?<!\\)\$(?!\$)', ln)
                for idx, part in enumerate(parts):
                    if idx % 2 == 0:
                        if part.strip():
                            flowables.append(Paragraph(inline_md(part), s_body))
                    else:
                        flowables.append(_render_latex(part, display=False))
            else:
                flowables.append(Paragraph(inline_md(ln), s_body))

        i += 1

    if not flowables:
        flowables.append(Paragraph(_safe(content[:500]), s_body))

    doc.build(flowables, onFirstPage=_add_footer, onLaterPages=_add_footer)
    return buf.getvalue()


def _markdown_to_docx(content: str) -> bytes:
    """Markdown -> themed .docx (typography, tables, images). Legacy renderer as fallback."""
    try:
        import doc_render
        return doc_render.render_docx(content)
    except Exception as e:
        logger.warning(f'doc_render docx failed, falling back: {e}')
    return _markdown_to_docx_legacy(content)


def _markdown_to_docx_legacy(content: str) -> bytes:
    """Convert markdown to a .docx Word document using python-docx."""
    from docx import Document as DocxDocument
    from docx.shared import Pt, Inches
    import re

    doc = DocxDocument()
    for section in doc.sections:
        section.left_margin = Inches(1)
        section.right_margin = Inches(1)
        section.top_margin = Inches(1)
        section.bottom_margin = Inches(1)

    lines = content.split('\n')
    i = 0
    prev_blank = False
    while i < len(lines):
        ln = lines[i]
        stripped = ln.strip()
        if stripped.startswith('# '):
            doc.add_heading(stripped[2:].strip(), level=1); prev_blank = False
        elif stripped.startswith('## '):
            doc.add_heading(stripped[3:].strip(), level=2); prev_blank = False
        elif stripped.startswith('### '):
            doc.add_heading(stripped[4:].strip(), level=3); prev_blank = False
        elif stripped.startswith('```'):
            code_lines = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith('```'):
                code_lines.append(lines[i]); i += 1
            p = doc.add_paragraph('\n'.join(code_lines))
            for run in p.runs:
                run.font.name = 'Courier New'; run.font.size = Pt(9)
            prev_blank = False
        elif re.match(r'^[-*] ', stripped):
            doc.add_paragraph(stripped[2:].strip(), style='List Bullet'); prev_blank = False
        elif re.match(r'^\d+\. ', stripped):
            doc.add_paragraph(re.sub(r'^\d+\.\s*', '', stripped), style='List Number'); prev_blank = False
        elif stripped in ('---', '***'):
            doc.add_paragraph(); prev_blank = False
        elif not stripped:
            if not prev_blank:
                doc.add_paragraph()
            prev_blank = True
        else:
            doc.add_paragraph(stripped); prev_blank = False
        i += 1

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()

    def _get_model_system_prompt(self, model: str, language: str, current_dt: str, user_name: str = None) -> str:
        if model in ('gas', 'fast'):
            base = "Eres Deiza Gas, el modelo ultra-rápido de respuesta casi instantánea desarrollado por DeizaLab. Especializado en máxima velocidad, respuestas concisas y búsqueda web en tiempo real."
        elif model in ('solid', 'pro', 'ultra'):
            base = "Eres Deiza Solid, el modelo de razonamiento profundo y máxima arquitectura desarrollado por DeizaLab. Especializado en análisis complejo, deducción lógica y grandes proyectos."
        else:
            base = "Eres Deiza Liquid, el modelo agéntico principal, versátil y equilibrado desarrollado por DeizaLab. Especializado en creación paralela, programación, artefactos y fluidez."
        if user_name:
            base += f"\n\n---\n**Usuario actual:** {user_name}"
        base += f"\n**Fecha:** {current_dt}"
        return base
