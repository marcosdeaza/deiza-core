import logging
import time
import json
import base64
import threading
from flask import send_from_directory, Flask, request, jsonify, session, g, make_response
# CORS handled manually via after_request + provide_automatic_options
from datetime import datetime, timedelta
import os
import re
from dotenv import load_dotenv

from auth import auth_bp, login_required, get_secret_key
from ai_service import get_ai_service
from speech_service import get_speech_service
from skills_library import build_skills_context, MAX_SKILL_CHARS, MAX_SKILLS
from database import db, init_db


def billing_model(model, variant=None, upstream=None):
    """Usage key for a model call (Solid 5.5 has its own multiplier); models is imported lazily, as elsewhere in this file."""
    from models import billing_model as _billing_model
    return _billing_model(model, variant, upstream)

from legal_api import legal_bp, register_account_routes, require_withdrawal_waiver
from code_service import CodeAIService

# Load .env from the same directory as this file, regardless of cwd
load_dotenv(os.path.join(os.path.dirname(__file__), '.env'))

# Last time we pruned stale usage rows (once/hour)
_last_usage_prune = 0.0

# Configure logging â always INFO so we can diagnose production issues
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
)
logger = logging.getLogger('deiza')

_MIME_EXT = {
    'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp',
    'image/gif': '.gif', 'image/bmp': '.bmp', 'image/heic': '.heic',
}


_VIDEO_NOUNS = re.compile(r'(?i)\b(video|videos|videoclip|clip|reel|reels|short|shorts|animacion|anima|tiktok|stories?)\b')
_VIDEO_VERBS = re.compile(
    r'(?i)\b(genera\w*|crea\w*|haz(me|nos)?|haces|hacer(me)?|me\s+(?:haces|creas|generas|das|montas|pones)|'
    r'puedes\s+(?:hacer|crear|generar|montar|animar|producir)(?:me|nos)?|'
    r'quiero\s+(?:un|una|ver\s+un)|dame\s+(?:un|una)|pon(me)?\s+(?:un|una)|'
    r'monta\w*|produc\w*|anima\w*|graba\w*|render\w*|make|create|generate|produce|animate|give\s+me|i\s+want)\b'
)
_VIDEO_NEGATIVE = re.compile(r'(?i)\b(resume|resumen|transcribe|transcripcion|analiza|explica|que dice|'
                             r'descarga|download|busca|buscar|enlace|link|url|youtube|subtitulos?)\b')
_VIDEO_VERTICAL = re.compile(r'(?i)\b(vertical|reel|reels|tiktok|stories?|short|shorts|9:16)\b')


def _detect_video_intent(message: str) -> bool:
    """"hazme un video de X", "genera un reel..." -> True. Talking ABOUT a video is not."""
    import unicodedata as _ud
    m = ''.join(c for c in _ud.normalize('NFKD', (message or '').lower()) if not _ud.combining(c))
    if len(m) > 600 or not _VIDEO_NOUNS.search(m) or not _VIDEO_VERBS.search(m):
        return False
    if _VIDEO_NEGATIVE.search(m):
        return False
    return True


def _compile_pptx_artifact(art):
    """Safety net: a ```artifact block of type pptx that still carries `content` (a JSON plan or slide
    HTML the model wrote inline instead of going through the deck pipeline) is compiled into a real
    .pptx here, so the chat never shows a PowerPoint as a blob of text."""
    if not isinstance(art, dict) or (art.get('type') or '').lower() != 'pptx' or art.get('url'):
        return art
    content = art.get('content')
    if not content:
        return art
    try:
        import doc_render as _dr
        plan = None
        if isinstance(content, dict):
            plan = content
        elif isinstance(content, str) and content.lstrip().startswith('{'):
            try:
                plan = json.loads(content)
            except Exception:
                plan = None
        if isinstance(plan, dict) and plan.get('slides'):
            from ai_service import _search_image_urls, _fetch_img_bytes
            fid = _dr.build_pptx(plan, search_image_urls=_search_image_urls, fetch_img_bytes=_fetch_img_bytes)
        elif isinstance(content, str) and '<section' in content.lower():
            fid = _dr.build_pptx_from_html(content, title=(art.get('title') or None))
        else:
            return art
        out = _pptx_artifact('/api/files/' + fid)
        if art.get('name') and art['name'].lower().endswith('.pptx'):
            out['name'] = art['name']
        return out
    except Exception as e:
        logger.warning(f'inline pptx artifact could not be compiled: {e}')
        return art


def _pptx_artifact(url: str) -> dict:
    """Artifact spec for a compiled deck: download URL + per-slide PNG previews + plan title."""
    art = {'name': url.split('/')[-1], 'type': 'pptx', 'url': url}
    try:
        import doc_render as _dr
        art['slides'] = _dr.load_pptx_previews(url)
        plan = _dr.load_pptx_plan(url) or {}
        if plan.get('title'):
            art['title'] = plan['title'][:120]
            art['name'] = (re.sub(r'[^\w\- ]+', '', plan['title'])[:60].strip() or 'presentacion') + '.pptx'
        if plan.get('theme'):
            art['theme'] = plan['theme']
        _pp = _dr.deck_pdf_path(url)   # deiza_mapper integration: landscape PDF twin of the deck
        if _pp:
            art['pdf_url'] = '/api/files/' + os.path.basename(_pp)
    except Exception:
        pass
    return art


def _pdf_artifact(url: str, name: str = None) -> dict:
    """Artifact spec for a compiled PDF: download URL + per-page PNG previews + title."""
    clean_name = (name or url.split('/')[-1].split('?')[0] or 'documento.pdf')
    if not clean_name.lower().endswith('.pdf'):
        clean_name += '.pdf'
    art = {'name': clean_name, 'type': 'pdf', 'url': url}
    try:
        import doc_render as _dr
        previews = _dr.load_pdf_previews(url)
        art['pages'] = previews
        art['slides'] = previews  # compatible with slide viewers
        meta = _dr.load_pdf_meta(url) or {}
        if meta.get('title'):
            art['title'] = meta['title'][:120]
        if meta.get('pages'):
            art['pageCount'] = meta['pages']
    except Exception as e:
        logger.debug(f'_pdf_artifact loading meta error: {e}')
    return art


def _compile_pdf_artifact(art: dict, language: str = 'es') -> dict:
    """Compile an inline artifact block of type pdf into a real .pdf with previews."""
    if not isinstance(art, dict) or art.get('url'):
        return art
    content = art.get('content')
    if not content:
        return art
    try:
        import doc_render as _dr
        name = art.get('name') or 'documento.pdf'
        fid = _dr.build_pdf(content, filename=name, language=language)
        out = _pdf_artifact('/api/files/' + fid, name=name)
        return out
    except Exception as e:
        logger.warning(f'inline pdf artifact could not be compiled: {e}')
        return art


def _artifact_delivery_message(art_type: str, language: str = 'es') -> str:
    """Polite delivery message when an artifact is generated with little or no prose."""
    lang_es = (language or 'es').startswith('es')
    t = (art_type or '').lower()
    if t in ('pptx', 'presentation'):
        return 'Aquí tienes la presentación de diapositivas lista para descargar y editar.' if lang_es else 'Here is your presentation ready to download and edit.'
    if t == 'pdf':
        return 'Aquí tienes el documento PDF generado con el diseño solicitado.' if lang_es else 'Here is your generated PDF document.'
    if t in ('docx', 'word'):
        return 'Aquí tienes el documento Word generado con formato y fórmulas.' if lang_es else 'Here is your generated Word document.'
    if t in ('zip', 'bundle'):
        return 'Aquí tienes el proyecto completo empaquetado y listo para descargar.' if lang_es else 'Here is your complete project bundle ready to download.'
    return 'Aquí tienes el entregable generado listo para descargar.' if lang_es else 'Here is your generated deliverable.'


AI_CONTENT_MARK = 'AI-generated content. Generated with Deiza (deiza.org). Marked under Article 50(2) of Regulation (EU) 2024/1689.'


def _mark_ai_image(data: bytes, mime_type: str):
    """Machine-readable provenance mark for generated images (AI Act art. 50.2):
    a PNG tEXt/iTXt block or a JPEG EXIF UserComment. Returns (bytes, mime)."""
    try:
        from PIL import Image as _PIL, PngImagePlugin as _Png
        import io as _io
        im = _PIL.open(_io.BytesIO(data)); im.load()
        out = _io.BytesIO()
        if (im.format or '').upper() == 'JPEG' or mime_type == 'image/jpeg':
            exif = im.getexif()
            exif[0x9286] = AI_CONTENT_MARK            # UserComment
            exif[0x010E] = 'AI-generated (Deiza)'      # ImageDescription
            exif[0x0131] = 'Deiza AI'                  # Software
            im.convert('RGB').save(out, format='JPEG', quality=92, exif=exif.tobytes())
            return out.getvalue(), 'image/jpeg'
        info = _Png.PngInfo()
        info.add_text('Comment', AI_CONTENT_MARK)
        info.add_text('Software', 'Deiza AI')
        info.add_itxt('AIGeneratedContent', 'true')
        im.save(out, format='PNG', pnginfo=info, optimize=True)
        return out.getvalue(), 'image/png'
    except Exception as _me:
        logger.debug(f'AI mark skipped: {_me}')
        return data, mime_type


def _mark_ai_video(path: str):
    """Same mark for generated clips: mp4 comment/description tags via ffmpeg (stream copy)."""
    import subprocess as _sp, shutil as _sh
    tmp = path + '.marked.mp4'
    try:
        _sp.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', path, '-c', 'copy', '-movflags', '+faststart',
                 '-metadata', f'comment={AI_CONTENT_MARK}', '-metadata', 'description=AI-generated (Deiza)',
                 '-metadata', 'encoder=Deiza AI', tmp], check=True, timeout=120)
        _sh.move(tmp, path)
    except Exception as _me:
        logger.debug(f'AI video mark skipped: {_me}')
        try:
            os.remove(tmp)
        except Exception:
            pass


def _persist_chat_image(raw_bytes: str, mime_type: str, filename: str, generated: bool = False) -> str:
    """Save a base64 image payload to disk and return its /api/files/<fid> URL.
    `generated=True` (DZ-Image / Design output, never user uploads) embeds the AI-content mark."""
    try:
        import base64 as _b64
        import uuid as _uuid
        data = _b64.b64decode(raw_bytes)
        if not data or len(data) > 12 * 1024 * 1024:
            return ''
        if generated:
            data, mime_type = _mark_ai_image(data, mime_type)
    except Exception:
        return ''
    ext = _MIME_EXT.get(mime_type or '', '') or os.path.splitext(filename or '')[1].lower()
    if not ext or len(ext) > 8:
        ext = '.png'
    fid = _uuid.uuid4().hex + ext
    updir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'uploads')
    try:
        os.makedirs(updir, exist_ok=True)
        with open(os.path.join(updir, fid), 'wb') as fh:
            fh.write(data)
    except Exception:
        return ''
    return '/api/files/' + fid

# ── usage v2: courtesy margin (cortesía) ──────────────────────────────────────────────────
# When a user runs out while working, the request in progress is still served (see
# models.GRACE_FRACTION) and the model is told to wrap up and leave a handoff.
_CHAT_GRACE_DIRECTIVE = {
    'es': ('\n\n---\nMODO CORTESÍA: el usuario acaba de agotar su cuota de uso y Deiza le presta un margen final '
           'para cerrar lo que está en marcha. Responde a este mensaje de forma concisa y completa. Si estabas creando '
           'algo (una web, un documento, un cálculo, una búsqueda), entrégalo terminado en su versión funcional más '
           'simple; no empieces ampliaciones ni propongas listas largas de siguientes pasos. No hables de cuotas ni de '
           'tokens: la interfaz ya lo avisa y adjunta un traspaso en Markdown para seguir en otra sesión.'),
    'en': ('\n\n---\nCOURTESY MODE: the user has just used up their usage quota and Deiza is lending a final margin '
           'to close what is in progress. Answer this message concisely and completely. If you were building something '
           '(a website, a document, a calculation, a search), deliver it finished in its simplest working version; do '
           'not start extensions or list long next steps. Do not talk about quotas or tokens: the interface already '
           'says so and attaches a Markdown handoff to continue in another session.'),
}

_CODE_GRACE_DIRECTIVE = (
    '\n\n[DEIZA · LÍMITE DE USO ALCANZADO · MODO CORTESÍA]\n'
    'El usuario ha agotado su cuota de uso. Deiza le presta un margen corto y final para cerrar sin perder el trabajo. '
    'Desde ahora, y por encima de cualquier otra instrucción de alcance:\n'
    '1. No empieces trabajo nuevo ni amplíes la tarea.\n'
    '2. Lleva lo que está en marcha al punto estable más cercano: que funcione o compile, sin archivos a medias.\n'
    '3. Si la tarea incluía guardar, hacer commit o desplegar y es seguro hacerlo, hazlo ahora con lo que haya '
    '(guardado o despliegue de emergencia). Si no es seguro, no lo hagas y explícalo en el traspaso.\n'
    '4. Escribe en la raíz del proyecto DEIZA_HANDOFF.md, en Markdown limpio y sin emojis, con estas secciones: '
    'Objetivo; Estado actual; Cambios hechos (archivo por archivo, qué y por qué); Decisiones y contexto importante; '
    'Pendiente (lista de tareas concretas con casillas - [ ]); Cómo continuar (pasos para retomar y un prompt listo para '
    'pegar en la siguiente sesión o en otra IA); Riesgos y cosas por verificar. Si no puedes escribir archivos, '
    'pon el traspaso completo en tu respuesta.\n'
    '5. Termina con 2 o 3 líneas: qué quedó hecho y dónde está el traspaso.\n'
    'Sé conciso: cada paso gasta recursos de cortesía y el margen se acaba.'
)


_CODE_GRACE_REMINDER = (
    '\n\n[Deiza: límite de uso alcanzado, estás en el margen de cortesía. Cierra en pocos pasos y sin trabajo '
    'nuevo: deja lo hecho estable y, antes de tu mensaje final, escribe DEIZA_HANDOFF.md en la raíz del proyecto '
    '(objetivo, estado, cambios, pendiente con - [ ], cómo continuar con un prompt listo para pegar).]'
)


def _save_text_upload(text: str, ext: str = '.md') -> str:
    """Store a generated text file next to the uploads and return its /api/files/<fid> URL."""
    import uuid as _uuid
    fid = _uuid.uuid4().hex + ext
    updir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'uploads')
    try:
        os.makedirs(updir, exist_ok=True)
        with open(os.path.join(updir, fid), 'w', encoding='utf-8') as fh:
            fh.write(text)
    except Exception:
        return ''
    return '/api/files/' + fid


_HANDOFF_MODEL = os.getenv('HANDOFF_MODEL', '') or os.getenv('MODEL_LITE', '')   # small, fast model for the handoff


def _build_chat_handoff(history, message, response, language='es'):
    """Markdown handoff of a chat that ran out of quota: goal, context, what was done, what is left
    and a ready-to-paste prompt. A small fast model writes it; a plain template if that fails."""
    import urllib.request as _ur
    es = language == 'es'
    lines = []
    for _m in list(history or [])[-30:]:
        _role = getattr(_m, 'role', '') or ''
        _c = str(getattr(_m, 'content', '') or '')
        if not _c.strip():
            continue
        _art = getattr(_m, 'artifact_data', None) or None
        _an = ''
        if isinstance(_art, dict) and _art.get('name'):
            _an = f" [artefacto: {_art.get('name')}]"
        lines.append(f"{'USUARIO' if _role == 'user' else 'DEIZA'}{_an}: {_c[:3500]}")
    if not lines or not lines[-1].startswith('USUARIO'):
        lines.append(f'USUARIO: {str(message or "")[:3500]}')
    lines.append(f'DEIZA (última respuesta): {str(response or "")[:6000]}')
    transcript = '\n\n'.join(lines)[-60000:]
    today = datetime.utcnow().strftime('%Y-%m-%d')
    instr = (
        'Escribe un documento de traspaso en Markdown limpio para continuar esta conversación en otra sesión o en '
        'otra IA. Usa exactamente esta estructura:\n# Traspaso: <tema en pocas palabras>\n## Objetivo\n## Contexto\n'
        '## Hecho hasta ahora\n## Pendiente\n(tareas concretas, cada una con - [ ])\n## Cómo continuar\n(un prompt '
        'listo para pegar dentro de un bloque ```text)\nReglas: solo datos que estén en la conversación, sin inventar; '
        'conciso; sin emojis; si hay artefactos o código, di su nombre y su estado sin copiar código largo. '
        + ('Escribe en español.' if es else f'Write in the user\'s language ({language}).')
    )
    md = ''
    try:
        from ai_service import _model_request as _gr
        url, headers = _gr(_HANDOFF_MODEL, 'generateContent')
        body = json.dumps({
            'system_instruction': {'parts': [{'text': instr}]},
            'contents': [{'role': 'user', 'parts': [{'text': transcript}]}],
            'generationConfig': {'temperature': 0.3, 'maxOutputTokens': 4000},
        }).encode('utf-8')
        req = _ur.Request(url, data=body, headers=headers, method='POST')
        with _ur.urlopen(req, timeout=45) as resp:
            d = json.loads(resp.read())
        parts = (((d.get('candidates') or [{}])[0].get('content') or {}).get('parts') or [])
        md = ''.join(p.get('text', '') for p in parts if not p.get('thought')).strip()
        if md.startswith('```'):
            md = md.strip('`').lstrip('markdown').strip()
    except Exception as _he:
        logger.warning(f'handoff model call failed: {_he}')
    if len(md) < 80:
        asks = [l[9:].strip()[:300] for l in lines if l.startswith('USUARIO')][-8:]
        md = ('# Traspaso\n\n## Objetivo\n' + (asks[-1] if asks else '') + '\n\n## Lo que se pidió\n'
              + '\n'.join(f'- {a}' for a in asks) + '\n\n## Última respuesta\n' + str(response or '')[:4000]
              + '\n\n## Cómo continuar\nPega este documento en una sesión nueva y pide seguir desde aquí.\n')
    md = md.strip() + f'\n\n---\nGenerado por Deiza el {today} al agotarse la cuota de uso.\n'
    name = f'deiza-traspaso-{today}.md'
    url = _save_text_upload(md, '.md')
    return {'name': name, 'url': url, 'content': md[:20000]}


app = Flask(__name__)
app.secret_key = get_secret_key()
app.url_map.strict_slashes = False

# Session config
app.config['SESSION_COOKIE_SECURE'] = True
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'None'
app.config['SESSION_COOKIE_DOMAIN'] = '.deiza.org'
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)

# Database config
app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv('DATABASE_URL', 'sqlite:///deiza.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
_is_sqlite = app.config['SQLALCHEMY_DATABASE_URI'].startswith('sqlite')
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    'pool_pre_ping': True,
    'pool_recycle': 300,
    # SQLite under gunicorn threads: wait for locks instead of failing with
    # "database is locked" when several users write at once.
    **({'connect_args': {'timeout': 20, 'check_same_thread': False}} if _is_sqlite else {}),
}

# Max upload size: 10MB
# Six 10 MiB images expand to 80 MiB in base64; bound the full request separately.
app.config['MAX_CONTENT_LENGTH'] = 96 * 1024 * 1024
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

# CORS â allow all localhost ports in dev + configured production URL
frontend_url = os.getenv('FRONTEND_URL', 'http://localhost:5173')

# Build origins list â include common local dev ports + production URL
_allowed_origins = [
    'capacitor://localhost',   # iOS app (Capacitor)
    'ionic://localhost',
    'http://localhost',        # Android app (Capacitor)
]
if os.getenv('FLASK_ENV', 'development') != 'production':
    _allowed_origins += [
        'http://localhost:3000', 'http://localhost:5173', 'http://localhost:8080', 'http://localhost:8081',
        'http://127.0.0.1:5173', 'http://127.0.0.1:8080',
    ]
if frontend_url and frontend_url not in _allowed_origins:
    _allowed_origins.append(frontend_url)
# Also allow www subdomain
if frontend_url and frontend_url.startswith('https://'):
    www_url = frontend_url.replace('https://', 'https://www.')
    if www_url not in _allowed_origins:
        _allowed_origins.append(www_url)

def _add_cors(resp):
    origin = request.headers.get('Origin', '')
    if origin in _allowed_origins:
        resp.headers['Access-Control-Allow-Origin'] = origin
        resp.headers['Access-Control-Allow-Credentials'] = 'true'
        resp.headers['Access-Control-Allow-Methods'] = 'GET,POST,PUT,PATCH,DELETE,OPTIONS'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type,Authorization,X-Requested-With,X-Auth-Token'
        resp.headers['Access-Control-Max-Age'] = '86400'
        resp.headers['Vary'] = 'Origin'
    return resp

@app.before_request
def handle_preflight():
    """Handle OPTIONS preflight before Flask routing kicks in."""
    if request.method == 'OPTIONS':
        from flask import send_from_directory, make_response
        resp = make_response('', 204)
        return _add_cors(resp)

@app.after_request
def apply_cors(response):
    return _add_cors(response)

# Initialize database
db.init_app(app)

if _is_sqlite:
    # WAL lets readers and one writer overlap (many concurrent chats), and a
    # busy timeout makes short lock waits transparent instead of exceptions.
    from sqlalchemy import event as _sa_event
    from sqlalchemy.engine import Engine as _SAEngine

    @_sa_event.listens_for(_SAEngine, 'connect')
    def _sqlite_pragmas(dbapi_conn, _rec):
        try:
            cur = dbapi_conn.cursor()
            cur.execute('PRAGMA journal_mode=WAL')
            cur.execute('PRAGMA synchronous=NORMAL')
            cur.execute('PRAGMA busy_timeout=20000')
            cur.execute('PRAGMA temp_store=MEMORY')
            cur.close()
        except Exception:
            pass
with app.app_context():
    init_db()

# Register blueprints
app.register_blueprint(auth_bp, url_prefix='/auth')
app.register_blueprint(legal_bp, url_prefix='/api/legal')
register_account_routes(app)

# Initialize AI service
ai_service = get_ai_service()

# Rate limiting â Redis when available, in-memory fallback
_rate_limits: dict = {}
RATE_LIMIT_WINDOW = 60  # seconds
RATE_LIMIT_MAX = 30  # requests per window

# Try to connect to Redis (graceful fallback if not available)
_redis_client = None
try:
    import redis as _redis_lib
    _rc = _redis_lib.Redis(host=os.getenv('REDIS_HOST', 'redis'), port=int(os.getenv('REDIS_PORT', 6379)), db=0, socket_connect_timeout=2)
    _rc.ping()
    _redis_client = _rc
    logger.info('Redis rate limiter connected')
except Exception as _redis_err:
    logger.info(f'Redis not available ({_redis_err}), using in-memory rate limiting')


def check_rate_limit(user_id: int, limit: int = None) -> bool:
    limit = limit or RATE_LIMIT_MAX
    now = time.time()
    key = f'rl:{user_id}'
    if _redis_client:
        try:
            pipe = _redis_client.pipeline()
            pipe.zadd(key, {str(now): now})
            pipe.zremrangebyscore(key, 0, now - RATE_LIMIT_WINDOW)
            pipe.zcard(key)
            pipe.expire(key, RATE_LIMIT_WINDOW + 10)
            results = pipe.execute()
            count = results[2]
            return count <= limit
        except Exception as _re:
            logger.warning(f'Redis rate limit error: {_re}')
            # Fall through to in-memory
    str_key = str(user_id)
    if str_key not in _rate_limits:
        _rate_limits[str_key] = []
    _rate_limits[str_key] = [t for t in _rate_limits[str_key] if now - t < RATE_LIMIT_WINDOW]
    if len(_rate_limits[str_key]) >= limit:
        return False
    _rate_limits[str_key].append(now)
    return True




@app.before_request
def before_request():
    g.start_time = time.time()
    _gas55_mark_request_user()
    # Opportunistic cleanup: prune stale usage rows at most once an hour
    global _last_usage_prune
    if not _last_usage_prune or (time.time() - _last_usage_prune) > 3600:
        try:
            from models import prune_usage_windows
            prune_usage_windows()
        except Exception:
            pass
        _last_usage_prune = time.time()


@app.after_request
def after_request(response):
    if hasattr(g, 'start_time'):
        duration = (time.time() - g.start_time) * 1000
        if duration > 500:
            logger.warning(f'Slow request: {request.method} {request.path} took {duration:.0f}ms')
    # Security headers
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    return response


def _admin_ok() -> bool:
    """Constant-time check of the X-Admin-Secret header."""
    import hmac as _hm
    secret = os.environ.get('ADMIN_SECRET', '')
    given = request.headers.get('X-Admin-Secret', '')
    return bool(secret) and _hm.compare_digest(given, secret)


from gas55 import gas55_enabled, gas55_engine, is_gas55_upstream, gas55_requested, gas55_at


def _gas55_mark_request_user():
    """GAS 5.5 early access: who is asking, with no side effects (the API key lookup does not
    count a use). Only runs while someone is on the early-access list."""
    uid = None
    try:
        from gas55 import gas55_early_users
        from liquid6_launch import liquid6_early_users
        if gas55_early_users() or liquid6_early_users():
            uid = session.get('user_id')
            tok = request.headers.get('X-Auth-Token', '').strip()
            if not uid and tok:
                from auth import _verify_auth_token
                uid = _verify_auth_token(tok)
            auth = request.headers.get('Authorization', '').strip()
            key = (auth[7:] if auth.startswith('Bearer ') else '') or request.headers.get('X-Api-Key', '')
            if not uid and key.strip():
                from models import ApiKey as _AK
                ak = _AK.query.filter_by(key_hash=_h.sha256(key.strip().encode()).hexdigest(), revoked=False).first()
                if ak and not (ak.expires_at and ak.expires_at < datetime.utcnow()):
                    uid = ak.user_id
    except Exception:
        uid = None
    try:
        from gas55 import set_request_user
        set_request_user(uid)
    except Exception:
        pass
    try:
        from liquid6_launch import set_request_user as _l6_set_request_user
        _l6_set_request_user(uid)
    except Exception:
        pass

_MODEL_ALIASES = {'gas-5.5': 'fast', 'deiza-gas-5.5': 'fast', 'deiza-gas-4.5': 'fast', 'gas': 'fast', 'gas-4.5': 'fast', 'liquid': 'pro', 'liquid-5.1': 'pro', 'solid': 'ultra', 'solid-5': 'ultra', 'vainilla': 'fast'}  # Vainilla retired -> Gas


def _normalize_model(m):
    """Map UI tier names (gas/liquid/solid) to internal keys (fast/pro/ultra)."""
    m = _MODEL_ALIASES.get(m, m)
    return m if m in ('fast', 'pro', 'ultra') else 'fast'


def _get_user_skills(user_id):
    """Get/create the skills row for a user."""
    from models import UserSkills
    row = UserSkills.query.filter_by(user_id=user_id).first()
    if not row:
        row = UserSkills(user_id=user_id)
        row.set_data({'custom': []})
        db.session.add(row)
        db.session.commit()
    return row


def _build_skills_context(user_id, language: str) -> str:
    try:
        row = _get_user_skills(user_id)
        d = row.get_data()
        return build_skills_context(d.get('custom') or [], language)
    except Exception as _se:
        logger.warning(f'skills context skipped: {_se}')
        return ''


def _build_memory_context(user_obj) -> str:
    """Return a compact memory block for the system prompt, or '' if none/disabled."""
    try:
        from models import UserMemory
        mem = UserMemory.query.filter_by(user_id=user_obj.id).first()
        if not mem or not mem.enabled:
            return ''
        items = mem.get_items()
        if not items:
            return ''
        facts = '\n'.join(f'- {it.get("text", "")}' for it in items[:20] if it.get("text"))
        return ('# MEMORIA DEL USUARIO (contexto entre chats — usa esto cuando sea relevante, '
                'pero no lo menciones si no aporta)\n' + facts)
    except Exception:
        return ''


def _get_user_memory_block(user_id) -> tuple:
    """Get/create the memory row for a user. Returns (memory, is_new)."""
    from models import UserMemory
    mem = UserMemory.query.filter_by(user_id=user_id).first()
    if not mem:
        mem = UserMemory(user_id=user_id, items='[]', enabled=True)
        db.session.add(mem)
        db.session.commit()
    return mem


# demo guard v1: the public demo has no account behind it, so its limits live on the server too
# (the browser's five-message cap and Solid block were the only guard: any script could call the
# demo with Solid, max effort, files and an unbounded history, for free and without limit).
DEMO_DAILY_MAX = 30          # messages per IP per day (the page itself stops at five)
DEMO_HISTORY_MAX = 10        # earlier turns the model reads
DEMO_TEXT_MAX = 4000         # characters per message


def _demo_guard(data):
    """(error response or None, cleaned history as [{role, content}]) for a public demo request."""
    ip = _client_ip() or 'unknown'
    if not check_rate_limit(f'demo:{ip}'):
        return (jsonify({'error': 'rate'}), 429), []
    if _redis_client:
        try:
            _k = f'deiza:demo:day:{ip}'
            _n = _redis_client.incr(_k)
            if _n == 1:
                _redis_client.expire(_k, 86400)
            if _n > DEMO_DAILY_MAX:
                return (jsonify({'error': 'rate'}), 429), []
        except Exception as _de:
            logger.warning(f'Demo guard redis error: {_de}')
    history = []
    for m in (data.get('history') or [])[-DEMO_HISTORY_MAX:]:
        if isinstance(m, dict) and m.get('role') in ('user', 'assistant') and isinstance(m.get('content'), str):
            history.append({'role': m['role'], 'content': m['content'][:DEMO_TEXT_MAX]})
    return None, history


def _demo_effort(data):
    """Demo answers never run at high or max effort."""
    e = str(data.get('effort') or data.get('reasoning_effort') or '').strip().lower()
    return e if e in ('low', 'medium') else None


@app.route('/api/chat/demo', methods=['POST'])
def demo_chat():
    """Public demo endpoint â no auth, fast model only, stateless (history in-browser)"""
    data = request.json or {}
    if gas55_requested(data) and not gas55_enabled():
        return jsonify({'error': 'model_not_found'}), 404
    message = data.get('message', '').strip()
    if not message:
        return jsonify({'error': 'Message is required'}), 400
    _blocked, history_raw = _demo_guard(data)
    if _blocked:
        return _blocked
    files = []  # attachments are for accounts (the demo page never sends them)
    language = data.get('language', 'en')

    if not message:
        return jsonify({'error': 'Message is required'}), 400
    if len(message) > 4000:
        return jsonify({'error': 'Message too long'}), 400

    class _Msg:
        def __init__(self, role, content):
            self.role = role
            self.content = content

    history = [_Msg(m['role'], m['content']) for m in history_raw if 'role' in m and 'content' in m]

    try:
        ai_response = ai_service.send_message(
            message=message, history=history, model='fast', files=files, language=language,
            variant='gas45' if str(data.get('model', '')).lower() in ('gas-4.5', 'deiza-gas-4.5') or data.get('model_variant') == 'gas45' else None,
            effort=_demo_effort(data),
        )
        return jsonify({
            'success': True,
            'message': {
                'id': int(time.time() * 1000),
                'role': 'assistant',
                'content': ai_response['content'],
                'artifact': ai_response.get('artifact'),
            },
        })
    except Exception as e:
        logger.error(f'Demo chat error: {e}', exc_info=True)
        if getattr(e, 'reason', None) == 'output_limit':
            friendly = ('He alcanzado el límite de esta respuesta. Puedes pedir «continúa» para seguir.'
                        if language == 'es' else 'This response reached its output limit. Ask me to continue.')
            return jsonify({'error': friendly, 'code': 'output_limit', 'incomplete': True,
                            'partial_content': getattr(e, 'partial_content', '')}), 422
        return jsonify({'error': 'AI service unavailable. Please try again.'}), 500


@app.route('/api/chat/demo/stream', methods=['POST'])
def demo_chat_stream():
    """Streaming demo endpoint â SSE, no auth"""
    from flask import send_from_directory, Response, stream_with_context
    data = request.json or {}
    if gas55_requested(data) and not gas55_enabled():
        return jsonify({'error': 'model_not_found'}), 404
    message = data.get('message', '').strip()
    language = data.get('language', 'en')
    # demo images v1: up to three photos per message, read inline (no account, nothing stored)
    files_data = []
    import base64 as _b64d
    for _f in (data.get('files') or [])[:3]:
        if not isinstance(_f, dict) or not _f.get('is_image'):
            continue
        _mime = str(_f.get('mime_type') or '').lower()
        _raw = _f.get('raw_bytes')
        if _mime not in ('image/png', 'image/jpeg', 'image/jpg', 'image/webp', 'image/gif') or not isinstance(_raw, str):
            continue
        if len(_raw) > 11 * 1024 * 1024:      # ~8 MB per photo once decoded
            return jsonify({'error': 'Image too large'}), 413
        try:
            _b64d.b64decode(_raw[:4096], validate=False)
        except Exception:
            continue
        files_data.append({'name': str(_f.get('name') or 'foto')[:120], 'mime_type': _mime,
                           'raw_bytes': _raw, 'is_image': True})
    model = _normalize_model(data.get('model', 'liquid'))
    if model not in ('fast', 'pro'):
        model = 'pro'  # demo guard v1: Solid is for accounts; the demo runs Gas or Liquid

    if not message and files_data:
        message = 'Describe la imagen.' if str(language).startswith('es') else 'Describe the image.'
    if not message:
        return jsonify({'error': 'Message is required'}), 400
    if len(message) > DEMO_TEXT_MAX:
        return jsonify({'error': 'Message too long'}), 400
    _blocked, history_raw = _demo_guard(data)
    if _blocked:
        return _blocked

    class _Msg:
        def __init__(self, role, content):
            self.role = role
            self.content = content

    history = [_Msg(m['role'], m['content']) for m in history_raw if 'role' in m and 'content' in m]

    def generate():

        # Demo: image requests -> friendly upsell (image generation is for registered users)
        try:
            if ai_service.detect_image_intent(message, bool(files_data)):
                _up = ('La generacion y edicion de imagenes con DZ-Image es para usuarios registrados. '
                       'Crea tu cuenta gratis y tendras ~3 imagenes cada 4 horas (y muchas mas con los planes de pago). '
                       '[Registrate gratis](/login)')
                yield f"data: {json.dumps({'chunk': _up})}\n\n"
                yield f"data: {json.dumps({'done': True})}\n\n"
                return
        except Exception:
            pass
        full_content = ''
        _tokens_recorded = False
        _stream_pptx = None
        try:
            _variant = 'gas45' if str(data.get('model', '')).lower() in ('gas-4.5', 'deiza-gas-4.5') or data.get('model_variant') == 'gas45' else None
            for chunk in ai_service.stream_message(message=message, history=history, model=model, language=language, files=files_data, variant=_variant, effort=_demo_effort(data)):
                if chunk.startswith('\x00THINKING:') and chunk.endswith('\x00'):
                    continue
                elif chunk.startswith('\x00PPTX:') and chunk.endswith('\x00'):
                    _pptx_url = chunk[len('\x00PPTX:'):-1].strip()
                    if _pptx_url.startswith('/api/files/'):
                        _stream_pptx = _pptx_artifact(_pptx_url)
                    continue
                elif chunk.startswith('\x00SOURCES:') and chunk.endswith('\x00'):
                    try:
                        import json as _js
                        _src_raw = chunk[len('\x00SOURCES:'):-1]
                        _src_end = _src_raw.rfind(']')
                        if _src_end >= 0: _src_raw = _src_raw[:_src_end+1]
                        _sources = _js.loads(_src_raw)
                        if isinstance(_sources, list):
                            yield f"data: {json.dumps({'sources': _sources})}\n\n"
                    except Exception:
                        pass
                elif chunk.startswith('\x00IMAGES:') and chunk.endswith('\x00'):
                    try:
                        import json as _js2
                        _img_raw = chunk[len('\x00IMAGES:'):-1]
                        _img_end = _img_raw.rfind(']')
                        if _img_end >= 0: _img_raw = _img_raw[:_img_end+1]
                        _images = _js2.loads(_img_raw)
                        if isinstance(_images, list) and _images:
                            yield f"data: {json.dumps({'images': _images})}\n\n"
                    except Exception:
                        pass
                else:
                    full_content += chunk
                    yield f"data: {json.dumps({'chunk': chunk})}\n\n"
            import re as _re_demo_pptx
            full_content = _re_demo_pptx.sub(r'\x00PPTX:[^\x00]*\x00', '', full_content).strip()
            artifact = _stream_pptx if _stream_pptx else (ai_service._extract_artifact(full_content) or ai_service._extract_code_block(full_content))
            artifact = _compile_pptx_artifact(artifact)
            if not full_content.strip():
                if artifact:
                    full_content = _artifact_delivery_message(artifact.get('type'), language)
                else:
                    full_content = ('No he podido generar la respuesta esta vez. '
                                    'Vuelve a intentarlo, suele funcionar al reintentar.')
                yield f"data: {json.dumps({'chunk': full_content})}\n\n"
            yield f"data: {json.dumps({'done': True, 'artifact': artifact})}\n\n"
        except Exception as e:
            logger.error(f'Demo stream error: {e}', exc_info=True)
            _err_msg = 'Deiza no está disponible en este momento. Inténtalo de nuevo.'
            _error_event = {}
            if getattr(e, 'reason', None) == 'output_limit':
                _err_msg = ('He alcanzado el límite de esta respuesta. Puedes pedir «continúa» para seguir.'
                            if language == 'es' else 'This response reached its output limit. Ask me to continue.')
                _error_event.update(code='output_limit', partial=bool(full_content))
            _error_event['error'] = _err_msg
            yield f"data: {json.dumps(_error_event)}\n\n"

    # CORS headers must be set directly on streaming responses
    origin = request.headers.get('Origin', '')
    cors_headers = {
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',
        'Content-Type': 'text/event-stream',
    }
    if origin in _allowed_origins:
        cors_headers['Access-Control-Allow-Origin'] = origin
        cors_headers['Access-Control-Allow-Credentials'] = 'true'
        cors_headers['Vary'] = 'Origin'

    return Response(stream_with_context(generate()), mimetype='text/event-stream', headers=cors_headers)


_IMAGE_FOLLOWUP = re.compile(
    r'^\s*(y\s+)?(ahora\s+|vale\s*,?\s*|ok\s*,?\s*|pero\s+)?('
    r'ponle|ponla|ponlo|pon(le)?\s+(un|una|el|la|mas|menos)\b|anade(le)?|agrega(le)?|quita(le)?|cambia(le)?|hazla|hazlo|haz que|'
    r'que sea|que tenga|en vez de|otra version|otra vez|repitela|igual pero|la misma pero|el mismo pero|mismo pero|'
    r'en blanco y negro|en (acuarela|oleo|anime|pixel art|3d|vertical|horizontal)|estilo \w+|'
    r'(mas|menos)\s+(grande|pequen|oscur|clar|brillante|colorid|realista|detallad|bonit|cerca|lejos|saturad|viv|suave|nitid|minimalista)\w*|'
    r'make it|add\b|remove|change|same but|another version|in black and white|(more|less)\s+(dark|bright|realistic|colou?rful|detailed))',
    re.I)


def _last_chat_image(chat_id, user_id):
    """image forge v1: the image of the latest assistant answer of this chat, as an input file,
    so a short follow-up ("ponle un sombrero") edits it instead of drawing something unrelated."""
    if not chat_id:
        return None
    try:
        from models import Chat as _CI, Message as _MI
        if not _CI.query.filter_by(id=chat_id, user_id=user_id).first():
            return None
        last = _MI.query.filter_by(chat_id=chat_id, role='assistant').order_by(_MI.id.desc()).first()
        art = last.artifact_data if last else None
        url = (art or {}).get('content') or '' if isinstance(art, dict) else ''
        if (art or {}).get('type') != 'image' or not url.startswith('/api/files/'):
            return None
        fid = url.rsplit('/', 1)[-1]
        if not re.match(r'^[A-Za-z0-9_.-]+$', fid):
            return None
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'uploads', fid)
        with open(path, 'rb') as fh:
            data = fh.read()
        import base64 as _b64i
        mime = 'image/jpeg' if fid.lower().endswith(('.jpg', '.jpeg')) else 'image/webp' if fid.lower().endswith('.webp') else 'image/png'
        return {'name': fid, 'mime_type': mime, 'is_image': True, 'raw_bytes': _b64i.b64encode(data).decode()}
    except Exception as _lie:
        logger.debug(f'last chat image: {_lie}')
        return None


def _recent_chat_image(chat_id, user_id, lookback=6):
    """photo edit v2: the most recent image of this chat in its last few messages, whoever put it
    there (a photo the user sent or one Deiza made), as an input file; plus the text of the latest
    assistant answer. So "ponle un corte juvenil" a message after sending the photo edits that
    photo, and "sí" after "¿te hago un corte juvenil?" is understood."""
    if not chat_id:
        return None, ''
    try:
        from models import Chat as _CR, Message as _MR
        if not _CR.query.filter_by(id=chat_id, user_id=user_id).first():
            return None, ''
        recent = _MR.query.filter_by(chat_id=chat_id).order_by(_MR.id.desc()).limit(lookback).all()
        last_txt = next(((m.content or '') for m in recent if m.role == 'assistant'), '')
        updir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'uploads')
        import base64 as _b64r

        def _from_url(url, name=None):
            fid = (url or '').rsplit('/', 1)[-1]
            if not (url or '').startswith('/api/files/') or not re.match(r'^[A-Za-z0-9_.-]+$', fid):
                return None
            with open(os.path.join(updir, fid), 'rb') as fh:
                data = fh.read()
            low = fid.lower()
            mime = ('image/jpeg' if low.endswith(('.jpg', '.jpeg')) else 'image/webp' if low.endswith('.webp')
                    else 'image/heic' if low.endswith('.heic') else 'image/png')
            return {'name': name or fid, 'mime_type': mime, 'is_image': True, 'raw_bytes': _b64r.b64encode(data).decode()}

        for m in recent:
            try:
                if m.role == 'assistant':
                    art = m.artifact_data
                    if isinstance(art, dict) and art.get('type') == 'image':
                        img = _from_url(art.get('content') or '')
                        if img:
                            return img, last_txt
                else:
                    for att in reversed(m.attachments_data or []):
                        if not (att.get('is_image') or (att.get('mime_type') or '').startswith('image/')):
                            continue
                        if att.get('url'):
                            img = _from_url(att['url'], att.get('name'))
                            if img:
                                return img, last_txt
                        elif att.get('raw_bytes'):
                            return ({'name': att.get('name') or 'foto', 'mime_type': att.get('mime_type') or 'image/png',
                                     'is_image': True, 'raw_bytes': att['raw_bytes']}, last_txt)
            except Exception:
                continue
        return None, last_txt
    except Exception as _rie:
        logger.debug(f'recent chat image: {_rie}')
        return None, ''


def _image_only_request(f):
    """image forge v1: 'genera/dibuja/haz una imagen de...' with no deck, document or browsing job.
    Those go to Deiza Image even from a Work chat: the Work agent has no image generator."""
    if re.search(r'(presentaci|diapositiva|power ?point|pptx|\bslides\b|\bdeck\b|\bpdf\b|informe|dossier|documento|'
                 r'https?://|www\.|\bweb\b|pagina|busca\w*\s+fotos?|fotos?\s+reales|de\s+internet)', f):
        return False
    return bool(re.search(r'\b(genera\w*|crea\w*|dibuja\w*|disena\w*|haz\w*|hazme|haces|hacer\w*|pinta\w*|ilustra\w*|'
                          r'quiero|dame|ponme|sacame|make|create|draw|generate|design|paint|render)\b[^.?!\n]{0,45}'
                          r'\b(imagen\w*|ilustracion\w*|dibujo|foto\w*|cartel|poster|flyer|logo|wallpaper|fondo de pantalla|'
                          r'avatar|icono|retrato|image|picture|photo\w*|illustration|drawing|artwork)', f)
                or re.search(r'^\s*(dibuja|dibujame|pinta|pintame|ilustra|ilustrame|draw|paint)\b', f))


def _auto_mode(message, chat_id, user_id):
    """Resolve intent per turn; retain Work only for an actionable follow-up."""
    from intent_router import auto_mode
    was_work = False
    if chat_id:
        try:
            from models import Chat as _ChatA
            chat = _ChatA.query.filter_by(id=chat_id, user_id=user_id).first()
            was_work = bool(chat and getattr(chat, 'mode', None) == 'work')
        except Exception:
            pass
    return auto_mode(message, was_work)


@app.route('/api/chat/stream', methods=['POST'])
@login_required
def send_message_stream():
    """Streaming chat endpoint â SSE, requires auth"""
    from flask import send_from_directory, Response, stream_with_context
    user_id = session.get('user_id')
    data = request.json or {}
    if gas55_requested(data) and not gas55_enabled():
        return jsonify({'error': 'model_not_found'}), 404
    message = data.get('message', '').strip()
    chat_id = data.get('chat_id')
    model = _normalize_model(data.get('model', 'liquid'))
    language = data.get('language', 'en')
    files_data = data.get('files', [])
    # Keep the per-file image bound even though JSON/base64 requests have more room.
    for attachment in files_data:
        raw = attachment.get('raw_bytes') or ''
        if raw and (len(raw) * 3 // 4 - (len(raw) - len(raw.rstrip('=')))) > MAX_UPLOAD_BYTES:
            return jsonify({'error': 'too_large'}), 413
    mode = data.get('mode', 'chat')
    # local browser v1: Deiza for desktop runs Work's browser on the user's computer
    _local_browser = bool(data.get('local_browser'))
    # deiza auto v1: Chat and Work are one input; 'auto' picks per message
    effort = str(data.get('effort') or data.get('reasoning_effort') or '').strip().lower()[:8] or None
    if effort not in (None, 'low', 'medium', 'high', 'ultra', 'max'):
        effort = None
    if effort == 'ultra' and model != 'fast':
        effort = 'max'
    if mode == 'auto':
        mode = _auto_mode(data.get('message', ''), data.get('chat_id'), session.get('user_id'))
    agent_type = data.get('agent_type', 'coder')
    # Model variant (e.g. 'liquid45' = Liquid 4.5) and "respaldo por cadena" toggle
    model_variant = (data.get('model_variant') or '').strip()[:24] or None
    if str(data.get('model', '')).lower() in ('gas-4.5', 'deiza-gas-4.5'):
        model_variant = 'gas45'
    # plasma 1.0 v1: 'plasma' (or a Plasma id as the model) is the Liquid tier with the Plasma variant
    from plasma_launch import plasma_enabled as _plasma_on, is_plasma_id as _is_plasma_id
    if _is_plasma_id(str(data.get('model', ''))):
        model, model_variant = 'pro', 'plasma'
    if model_variant == 'plasma':
        if not _plasma_on():
            model_variant = None
        else:
            model = 'pro'
    if (str(data.get('model', '')).lower() in ('gas-5.5', 'deiza-gas-5.5') or model_variant == 'gas55') and not gas55_enabled():
        return jsonify({'error': 'model_not_found'}), 404
    chain_fallback = data.get('chain_fallback', True) is not False
    custom_instructions = (data.get('custom_instructions') or '').strip()[:2000] or None
    # Agent mode always uses at least pro
    if mode == 'agent' and model == 'fast':
        model = 'pro'
    if mode == 'work' and model == 'fast':  # deiza work v1: Work needs vision (Liquid or Solid)
        model = 'pro'

    if not message:
        return jsonify({'error': 'Message is required'}), 400
    if len(message) > 32000:
        return jsonify({'error': 'Message too long'}), 400
    if not check_rate_limit(user_id):
        return jsonify({'error': 'Rate limit exceeded. Please wait a moment.'}), 429

    if model == 'vainilla':
        model = 'fast'
    if model not in ('fast', 'pro', 'ultra'):
        model = 'pro' if mode == 'agent' else 'fast'

    # Plan + sub-limit check before setting up stream
    from models import User as UserModel
    user_obj = UserModel.query.get(user_id)
    _chat_grace = False
    # plans v4: Free mode — one model (Liquid 5.1 on its own engine), chat only, its own (bigger) usage
    if user_obj and user_obj.get_plan() == 'free':   # plans v4.1: Free is always Liquid 5.1, no switch
        model, model_variant = 'pro', 'free51'
        user_obj.usage_bucket = 'gratis'
        if mode in ('work', 'agent'):
            mode = 'chat'
        if effort in ('high', 'ultra', 'max'):
            effort = 'medium'
    if user_obj:
        can_use, reason = user_obj.can_use_model_with_sublimit(model)
        _allowed, usage = user_obj.usage_gate()
        if not can_use:
            if reason == 'model_sublimit':
                return jsonify({'error': 'model_sublimit', 'model': model, 'plan': user_obj.get_plan(), 'usage': usage}), 429
            return jsonify({'error': 'plan_required', 'model': model, 'plan': user_obj.get_plan()}), 403
        if not _allowed:
            return jsonify({'error': 'usage_limit', 'usage': usage}), 429
        _chat_grace = usage.get('state') == 'grace'
        if _chat_grace:
            # in chat the courtesy margin is one closing answer with its handoff, not more turns
            from models import UsageWindow as _UWG
            if _UWG.query.filter(_UWG.user_id == user_id, _UWG.model == 'handoff',
                                 _UWG.created_at >= datetime.utcnow() - timedelta(hours=5)).first():
                return jsonify({'error': 'usage_limit', 'usage': dict(usage, state='exhausted', grace_active=False)}), 429

    _admission_key = None
    if chat_id and _redis_client:
        _admission_key = f'deiza:chat:admission:{user_id}:{chat_id}'
        if not _redis_client.set(_admission_key, '1', nx=True, ex=15):
            return jsonify({'error': 'generation_busy'}), 409
        _active = _gen_redis_payload(chat_id)
        if _active and _active.get('status') == 'generating' and time.time() - float(_active.get('ts', 0)) < 300:
            _redis_client.delete(_admission_key)
            return jsonify({'error': 'generation_busy'}), 409
    try:
        from models import Chat, Message as DBMessage
        if chat_id:
            chat = Chat.query.filter_by(id=chat_id, user_id=user_id).first()
            if not chat:
                _pid = data.get('project_id')
                if _pid:
                    from models import Project as _Proj
                    _p = _Proj.query.filter_by(id=_pid, user_id=user_id).first()
                    _pid = _p.id if _p else None
                chat = Chat(user_id=user_id, title=message[:80], project_id=_pid, mode=('work' if mode == 'work' else 'chat'))
                db.session.add(chat)
                db.session.commit()
        else:
            _pid = data.get('project_id')
            if _pid:
                from models import Project as _Proj
                _p = _Proj.query.filter_by(id=_pid, user_id=user_id).first()
                _pid = _p.id if _p else None
            chat = Chat(user_id=user_id, title=message[:80], project_id=_pid, mode=('work' if mode == 'work' else 'chat'))
            db.session.add(chat)
            db.session.commit()
        # deiza work v1: Work can be switched on inside an existing conversation; from then on it is a Work chat
        if mode == 'work' and (getattr(chat, 'mode', None) or 'chat') != 'work':
            chat.mode = 'work'
            db.session.commit()

        # rewind v1: edit a message, regenerate an answer or retry a failed turn without leaving
        # the old turns (or a duplicated user message) in the history the model reads.
        #   regenerate_of = id of an assistant message: its user message is answered again
        #   edit_after    = id of the last message to keep (0 = none): everything after it goes
        _reuse_user = None
        _rehydrated = set()
        _regen_of, _edit_after = data.get('regenerate_of'), data.get('edit_after')
        if chat_id and str(chat_id) == str(chat.id) and (_regen_of is not None or _edit_after is not None):
            try:
                _keep_id = None
                if _regen_of is not None:
                    _target = DBMessage.query.filter_by(id=int(_regen_of), chat_id=chat.id).first()
                    if _target is not None:
                        _reuse_user = (DBMessage.query.filter(DBMessage.chat_id == chat.id, DBMessage.role == 'user',
                                                              DBMessage.id < _target.id)
                                       .order_by(DBMessage.id.desc()).first())
                        if _reuse_user is not None:
                            _keep_id = _reuse_user.id
                else:
                    _keep_id = max(0, int(_edit_after))
                    if _keep_id and not DBMessage.query.filter_by(id=_keep_id, chat_id=chat.id).first():
                        _keep_id = None  # not a message of this chat: append as a normal turn
                if _keep_id is not None:
                    _dropped = (DBMessage.query.filter(DBMessage.chat_id == chat.id, DBMessage.id > _keep_id)
                                .order_by(DBMessage.id).all())
                    _source = _reuse_user or next((m for m in _dropped if m.role == 'user'), None)
                    if _reuse_user is not None:
                        message = _reuse_user.content
                    # The rewound turn keeps its attachments when the client could not resend them.
                    if _source is not None and not files_data:
                        _updir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'uploads')
                        for _att in (_source.attachments_data or []):
                            _f = {'name': _att.get('name', 'file'), 'mime_type': _att.get('mime_type', ''),
                                  'is_image': bool(_att.get('is_image'))}
                            _u = str(_att.get('url') or '')
                            if _att.get('raw_bytes'):
                                _f['raw_bytes'] = _att['raw_bytes']
                            elif _u.startswith('/api/files/'):
                                _fp = os.path.join(_updir, os.path.basename(_u))
                                if os.path.isfile(_fp) and os.path.getsize(_fp) <= 12 * 1024 * 1024:
                                    import base64 as _b64r
                                    with open(_fp, 'rb') as _fh:
                                        _f['raw_bytes'] = _b64r.b64encode(_fh.read()).decode()
                                    _f['url'] = _u
                            if _f.get('raw_bytes'):
                                files_data.append(_f)
                                _rehydrated.add(id(_f))
                    for _m in _dropped:
                        db.session.delete(_m)
                    db.session.commit()
                    logger.info(f'Chat rewind chat={chat.id} keep={_keep_id} dropped={len(_dropped)} '
                                f'regenerate={_reuse_user is not None}')
            except (TypeError, ValueError):
                db.session.rollback()
                _reuse_user = None

        # Build lightweight attachment metadata for persistence
        attachments_to_save = []
        for f in files_data:
            att = {
                'name': f.get('name', 'file'),
                'mime_type': f.get('mime_type', ''),
                'is_image': bool(f.get('is_image') or (f.get('mime_type') or '').startswith('image/')),
            }
            raw = f.get('raw_bytes', '')
            if att['is_image'] and raw and id(f) in _rehydrated and f.get('url'):
                att['url'] = f['url']  # rewind v1: the stored file is reused, not copied again
            elif att['is_image'] and raw:
                url = _persist_chat_image(raw, f.get('mime_type', ''), f.get('name', ''))
                if url:
                    att['url'] = url
                    f['url'] = url  # the model gets this URL to embed the photo in deliverables
                elif len(raw) < 2 * 1024 * 1024:
                    att['raw_bytes'] = raw
            attachments_to_save.append(att)

        if _reuse_user is not None:
            user_message = _reuse_user  # rewind v1: regenerate answers the stored message again
        else:
            user_message = DBMessage(chat_id=chat.id, role='user', content=message)
            if attachments_to_save:
                user_message.attachments_data = attachments_to_save
            db.session.add(user_message)
        db.session.commit()

        history = DBMessage.query.filter_by(chat_id=chat.id).order_by(DBMessage.created_at).all()
        new_chat_id = chat.id
        if _redis_client:
            try:
                _init_gen_key = f'deiza:gen:{new_chat_id}'
                _init_payload = {
                    'status': 'generating', 'chat_id': new_chat_id, 'ts': time.time(), 'started_at': time.time(),
                    'content': '', 'thinking': 'Pensando...' if language == 'es' else 'Thinking...',
                    'sources': [], 'images': [],
                }
                if mode == 'work':
                    import work_agent as _initial_work
                    _init_payload['mode'] = 'work'
                    _initial_ttl = _initial_work.MAX_SECONDS + 600
                else:
                    _initial_ttl = 3600
                _redis_client.setex(_init_gen_key, _initial_ttl, json.dumps(_init_payload))
            except Exception:
                pass
        chat_project_id = chat.project_id
        if _admission_key:
            _redis_client.delete(_admission_key)

    except Exception as e:
        if _admission_key:
            _redis_client.delete(_admission_key)
        logger.error(f'Stream setup error: {e}', exc_info=True)
        db.session.rollback()
        return jsonify({'error': 'Failed to setup stream'}), 500

    # Project context: instructions + extracted file contents (context stuffing —
    # long-context models handle whole files with precision)
    project_context = None
    if chat_project_id:
        try:
            from models import Project as _ProjCtx
            _proj = _ProjCtx.query.filter_by(id=chat_project_id, user_id=user_id).first()
            if _proj:
                _parts = []
                if (_proj.instructions or '').strip():
                    _parts.append('## Instrucciones del proyecto (definidas por el usuario, siguelas con maxima prioridad):\n'
                                  + _proj.instructions.strip())
                _total, _MAX_TOTAL, _MAX_FILE = 0, 200000, 60000
                for _pf in _proj.files:
                    if _pf.is_image:
                        continue
                    _txt = (_pf.content or '')[:_MAX_FILE]
                    if not _txt.strip() or _total + len(_txt) > _MAX_TOTAL:
                        continue
                    _total += len(_txt)
                    _parts.append(f'### Archivo del proyecto: {_pf.name}\n```\n{_txt}\n```')
                if _parts:
                    project_context = ('# CONTEXTO DEL PROYECTO: ' + _proj.name + '\n'
                                       'El usuario trabaja dentro de este proyecto. Usa estos recursos como '
                                       'fuente de verdad y cita su contenido con precision cuando sea relevante.\n\n'
                                       + '\n\n'.join(_parts))
        except Exception as _pe:
            logger.warning(f'Project context build failed: {_pe}')

    # Video generation intent (formerly Deiza Design): keyword-only, checked first
    wants_video = False
    try:
        if _detect_video_intent(message):
            wants_video = True
            mode = 'chat'
    except Exception:
        wants_video = False

    # Image generation intent: cheap keyword prefilter + tiny LLM check
    wants_image = False
    if mode == 'work' and not wants_video:
        # image forge v1: an image request typed with Work selected still gets a real image
        import unicodedata as _ud
        _fw = ''.join(c for c in _ud.normalize('NFKD', (message or '').lower()) if not _ud.combining(c))
        if _image_only_request(_fw):
            mode = 'chat'
    _img_inputs = files_data
    _img_prompt = message
    if mode == 'chat' and not wants_video:
        try:
            _has_img = any(f.get('is_image') or (f.get('mime_type', '') or '').startswith('image/') for f in files_data)
            import unicodedata as _ud0
            _fn = ''.join(c for c in _ud0.normalize('NFKD', (message or '').lower()) if not _ud0.combining(c))
            # an explicit "genera/dibuja/haz una imagen..." needs no classifier (it missed "dibújame")
            wants_image = (not _has_img and _image_only_request(_fn)) or ai_service.detect_image_intent(message, _has_img)
            if not _has_img and len(message or '') < 400:
                # photo edit v2: a photo sent (or made) a few messages ago can be edited by name
                # ("ponle un corte juvenil", "¿y con barba?", "sí, hazlo"): find it and decide with
                # the assistant's last answer as context. Questions are no longer excluded.
                _prev_img, _prev_txt = _recent_chat_image(chat_id, user_id)
                if _prev_img:
                    _by_context = False
                    if not wants_image and not _IMAGE_FOLLOWUP.search(_fn):
                        _by_context = ai_service.detect_image_intent(message, True, context=_prev_txt, earlier=True)
                    if wants_image or _by_context or _IMAGE_FOLLOWUP.search(_fn):
                        # a change to that image: edit it, keeping its shape
                        wants_image = True
                        _img_inputs = list(files_data) + [_prev_img]
                        if _by_context and _prev_txt and len(message or '') < 60:
                            # a bare "sí"/"dale": the change is the one Deiza just proposed
                            _img_prompt = (f'{message}\n\n(The user is accepting this proposal from the assistant: '
                                           f'{_prev_txt[:600]})')
        except Exception as _wie:
            logger.warning(f'image intent: {_wie}')
            wants_image = False

    if _chat_grace and (wants_image or wants_video):
        # the courtesy margin closes work in progress; new images or videos wait for the reset
        return jsonify({'error': 'usage_limit', 'usage': dict(usage, state='exhausted', grace_active=False)}), 429

    _mem_extract = bool(data.get('memory_extract'))
    _stream_memory_ctx = '' if _mem_extract else _build_memory_context(user_obj)
    _skills_ctx = _build_skills_context(user_id, language)
    if _chat_grace:
        _skills_ctx = (_skills_ctx or '') + _CHAT_GRACE_DIRECTIVE.get(language, _CHAT_GRACE_DIRECTIVE['en'])
    # usage v2: filled by ai_service with what the provider reports for every model call
    _usage_acc = {}
    _est_input_chars = len(message or '') + sum(len(str(getattr(_h, 'content', '') or '')) for _h in (history or [])) \
        + len(project_context or '') + len(_stream_memory_ctx or '') + len(_skills_ctx or '')

    def _chat_units(_text_len):
        from models import usage_units as _uu
        if _usage_acc.get('calls'):
            return max(1, _uu(prompt=_usage_acc.get('prompt'), completion=_usage_acc.get('output'),
                              cached=_usage_acc.get('cached'), reasoning=_usage_acc.get('reasoning')))
        # nothing reported (cut before the end): the system prompt (~6k), history, files and answer
        return max(1, _uu(prompt=6000 + _est_input_chars // 4, completion=max(_text_len // 4, 1)))

    def generate():
        full_content = ''
        _tokens_recorded = False
        _stream_sources = []
        _stream_images = []
        _stream_pptx = None
        _stream_pdf = None
        _stream_shot = None
        _stream_plan = None
        _stream_handoff = None
        _stream_work = []  # deiza work v1: trace of the Work agent (no screenshots)
        _stream_thinking = ('Pensando...' if language == 'es' else 'Thinking...')
        client_gone = False
        _completed_normally = False
        _work_billed_units = 0
        _stream_checkpoint = None
        _work_status = 'running'
        _work_reason = None
        _generation_started = time.time()

        # keepalive pump v1: the AI generator runs in a helper thread and hands chunks over a
        # queue, so this generator can emit ": ping" while the model is silent (deck authoring,
        # PDF render, slow research) instead of letting the connection look dead.
        import threading as _thr
        import queue as _q
        import contextvars as _contextvars  # keeps per-request state (GAS 5.5 early access) in the pump
        _PING_EVERY = 12.0
        _pq = _q.Queue()
        _pstop = _thr.Event()
        _usage_lock = _thr.Lock()
        _pump_started = False

        def _pump_start(_g):
            nonlocal _pump_started
            if _pump_started:
                return
            _pump_started = True

            def _run():
                with app.app_context():
                    try:
                        for _it in _g:
                            _pq.put(('item', _it))
                            if _pstop.is_set():
                                break
                        _pq.put(('end', None))
                    except BaseException as _pe:
                        _pq.put(('exc', _pe))
                    finally:
                        try:
                            _g.close()
                        except Exception:
                            pass
            _thr.Thread(target=_contextvars.copy_context().run, args=(_run,), daemon=True, name=f'deiza-stream-{new_chat_id}').start()

        def _pump_next(timeout=None):
            """('item', chunk) | ('ping', None) | ('end', None); re-raises the generator's error."""
            try:
                _kind, _val = _pq.get(timeout=timeout)
            except _q.Empty:
                return ('ping', None)
            if _kind == 'exc':
                raise _val
            return (_kind, _val)

        def _pump_stop():
            _pstop.set()

        def _run_with_pings(_box, _fn, *_a, **_kw):
            """Run a blocking call in a thread, yielding pings meanwhile; returns its result.
            `_box` (caller-owned) exposes the thread and result if the client disconnects."""

            def _w():
                try:
                    _box['r'] = _fn(*_a, **_kw)
                except BaseException as _e:
                    _box['e'] = _e
            _t = _thr.Thread(target=_contextvars.copy_context().run, args=(_w,), daemon=True)
            _box['thread'] = _t
            _t.start()
            while True:
                _t.join(_PING_EVERY)
                if not _t.is_alive():
                    break
                if _gen_key:
                    _gen_save()
                yield ': ping\n\n'
            if 'e' in _box:
                raise _box['e']
            return _box.get('r')

        _gen_key = f'deiza:gen:{new_chat_id}' if _redis_client else None
        _gen_ttl = 3600
        if mode == 'work':
            import work_agent as _work_runtime
            _gen_ttl = _work_runtime.MAX_SECONDS + 600

        def _gen_save(**extra):
            if not _gen_key:
                return
            try:
                _cur_art = locals().get('_candidate_art') or _stream_pptx or _stream_pdf
                _stop_reason = _gen_stop_reason()
                _p = {
                    'status': ('cancelled' if _stop_reason == 'cancelled' else 'interrupted') if _stop_reason else 'generating',
                    'chat_id': new_chat_id, 'ts': time.time(),
                    'started_at': _generation_started,
                    'content': full_content[-120000:] if full_content else '',
                    'thinking': _stream_thinking if _stream_thinking else '',
                    'sources': _stream_sources or [], 'images': (_stream_images or [])[:4],
                    'work': _stream_work[-80:],
                    'shot': _stream_shot,
                    'plan': _stream_plan,
                    'artifact': _cur_art,
                    'mode': mode,
                    'checkpoint': _stream_checkpoint,
                }
                _p.update(extra)
                from generation_state import save_current
                return save_current(_redis_client, _gen_key, _generation_started, _gen_ttl, _p)
            except Exception:
                pass

        def _gen_clear():
            if _gen_key:
                try:
                    from generation_state import clear_current
                    clear_current(_redis_client, _gen_key, _generation_started)
                except Exception:
                    pass

        def _gen_cancelled():
            if not _gen_key:
                return False
            try:
                _cancel_ts = _redis_client.get(_gen_key + ':cancel')
                if _cancel_ts and float(_cancel_ts) >= _generation_started:
                    return True
                _v = _redis_client.get(_gen_key)
                _current = json.loads(_v) if _v else {}
                return (_current.get('status') == 'cancelled'
                        or float(_current.get('started_at', 0)) > _generation_started)
            except Exception:
                return False

        def _gen_stop_reason():
            if _gen_cancelled():
                return 'cancelled'
            if not _gen_key:
                return None
            try:
                _stop = json.loads(_redis_client.get(_gen_key + ':stop') or '{}')
                if float(_stop.get('ts', 0)) >= _generation_started and _stop.get('reason'):
                    return _stop['reason']
            except Exception:
                pass
            return None

        # stream stop check v1 (7-nov-2026): the stream loops asked Redis for a stop twice per chunk, and
        # the live payload they read holds up to 120 KB of content. K3 sends thousands of 1-6 character
        # chunks, so those reads cost more than the answer itself. A stop is now seen within 0.3 s.
        _stop_seen = {'at': -1.0, 'reason': None}

        def _stop_reason_throttled():
            _now = time.time()
            if _stop_seen['reason'] is None and _now - _stop_seen['at'] >= 0.3:
                _stop_seen['at'] = _now
                _stop_seen['reason'] = _gen_stop_reason()
            return _stop_seen['reason']

        # stream stop check v1: Work checks for a stop several times per streamed line; it gets the
        # 0.3 s throttled reads instead of five Redis reads (two of the whole live payload) each time.
        _work_control = {'stop_event': _pstop, 'is_cancelled': lambda: _stop_reason_throttled() == 'cancelled',
                         'interrupt_reason': _stop_reason_throttled,
                         'generation_started': _generation_started}

        def _work_charge(force=False):
            """Charge newly reported usage at round boundaries, and the remaining delta at finalization."""
            nonlocal _work_billed_units
            if mode != 'work' or _mem_extract or (not force and not _usage_acc.get('calls')):
                return
            with _usage_lock:
                from models import User as _WorkUser
                _wu = _WorkUser.query.get(user_id)
                if not _wu:
                    return
                _total = _chat_units(len(full_content))
                _delta = max(0, _total - _work_billed_units)
                if _delta:
                    _wu.record_usage(_delta, billing_model(model, model_variant))
                    db.session.commit()
                    _work_billed_units += _delta

        def _work_usage_gate():
            _work_charge()
            from models import User as _WorkGateUser
            _wu = _WorkGateUser.query.get(user_id)
            if not _wu:
                return False
            _allowed, _usage = _wu.usage_gate()
            _model_allowed, _reason = _wu.can_use_model_with_sublimit(model)
            return _allowed and _model_allowed and _usage.get('state') not in ('grace', 'exhausted')

        def _work_terminal(status, reason=None):
            if mode != 'work':
                return []
            return _step('\x00WORK:' + json.dumps({'type': 'state', 'status': status, **({'reason': reason} if reason else {})}) + '\x00')

        def _gen_finish(status, reason=None):
            if mode == 'work' and _gen_key:
                _stop_reason = _gen_stop_reason()
                if _stop_reason:
                    status, reason = ('cancelled' if _stop_reason == 'cancelled' else 'interrupted'), _stop_reason
                _saved = _gen_save(status=status, reason=reason, checkpoint=_stream_checkpoint)
                try:
                    if _saved:
                        _redis_client.expire(_gen_key, 300)
                except Exception:
                    pass
            else:
                _gen_clear()

        def _strip_artifact_block(_text):
            # the prose around the block; the block's real end is found string-aware by the mapper
            from deiza_mapper.artifacts import strip_artifact_blocks
            return strip_artifact_blocks(_text)

        import re as _re_sse
        _sse = _re_sse.compile(r'\x00(PPTX|PDF):[^\x00]*\x00')

        def _step(chunk):
            nonlocal full_content, _stream_thinking
            if chunk.startswith('\x00THINKING:') and chunk.endswith('\x00'):
                _stream_thinking = chunk[len('\x00THINKING:'):-1]
                return [{'thinking': _stream_thinking}]
            if chunk.startswith('\x00SOURCES:') and chunk.endswith('\x00'):
                try:
                    _src_raw = chunk[len('\x00SOURCES:'):-1]
                    _src_end = _src_raw.rfind(']')
                    if _src_end >= 0:
                        _src_raw = _src_raw[:_src_end + 1]
                    _sources = json.loads(_src_raw)
                    if isinstance(_sources, list):
                        _stream_sources[:] = _sources
                        return [{'sources': _sources}]
                except Exception as _se:
                    logger.debug(f'Sources parse error: {_se}')
                return []
            if chunk.startswith('\x00IMAGES:') and chunk.endswith('\x00'):
                try:
                    _img_raw = chunk[len('\x00IMAGES:'):-1]
                    _img_end = _img_raw.rfind(']')
                    if _img_end >= 0:
                        _img_raw = _img_raw[:_img_end + 1]
                    _images = json.loads(_img_raw)
                    if isinstance(_images, list) and _images:
                        _stream_images[:] = _images
                        return [{'images': _images}]
                except Exception as _ie:
                    logger.debug(f'Images parse error: {_ie}')
                return []
            if chunk.startswith('\x00WORK:') and chunk.endswith('\x00'):
                try:
                    _w = json.loads(chunk[len('\x00WORK:'):-1])
                except Exception:
                    return []
                if isinstance(_w, dict):
                    if _w.get('type') == 'state':
                        nonlocal _work_status, _work_reason
                        _work_status = _w.get('status', 'running')
                        _work_reason = _w.get('reason')
                        _stream_work[:] = [x for x in _stream_work if x.get('type') != 'state'] + [dict(_w)]
                        if _work_status in ('interrupted', 'cancelled'):
                            for _pending in _stream_work:
                                if _pending.get('type') == 'step' and _pending.get('status') == 'run':
                                    _pending.update(status='err', error=_work_reason or _work_status)
                    elif _w.get('type') == 'checkpoint':
                        nonlocal _stream_checkpoint
                        _stream_checkpoint = dict(_w)
                        _stream_work[:] = [x for x in _stream_work if x.get('type') != 'checkpoint'] + [dict(_w)]
                    elif _w.get('type') == 'step':
                        _old = next((x for x in _stream_work if x.get('type') == 'step' and x.get('id') == _w.get('id')), None)
                        if _old:
                            _old.update(_w)
                        else:
                            _stream_work.append(dict(_w))
                    elif _w.get('type') == 'plan':
                        nonlocal _stream_plan
                        _stream_plan = _w.get('items')
                        _stream_work[:] = [x for x in _stream_work if x.get('type') != 'plan'] + [dict(_w)]
                    elif _w.get('type') in ('file', 'note', 'preview'):
                        _stream_work.append(dict(_w))
                    elif _w.get('type') == 'shot' and _w.get('url'):
                        nonlocal _stream_shot
                        _stream_shot = _w.get('img')
                        _stream_work[:] = [x for x in _stream_work if x.get('type') != 'page'] + [{'type': 'page', 'url': _w.get('url'), 'title': _w.get('title', '')}]
                    return [{'work': _w}]
                return []
            if chunk.startswith('\x00PPTX:') and chunk.endswith('\x00'):
                nonlocal _stream_pptx
                _pptx_url = chunk[len('\x00PPTX:'):-1].strip()
                if _pptx_url.startswith('/api/files/'):
                    _stream_pptx = _pptx_artifact(_pptx_url)
                    return [{'artifact': _stream_pptx}]
                return []
            if chunk.startswith('\x00PDF:') and chunk.endswith('\x00'):
                nonlocal _stream_pdf
                _pdf_raw = chunk[len('\x00PDF:'):-1].strip()
                _pdf_url, _, _pdf_q = _pdf_raw.partition('?')
                _pdf_name = None
                if _pdf_q:
                    import urllib.parse as _up
                    _pdf_name = dict(_up.parse_qsl(_pdf_q)).get('name')
                if _pdf_url.startswith('/api/files/'):
                    _stream_pdf = _pdf_artifact(_pdf_url, name=_pdf_name)
                    return [{'artifact': _stream_pdf}]
                return []
            full_content += chunk
            return [{'chunk': chunk}]

        def _persist(partial=False, artifact=None, raw_only=False, reason=None):
            nonlocal _tokens_recorded, full_content
            from models import Message as _DBM, User as _DBU
            _raw_content_len = len(full_content)
            _text = _sse.sub('', full_content).strip()
            _artifact = None if raw_only else (_stream_pptx if _stream_pptx else (_stream_pdf if _stream_pdf else (ai_service._extract_artifact(_text) or _tolerant_artifact(_text))))
            if isinstance(_artifact, dict) and not _artifact.get('type') and _artifact.get('kind'):  # deiza work v1: models sometimes write kind
                _artifact['type'] = _artifact.pop('kind')
            if _artifact:
                _text = _strip_artifact_block(_text)
                if not artifact:
                    if _artifact.get('type') == 'pptx':
                        _artifact = _compile_pptx_artifact(_artifact)
                    elif _artifact.get('type') == 'pdf':
                        _artifact = _compile_pdf_artifact(_artifact, language)
                else:
                    _artifact = artifact
            else:
                _artifact = None if raw_only else (artifact if artifact else ai_service._extract_code_block(_text))
            if not _text.strip():
                if partial:
                    if _stream_work:
                        # work stop text v1: the saved message says why the job stopped
                        _stop_texts = {
                            'cancelled': ('Trabajo detenido. El progreso está guardado.', 'Work stopped. Progress is saved.'),
                            'time_limit': ('He alcanzado el tiempo de esta sesión. El progreso está guardado para continuar.',
                                           'This session reached its time limit. Progress is saved so you can continue.'),
                            'step_limit': ('He alcanzado los pasos de esta sesión. El progreso está guardado para continuar.',
                                           'This session reached its step limit. Progress is saved so you can continue.'),
                            'usage_limit': ('He parado al alcanzar el límite de uso de tu plan. El progreso está guardado para continuar cuando se renueve.',
                                            'I stopped because your plan reached its usage limit. Progress is saved to continue once it renews.'),
                        }
                        _es, _en = _stop_texts.get(reason, ('Trabajo detenido. El progreso está guardado para continuar.',
                                                             'Work stopped. Progress is saved so you can continue.'))
                        _text = _es if language == 'es' else _en
                    elif _artifact:
                        _text = _artifact_delivery_message(_artifact.get('type'), language)
                    else:
                        return None, None
                elif _artifact:
                    _text = _artifact_delivery_message(_artifact.get('type'), language)
                else:
                    _text = ('No he podido generar la respuesta esta vez. '
                             'Vuelve a intentarlo, suele funcionar al reintentar.')
            _msg = _DBM(chat_id=new_chat_id, role='assistant', content=_text, artifact_data=_artifact)
            if _stream_sources or _stream_images or _stream_handoff or _stream_work or _stream_checkpoint or raw_only:
                _meta = {'sources': _stream_sources, 'images': _stream_images}
                if raw_only:
                    _meta.update(incomplete=True, finish_reason='length')
                if _stream_work:
                    _meta['work'] = _stream_work[-120:]
                if _stream_checkpoint:
                    _meta['checkpoint'] = _stream_checkpoint
                if _stream_handoff:
                    _meta['handoff'] = _stream_handoff
                _msg.meta_data = _meta
            db.session.add(_msg)
            try:
                from models import Chat as _ChatP
                _cp = _ChatP.query.get(new_chat_id)
                if _cp:
                    _cp.updated_at = datetime.utcnow()
            except Exception:
                pass
            _estimated_tokens = _chat_units(_raw_content_len)
            db.session.commit()
            _up = _DBU.query.get(user_id)
            if _up and not _mem_extract and not _tokens_recorded:
                if mode == 'work':
                    _work_charge(force=True)
                else:
                    _up.record_usage(_estimated_tokens, billing_model(model, model_variant))
                logger.info(f'Chat usage user={user_id} model={model} units={_estimated_tokens} reported={_usage_acc or "estimate"} grace={_chat_grace}')
            _tokens_recorded = True
            db.session.commit()
            return _msg.id, _artifact

        # ── Image generation path (DZ-Image) ──
        if wants_video:
            # Same engine as the former Deiza Design page, now inline: the job runs in a
            # background thread and we relay its progress as thinking steps.
            try:
                yield f"data: {json.dumps({'chat_id': new_chat_id})}\n\n"
                from models import Message as DBMessageVid, User as UserModelVid
                _uv = UserModelVid.query.get(user_id)
                _can, _reason = (_uv.can_use_model_with_sublimit('design') if _uv else (False, 'auth'))
                if not _can:
                    _txt = ('La generacion de video esta disponible en los planes de pago. Puedes verlos en Planes.'
                            if language == 'es' else 'Video generation is available on paid plans. See Plans.')
                    if _reason == 'model_sublimit':
                        _txt = ('Has alcanzado el limite de generacion de video de tu plan por ahora.'
                                if language == 'es' else 'You have reached your plan\'s video generation limit for now.')
                    vm = DBMessageVid(chat_id=new_chat_id, role='assistant', content=_txt)
                    db.session.add(vm); db.session.commit(); _gen_clear()
                    yield f"data: {json.dumps({'chunk': _txt})}\n\n"
                    yield f"data: {json.dumps({'done': True, 'artifact': None, 'msg_id': vm.id})}\n\n"
                    return
                _aspect = '9:16' if _VIDEO_VERTICAL.search(message or '') else '16:9'
                _dur = 8
                _md = re.search(r'(\d{1,2})\s*(s|seg|segundos|sec|seconds)\b', message or '', re.I)
                if _md:
                    _dur = 4 if int(_md.group(1)) <= 4 else (6 if int(_md.group(1)) <= 6 else 8)
                _vfiles = [f for f in files_data if (f.get('mime_type') or '').startswith(('image/', 'video/')) and f.get('raw_bytes')]
                if not _vfiles:
                    import unicodedata as _udv
                    _fv = ''.join(c for c in _udv.normalize('NFKD', (message or '').lower()) if not _udv.combining(c))
                    if re.search(r'\b(esta foto|esa foto|la foto|esta imagen|esa imagen|la imagen|anima\w*|conviert\w*|hazla|hazlo|de esto|this photo|this image|animate)\b', _fv):
                        _prev_vimg = _last_chat_image(chat_id, user_id)
                        if _prev_vimg and _prev_vimg.get('raw_bytes'):
                            _vfiles = [_prev_vimg]
                _spec = {'mode': 'video', 'scenes': [{'prompt': message, 'duration': _dur}],
                         'aspect_ratio': _aspect, 'files': _vfiles}
                _vid_pending = {'aspect': _aspect, 'started': time.time(), 'kind': 'video'}
                try:
                    yield f"data: {json.dumps({'image_pending': _vid_pending})}\n\n"
                except GeneratorExit:
                    client_gone = True
                _job = _start_design_video_job(user_id, _spec, language)
                _step1 = 'Haciendo un boceto del vídeo...' if language == 'es' else 'Creating video sketch...'
                try:
                    yield f"data: {json.dumps({'thinking': _step1})}\n\n"
                except GeneratorExit:
                    client_gone = True
                _stream_thinking = _step1
                _gen_save(image=_vid_pending)
                time.sleep(0.8)

                _step2 = 'Generando vídeo con Deiza Motion...' if language == 'es' else 'Generating video with Deiza Motion...'
                if not client_gone:
                    try:
                        yield f"data: {json.dumps({'thinking': _step2})}\n\n"
                    except GeneratorExit:
                        client_gone = True
                _stream_thinking = _step2
                _gen_save(image=_vid_pending)

                _t0 = time.time(); _job_data = None
                _step3_shown = False
                _last_vid_ping = time.time()
                _last_vid_tick = 0
                while time.time() - _t0 < 540:
                    if _gen_cancelled():
                        _gen_clear()
                        return
                    _job_data = _design_job_get(_job) or {}
                    if _job_data.get('status') in ('done', 'error'):
                        break
                    _el = int(time.time() - _t0)
                    if _el >= 20 and not _step3_shown:
                        _step3 = 'Renderizando y poniendo los últimos detalles...' if language == 'es' else 'Rendering and applying finishing touches...'
                        _step3_shown = True
                        _stream_thinking = _step3
                        _gen_save(image=_vid_pending)
                        _last_vid_ping = time.time()
                        _last_vid_tick = _el
                        if not client_gone:
                            try:
                                yield f"data: {json.dumps({'thinking': _step3})}\n\n"
                            except GeneratorExit:
                                client_gone = True
                    elif _el >= _last_vid_tick + 20 and not client_gone:
                        _last_vid_tick = _el
                        _last_vid_ping = time.time()
                        _gen_save(image=_vid_pending)
                        try:
                            yield f"data: {json.dumps({'thinking': _stream_thinking + f' {_el}s'})}\n\n"
                        except GeneratorExit:
                            client_gone = True
                    elif time.time() - _last_vid_ping >= 12.0 and not client_gone:
                        _last_vid_ping = time.time()
                        try:
                            yield ': ping\n\n'
                        except GeneratorExit:
                            client_gone = True
                    time.sleep(2)
                if not _job_data or _job_data.get('status') != 'done' or not _job_data.get('video_url'):
                    _detail = (_job_data or {}).get('detail') or (_job_data or {}).get('error') or ''
                    _txt = ('No he podido generar el video esta vez. Prueba a describir la escena de otra forma.'
                            if language == 'es' else 'I could not generate the video this time. Try describing the scene differently.')
                    if _detail:
                        _txt += f' ({str(_detail)[:120]})'
                    vm = DBMessageVid(chat_id=new_chat_id, role='assistant', content=_txt)
                    db.session.add(vm); db.session.commit(); _gen_clear()
                    yield f"data: {json.dumps({'chunk': _txt})}\n\n"
                    yield f"data: {json.dumps({'done': True, 'artifact': None, 'msg_id': vm.id})}\n\n"
                    return
                _ts = int(datetime.utcnow().timestamp())
                _note = (_job_data.get('text') or '').strip() or ('Aqui tienes tu video.' if language == 'es' else 'Here is your video.')
                _vid_art = {'name': f'video_{_ts}.mp4', 'type': 'video', 'url': _job_data['video_url'],
                            'aspect': _aspect, 'duration': _job_data.get('duration')}
                vm = DBMessageVid(chat_id=new_chat_id, role='assistant', content=_note, artifact_data=_vid_art)
                db.session.add(vm)
                try:
                    from models import Chat as _ChatVid
                    _cv = _ChatVid.query.get(new_chat_id)
                    if _cv:
                        _cv.updated_at = datetime.utcnow()
                except Exception:
                    pass
                db.session.commit(); _gen_clear()
                yield f"data: {json.dumps({'chunk': _note})}\n\n"
                yield f"data: {json.dumps({'done': True, 'artifact': _vid_art, 'msg_id': vm.id})}\n\n"
            except GeneratorExit:
                _gen_clear()
            except Exception as _ve:
                logger.error(f'Video generation stream error: {_ve}', exc_info=True)
                _gen_clear()
                yield f"data: {json.dumps({'error': 'video_failed'})}\n\n"
            return

        if wants_image:
            try:
                yield f"data: {json.dumps({'chat_id': new_chat_id})}\n\n"
                # image forge v1: the shape is known before generating; the chat draws the
                # placeholder with it, also after leaving and coming back (gen payload).
                try:
                    _img_aspect = ai_service.image_aspect(message, _img_inputs)
                except Exception:
                    _img_aspect = '1:1'
                _img_pending = {'aspect': _img_aspect, 'started': time.time()}
                try:
                    yield f"data: {json.dumps({'image_pending': _img_pending})}\n\n"
                except GeneratorExit:
                    client_gone = True
                _step1 = 'Haciendo un boceto...' if language == 'es' else 'Creating sketch...'
                try:
                    yield f"data: {json.dumps({'thinking': _step1})}\n\n"
                except GeneratorExit:
                    client_gone = True
                _stream_thinking = _step1
                _gen_save(image=_img_pending)
                time.sleep(0.4)
                _step2 = 'Generando imagen con Deiza Image...' if language == 'es' else 'Generating image with Deiza Image...'
                if not client_gone:
                    try:
                        yield f"data: {json.dumps({'thinking': _step2})}\n\n"
                    except GeneratorExit:
                        client_gone = True
                        client_gone = True
                _stream_thinking = _step2
                _gen_save(image=_img_pending)
                _img_box = {}
                result = yield from _run_with_pings(_img_box, ai_service.generate_image, _img_prompt, _img_inputs, language, aspect=_img_aspect)
                if result and result.get('data_url'):
                    _step3 = 'Poniendo los últimos detalles...' if language == 'es' else 'Applying finishing touches...'
                    if not client_gone:
                        try:
                            yield f"data: {json.dumps({'thinking': _step3})}\n\n"
                        except GeneratorExit:
                            client_gone = True
                            client_gone = True
                    _stream_thinking = _step3
                    _gen_save(image=_img_pending)
                    time.sleep(0.3)
                from models import Message as DBMessageImg, User as UserModelImg, IMAGE_RAW_COST
                if result and not result.get('data_url') and result.get('text'):
                    # The model answered with words (a clarifying question / refusal) — show them, no charge
                    _txt = result['text'].strip()
                    img_msg = DBMessageImg(chat_id=new_chat_id, role='assistant', content=_txt)
                    db.session.add(img_msg)
                    db.session.commit()
                    _gen_clear()
                    yield f"data: {json.dumps({'chunk': _txt})}\n\n"
                    yield f"data: {json.dumps({'done': True, 'artifact': None, 'msg_id': img_msg.id})}\n\n"
                    return
                if not result:
                    _err = ('No he podido generar la imagen esta vez. Vuelve a intentarlo.'
                            if language == 'es' else 'I could not generate the image this time. Please try again.')
                    img_msg = DBMessageImg(chat_id=new_chat_id, role='assistant', content=_err)
                    db.session.add(img_msg)
                    db.session.commit()
                    _gen_clear()
                    yield f"data: {json.dumps({'chunk': _err})}\n\n"
                    yield f"data: {json.dumps({'done': True, 'artifact': None, 'msg_id': img_msg.id})}\n\n"
                    return
                _note = (result.get('text') or '').strip()
                if not _note:
                    _note = 'Aqui tienes tu imagen.' if language == 'es' else 'Here is your image.'
                _ts = int(datetime.utcnow().timestamp())
                # Store the image as a file and reference it by URL: base64 in the message row
                # made chat restores multi-megabyte and slow.
                _img_content = result['data_url']
                try:
                    _head, _b64 = result['data_url'].split(',', 1)
                    _img_mime = result.get('mime') or _head.replace('data:', '').split(';')[0] or 'image/png'
                    _img_url = _persist_chat_image(_b64, _img_mime, f'imagen_{_ts}.png', generated=True)
                    if _img_url:
                        _img_content = _img_url
                except Exception:
                    pass
                _img_artifact = {'name': f'imagen_{_ts}.png', 'type': 'image', 'content': _img_content, 'aspect': result.get('aspect') or _img_aspect}
                img_msg = DBMessageImg(chat_id=new_chat_id, role='assistant', content=_note, artifact_data=_img_artifact)
                db.session.add(img_msg)
                _u = UserModelImg.query.get(user_id)
                if _u:
                    _u.record_usage(IMAGE_RAW_COST, 'image')
                try:
                    from models import Chat as _ChatImg
                    _ci = _ChatImg.query.get(new_chat_id)
                    if _ci:
                        _ci.updated_at = datetime.utcnow()
                except Exception:
                    pass
                db.session.commit()
                _gen_clear()
                if not client_gone:
                    try:
                        yield f"data: {json.dumps({'chunk': _note})}\n\n"
                        yield f"data: {json.dumps({'done': True, 'artifact': _img_artifact, 'msg_id': img_msg.id})}\n\n"
                    except GeneratorExit:
                        client_gone = True
            except GeneratorExit:
                _gen_clear()
                pass
            except Exception as _ie:
                logger.error(f'Image generation stream error: {_ie}', exc_info=True)
                db.session.rollback()
                _gen_clear()
                _err = ('No he podido generar la imagen esta vez. Vuelve a intentarlo.'
                        if language == 'es' else 'I could not generate the image this time. Please try again.')
                yield f"data: {json.dumps({'error': _err})}\n\n"
            return

        from conversation_context import chat_silence_timeout
        _MAX_SILENCE = 240 if mode == 'work' else chat_silence_timeout(model, liquid55_enabled(), model_variant)
        # Long answers (a whole document or code bundle on a reasoning engine) take well over 10 min;
        # the silence watchdog already catches a stalled engine.
        _MAX_TOTAL = _work_runtime.MAX_SECONDS + 330 if mode == 'work' else 1800
        _gen_start = time.time()
        _last_content = _gen_start
        try:
            _last_redis = time.time()
            prior_history = history[:-1] if (history and getattr(history[-1], 'role', '') == 'user') else history
            if mode == 'work':
                import work_agent as _work_agent
                _gen = _work_agent.stream(message=message, history=prior_history, model=model, language=language,
                                          files=files_data, user_id=user_id, chat_id=new_chat_id,
                                          project_context=project_context, memory_context=_stream_memory_ctx,
                                          custom_instructions=custom_instructions, skills_context=_skills_ctx,
                                          usage_sink=_usage_acc, effort=effort, variant=model_variant,
                                          local_browser=_local_browser, control=_work_control, usage_gate=_work_usage_gate)
            else:
              _gen = ai_service.stream_message(message=message, history=prior_history, model=model, language=language,
                                             files=files_data, mode=mode, agent_type=agent_type,
                                             project_context=project_context, memory_context=_stream_memory_ctx,
                                             variant=model_variant, fallback=chain_fallback,
                                             custom_instructions=custom_instructions,
                                             skills_context=_skills_ctx, usage_sink=_usage_acc, effort=effort)
            yield f"data: {json.dumps({'chat_id': new_chat_id})}\n\n"
            if _gen_key:
                _gen_save()
            _pump_start(_gen)
            while True:
                _stop_reason = _stop_reason_throttled()
                if _stop_reason:
                    _work_control['cancelled'] = _stop_reason == 'cancelled'
                    _pump_stop()
                    if mode == 'work':
                        raise _work_runtime.WorkInterrupted(_stop_reason)
                    raise InterruptedError('Generation cancelled')
                _kind, _chunk = _pump_next(_PING_EVERY)
                _stop_reason = _stop_reason_throttled()
                if _stop_reason:
                    _work_control['cancelled'] = _stop_reason == 'cancelled'
                    _pump_stop()
                    if mode == 'work':
                        raise _work_runtime.WorkInterrupted(_stop_reason)
                    raise InterruptedError('Generation cancelled')
                if time.time() - _gen_start > _MAX_TOTAL:
                    _pump_stop()
                    raise TimeoutError('Generation total deadline exceeded')
                if _kind == 'end':
                    if mode == 'work' and _work_status != 'completed':
                        raise RuntimeError('Work did not complete')
                    break
                if _kind == 'ping':
                    if time.time() - _last_content > _MAX_SILENCE:
                        logger.warning(f'Generation watchdog: {_MAX_SILENCE}s silence, stopping: chat={new_chat_id}')
                        _pump_stop()
                        raise TimeoutError('Generation silence deadline exceeded')
                    # Nothing from the model for a while (deck authoring, PDF render, slow search):
                    # keep bytes flowing so browsers and proxies do not give the stream up for dead.
                    yield ': ping\n\n'
                    if _gen_key:
                        _gen_save()
                    continue
                if _kind == 'item':
                    _last_content = time.time()
                for _ev in _step(_chunk):
                    yield f"data: {json.dumps(_ev)}\n\n"
                if _gen_key and (time.time() - _last_redis) > 0.7:
                    _gen_save()
                    _last_redis = time.time()
            _completed_normally = True
        except GeneratorExit:
            # Client closed the connection (stop button / page close / device sleep) --
            # do NOT kill the task: keep consuming server-side and publish live progress
            # to Redis so any device can resume watching. The stop button now works via
            # POST /api/chats/<id>/cancel, which sets status=cancelled in Redis.
            client_gone = True
            logger.info(f'Client disconnected, continuing in background: chat={new_chat_id}')
        except Exception as e:
            import traceback as _tb, sys as _sys
            print(f'[STREAM ERROR] type={type(e).__name__} msg={str(e)[:400]}', file=_sys.stderr, flush=True)
            _tb.print_exc(file=_sys.stderr)
            _sys.stderr.flush()
            logger.error(f'Stream error: {e}', exc_info=True)
            _pump_stop()
            _reason = 'cancelled' if _gen_cancelled() else getattr(e, 'reason', _work_reason or 'connection')
            if mode == 'work':
                for _state_ev in _work_terminal('cancelled' if _reason == 'cancelled' else 'interrupted', _reason):
                    try:
                        yield f"data: {json.dumps(_state_ev)}\n\n"
                    except GeneratorExit:
                        client_gone = True
            if full_content or (mode == 'work' and _stream_work):
                try:
                    _persist(partial=True, raw_only=_reason == 'output_limit', reason=_reason)
                except Exception:
                    db.session.rollback()
            else:
                try:
                    db.session.rollback()
                except Exception:
                    pass
            friendly = ('Deiza no esta disponible en este momento. Intentelo de nuevo en unos segundos.'
                        if language == 'es' else 'Deiza is temporarily unavailable. Please try again in a few seconds.')
            if mode == 'work':
                _messages = {
                    'cancelled': ('Trabajo detenido. El progreso está guardado.', 'Work stopped. Progress is saved.'),
                    'time_limit': ('He alcanzado el tiempo de esta sesión. El progreso está guardado para continuar.', 'This session reached its time limit. Progress is saved so you can continue.'),
                    'step_limit': ('He alcanzado los pasos de esta sesión. El progreso está guardado para continuar.', 'This session reached its step limit. Progress is saved so you can continue.'),
                    'usage_limit': ('He guardado el progreso al alcanzar el límite de uso.', 'Progress is saved because the usage limit was reached.'),
                    'output_limit': ('He alcanzado el límite de esta respuesta. Puedes pedir «continúa» para seguir.', 'This response reached its output limit. Ask me to continue.'),
                }
                friendly = _messages.get(_reason, ('El trabajo se ha interrumpido. El progreso está guardado para continuar.',
                                                  'Work was interrupted. Progress is saved so you can continue.'))[0 if language == 'es' else 1]
            if _reason == 'output_limit':
                friendly = ('He alcanzado el límite de esta respuesta. El texto generado está guardado; pide «continúa» para seguir.'
                            if language == 'es' else 'This response reached its output limit. The generated text is saved; ask me to continue.') if full_content else (
                            'He alcanzado el límite de esta respuesta. Puedes bajar el esfuerzo o pedir una respuesta más breve.'
                            if language == 'es' else 'This response reached its output limit. Try lower effort or a shorter answer.')
            try:
                if not client_gone:
                    _error_event = {'error': friendly}
                    if _reason == 'output_limit':
                        _error_event.update(code='output_limit', partial=bool(full_content))
                    yield f"data: {json.dumps(_error_event)}\n\n"
            except GeneratorExit:
                client_gone = True
            finally:
                _gen_finish('cancelled' if _reason == 'cancelled' else 'interrupted', _reason)
            return
        finally:
            # Record tokens for aborted/cancelled streams (only while the client is still here).
            # Normal completions are charged once, in _persist() below.
            if not client_gone and not _completed_normally and not _tokens_recorded and (full_content or _usage_acc.get('calls')) and not _mem_extract:
                _abort_tokens = _chat_units(len(full_content))
                try:
                    from models import User as _AbortUser
                    _au = _AbortUser.query.get(user_id)
                    if _au:
                        if mode == 'work':
                            _work_charge(force=True)
                        else:
                            _au.record_usage(_abort_tokens, billing_model(model, model_variant))
                        db.session.commit()
                    logger.info(f'Abort tokens: {_abort_tokens} for user {user_id}')
                except Exception as _fe:
                    logger.warning(f'Failed abort token record: {_fe}')

        # ── Background continuation (client disconnected) ──────────────────────────
        # The generator already received GeneratorExit, so NO yields are allowed here.
        if client_gone:
            _bg_error = None
            _last_redis = time.time()
            while True:
                _stop_reason = _stop_reason_throttled()
                if _stop_reason:
                    logger.info(f'Generation cancelled by user: chat={new_chat_id}')
                    _work_control['cancelled'] = _stop_reason == 'cancelled'
                    _pump_stop()
                    _bg_error = _work_runtime.WorkInterrupted(_stop_reason) if mode == 'work' else InterruptedError('Generation cancelled')
                    break
                if time.time() - _gen_start > _MAX_TOTAL or time.time() - _last_content > _MAX_SILENCE:
                    _bg_error = TimeoutError('Background generation deadline exceeded')
                    _pump_stop()
                    break
                if (time.time() - _last_redis) > 0.7:
                    _gen_save()
                    _last_redis = time.time()
                if _bg_error is not None:
                    break
                try:
                    if not _pump_started:
                        _pump_start(_gen)
                    _kind, _chunk = _pump_next(2.0)
                    if _kind == 'end':
                        if mode == 'work' and _work_status != 'completed':
                            _bg_error = RuntimeError('Work did not complete')
                        break
                    if _kind == 'ping':
                        continue
                except Exception as _ge:
                    _bg_error = _ge
                    logger.error(f'Background stream error chat={new_chat_id}: {_ge}', exc_info=True)
                    break
                try:
                    _last_content = time.time()
                    _step(_chunk)
                except GeneratorExit:
                    # Worker shutting down / stream fully torn down -- persist what we have
                    _bg_error = _bg_error or 'shutdown'
                    break
                except Exception as _ste:
                    _bg_error = _ste
                    logger.error(f'Background step error chat={new_chat_id}: {_ste}', exc_info=True)
                    break
            try:
                # Always persist first before clearing Redis so messages and work trace are NEVER lost!
                if _bg_error or _gen_cancelled():
                    _bg_reason = 'cancelled' if _gen_cancelled() else getattr(_bg_error, 'reason', _work_reason or 'connection')
                    _work_terminal('cancelled' if _bg_reason == 'cancelled' else 'interrupted', _bg_reason)
                    _msg_id, _art = _persist(partial=True, reason=_bg_reason)
                    logger.info(f'Partial response saved on bg stop: chat={new_chat_id} msg={_msg_id} len={len(full_content)}')
                else:
                    _msg_id, _art = _persist(partial=False)
                    logger.info(f'Background generation finished: chat={new_chat_id} msg={_msg_id} len={len(full_content)}')
            except Exception as _pe:
                logger.error(f'Background persist failed: {_pe}', exc_info=True)
                db.session.rollback()
            finally:
                if _gen_key:
                    _gen_finish(('cancelled' if _gen_cancelled() else 'interrupted') if _bg_error else 'done',
                                _work_reason if _bg_error else None)
            return

        # ── Connected path — stream finished normally, finalize and send `done` ──
        _candidate_art = _stream_pptx or _stream_pdf or (ai_service._extract_artifact(full_content) or _tolerant_artifact(full_content) or ai_service._extract_code_block(full_content))
        if mode == 'work' and not _candidate_art:
            try:
                for w in reversed(_stream_work):
                    if w.get('type') == 'preview' and w.get('fid'):
                        _k = (w.get('kind') or '').lower()
                        if _k in ('pptx', 'deck', 'slides') or str(w['fid']).endswith('.pptx'):
                            _candidate_art = _pptx_artifact('/api/files/' + w['fid'])
                        else:
                            _candidate_art = _pdf_artifact('/api/files/' + w['fid'])
                        break
            except Exception:
                pass
        if _candidate_art:
            _cbox = {}
            try:
                _is_deck = (_candidate_art.get('type') == 'pptx' or str(_candidate_art.get('name', '')).endswith('.pptx'))
                _is_pdf = (_candidate_art.get('type') == 'pdf' or str(_candidate_art.get('name', '')).endswith('.pdf'))
                _stream_thinking = (('Compilando presentación PowerPoint...' if language == 'es' else 'Compiling PowerPoint presentation...')
                                    if _is_deck else ('Compilando documento PDF...' if language == 'es' else 'Compiling document PDF...') if _is_pdf else ('Compilando documento...' if language == 'es' else 'Compiling document...'))
                if _gen_key:
                    _gen_save()
                if _is_deck:
                    _candidate_art = yield from _run_with_pings(_cbox, _compile_pptx_artifact, _candidate_art)
                elif _is_pdf:
                    _candidate_art = yield from _run_with_pings(_cbox, _compile_pdf_artifact, _candidate_art, language)
            except GeneratorExit:
                # The client left while the deck was compiling: finish silently and persist,
                # the poller / next visit will show the message. No more yields allowed.
                client_gone = True
                try:
                    _cbox['thread'].join()
                except Exception:
                    pass
                if 'r' in _cbox:
                    _candidate_art = _cbox['r']
            except Exception as _cpe:
                logger.warning(f'pptx compile failed: {_cpe}')
        if not full_content.strip():
            if _candidate_art:
                full_content = _artifact_delivery_message(_candidate_art.get('type'), language)
            else:
                full_content = ('No he podido generar la respuesta esta vez. '
                                'Vuelve a intentarlo, suele funcionar al reintentar.')
            if not client_gone:
                yield f"data: {json.dumps({'chunk': full_content})}\n\n"
        if _chat_grace and not client_gone and full_content.strip():
            try:
                yield f"data: {json.dumps({'thinking': 'Preparando el traspaso...' if language == 'es' else 'Preparing the handoff...'})}\n\n"
                _hbox = {}
                _stream_handoff = yield from _run_with_pings(_hbox, _build_chat_handoff, history, message, full_content, language)
                if _stream_handoff:
                    try:
                        from models import User as _HU
                        _hu = _HU.query.get(user_id)
                        if _hu:
                            _hu.record_usage(0, 'handoff')   # marks the courtesy answer as given
                            db.session.commit()
                    except Exception:
                        db.session.rollback()
                    yield f"data: {json.dumps({'handoff': _stream_handoff})}\n\n"
            except GeneratorExit:
                client_gone = True
            except Exception as _hoe:
                logger.warning(f'chat handoff failed: {_hoe}')
        if _gen_cancelled():
            _pump_stop()
            for _state_ev in _work_terminal('cancelled', 'cancelled'):
                if not client_gone:
                    yield f"data: {json.dumps(_state_ev)}\n\n"
            _persist(partial=True, artifact=_candidate_art)
            _gen_finish('cancelled', 'cancelled')
            if not client_gone:
                yield f"data: {json.dumps({'error': 'Trabajo detenido.' if language == 'es' else 'Work stopped.'})}\n\n"
            return
        _msg_id, _artifact = _persist(partial=False, artifact=_candidate_art)
        if client_gone:
            _gen_clear()
            logger.info(f'Persisted after client left during compile: chat={new_chat_id} msg={_msg_id}')
            return
        _gen_finish('done')
        _art_info = f"name={_artifact.get('name','?')} content_len={len(_artifact.get('content',''))}" if _artifact else 'NONE'
        logger.info(f'DONE event: artifact={_art_info} full_content_len={len(full_content)} tokens={max(len(full_content) // 4, 1)}')
        _done = {'done': True, 'artifact': _artifact, 'msg_id': _msg_id}
        if _chat_grace:
            _done['usage_state'] = 'grace'
            if _stream_handoff:
                _done['handoff'] = _stream_handoff
        yield f"data: {json.dumps(_done)}\n\n"

    origin = request.headers.get('Origin', '')
    cors_headers = {
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',
        'Content-Type': 'text/event-stream',
    }
    if origin in _allowed_origins:
        cors_headers['Access-Control-Allow-Origin'] = origin
        cors_headers['Access-Control-Allow-Credentials'] = 'true'
        cors_headers['Vary'] = 'Origin'

    return Response(stream_with_context(generate()), mimetype='text/event-stream', headers=cors_headers)


# ───────────────────── Background generation live status ─────────────────────
# When the client's SSE connection drops, generate() keeps running server-side
# (continues consuming the AI stream, persists the message at the end) and
# publishes live progress to Redis under `deiza:gen:{chat_id}`. These endpoints
# let any device resume watching ("cargando" + partial content) and let the
# stop button actually abort the background task.

_GEN_PREFIX = 'deiza:gen:'


def _gen_redis_payload(chat_id):
    if not _redis_client:
        return None
    try:
        _v = _redis_client.get(f'{_GEN_PREFIX}{chat_id}')
        if not _v:
            return None
        _p = json.loads(_v)
        if (_p.get('mode') == 'work' and _p.get('status') == 'generating'
                and time.time() - float(_p.get('ts', 0)) > 300):
            # A dead worker must not look busy for the entire (potentially eight-hour) TTL.
            # The stop marker also prevents a delayed worker from resuming browser actions.
            _reason = 'worker_unavailable'
            _redis_client.setex(f'{_GEN_PREFIX}{chat_id}:stop', 86400,
                                json.dumps({'ts': time.time(), 'reason': _reason}))
            _p.update(status='interrupted', reason=_reason)
            _work = [dict(w) for w in _p.get('work', []) if w.get('type') != 'state']
            for _step in _work:
                if _step.get('type') == 'step' and _step.get('status') == 'run':
                    _step.update(status='err', error=_reason)
            _work.append({'type': 'state', 'status': 'interrupted', 'reason': _reason})
            _p['work'] = _work
            if isinstance(_p.get('checkpoint'), dict):
                _p['checkpoint']['reason'] = _reason
                _redis_client.setex(f'deiza:work:checkpoint:{chat_id}', 86400, json.dumps(_p['checkpoint']))
            _redis_client.setex(f'{_GEN_PREFIX}{chat_id}', 300, json.dumps(_p))
        return _p
    except Exception as _gre:
        logger.debug(f'gen payload error: {_gre}')
        return None


@app.route('/api/chats/generations', methods=['GET'])
@login_required
def list_generations():
    """Chats of this user that have an in-flight background generation."""
    if not _redis_client:
        return jsonify({'generations': {}})
    user_id_s = session.get('user_id')
    try:
        from models import Chat as _GChat
        out = {}
        _keys = list(_redis_client.scan_iter(match=_GEN_PREFIX + '*', count=200))
        if not _keys:
            return jsonify({'generations': {}})
        _mine = set(cid for (cid,) in db.session.query(_GChat.id).filter_by(user_id=user_id_s).all())
        for _k in _keys:
            try:
                # gen list v2: redis returns bytes keys; ":cancel"/":stop" markers are not generations
                _k = _k.decode() if isinstance(_k, bytes) else str(_k)
                _tail = _k[len(_GEN_PREFIX):]
                if not _tail.isdigit():
                    continue
                _cid = int(_tail)
                if _cid not in _mine:
                    continue
                _p = _gen_redis_payload(_cid)
                if not _p or _p.get('status') != 'generating':
                    continue
                if time.time() - float(_p.get('ts', 0)) > 3600:
                    continue
                out[str(_cid)] = {
                    'status': 'generating',
                    'content': _p.get('content', ''),
                    'thinking': _p.get('thinking', ''),
                    'ts': _p.get('ts', 0),
                    **({'image': _p['image']} if _p.get('image') else {}),
                }
            except Exception:
                continue
        return jsonify({'generations': out})
    except Exception as _le:
        logger.warning(f'list_generations error: {_le}')
        return jsonify({'generations': {}})


@app.route('/api/chats/<int:chat_id>/gen', methods=['GET'])
@login_required
def get_generation(chat_id):
    """Live progress of a specific background generation (for polling)."""
    if not _redis_client:
        return jsonify({'status': 'none', 'error': 'none'}), 200
    from models import Chat as _G2
    if not _G2.query.filter_by(id=chat_id, user_id=session.get('user_id')).first():
        return jsonify({'error': 'not found'}), 404
    _p = _gen_redis_payload(chat_id)
    if not _p:
        return jsonify({'status': 'none', 'error': 'none'}), 200
    return jsonify({
        'chat_id': chat_id,
        'status': _p.get('status', 'generating'),
        'content': _p.get('content', ''),
        'thinking': _p.get('thinking', ''),
        'sources': _p.get('sources', []),
        'images': _p.get('images', []),
        'ts': _p.get('ts', 0),
        'work': _p.get('work', []),
        'shot': _p.get('shot'),
        'plan': _p.get('plan'),
        'artifact': _p.get('artifact'),
        'mode': _p.get('mode', 'chat'),
        'reason': _p.get('reason'),
        'checkpoint': _p.get('checkpoint'),
        **({'image': _p['image']} if _p.get('image') else {}),
    })


@app.route('/api/chats/<int:chat_id>/cancel', methods=['POST'])
@login_required
def cancel_generation(chat_id):
    """Abort an in-flight (possibly background) generation. The background loop
    checks this flag between chunks and stops, persisting a partial response."""
    if not _redis_client:
        return jsonify({'cancelled': False})
    from models import Chat as _G3
    if not _G3.query.filter_by(id=chat_id, user_id=session.get('user_id')).first():
        return jsonify({'error': 'not found'}), 404
    try:
        _v = _redis_client.get(f'{_GEN_PREFIX}{chat_id}')
        if not _v:
            return jsonify({'cancelled': False})
        _p = json.loads(_v)
        if _p.get('status') != 'generating':
            return jsonify({'cancelled': False})
        _p['status'] = 'cancelled'
        _redis_client.setex(f'{_GEN_PREFIX}{chat_id}:cancel', 86400, str(time.time()))
        _redis_client.setex(f'{_GEN_PREFIX}{chat_id}', 120, json.dumps(_p))
        return jsonify({'cancelled': True})
    except Exception as _ce:
        logger.warning(f'cancel_generation error: {_ce}')
        return jsonify({'cancelled': False})


# ──────────────────────────── Projects ────────────────────────────

@app.route('/api/projects', methods=['GET'])
@login_required
def list_projects():
    from models import Project
    uid = session.get('user_id')
    projects = Project.query.filter_by(user_id=uid).order_by(Project.updated_at.desc()).all()
    return jsonify({'projects': [p.to_dict() for p in projects]})


@app.route('/api/projects', methods=['POST'])
@login_required
def create_project():
    from models import Project, User as _PU, PLANS
    uid = session.get('user_id')
    data = request.json or {}
    name = (data.get('name') or '').strip()[:120]
    if not name:
        return jsonify({'error': 'Nombre requerido'}), 400
    user = _PU.query.get(uid)
    plan_info = PLANS.get(user.get_plan(), PLANS['free'])
    limit = plan_info.get('projects', 1)
    if Project.query.filter_by(user_id=uid).count() >= limit:
        return jsonify({'error': 'project_limit', 'limit': limit, 'plan': user.get_plan()}), 403
    p = Project(user_id=uid, name=name, instructions=(data.get('instructions') or '')[:8000])
    db.session.add(p)
    db.session.commit()
    return jsonify({'project': p.to_dict()})


@app.route('/api/projects/<int:pid>', methods=['GET'])
@login_required
def get_project(pid):
    from models import Project
    uid = session.get('user_id')
    p = Project.query.filter_by(id=pid, user_id=uid).first()
    if not p:
        return jsonify({'error': 'Proyecto no encontrado'}), 404
    chats = [{'id': c.id, 'title': c.title, 'updated_at': c.updated_at.isoformat(),
              'message_count': len(c.messages)} for c in sorted(p.chats, key=lambda c: c.updated_at, reverse=True)]
    return jsonify({'project': p.to_dict(with_files=True), 'chats': chats})


@app.route('/api/projects/<int:pid>', methods=['PATCH'])
@login_required
def update_project(pid):
    from models import Project
    uid = session.get('user_id')
    p = Project.query.filter_by(id=pid, user_id=uid).first()
    if not p:
        return jsonify({'error': 'Proyecto no encontrado'}), 404
    data = request.json or {}
    if 'name' in data and (data['name'] or '').strip():
        p.name = data['name'].strip()[:120]
    if 'instructions' in data:
        p.instructions = (data['instructions'] or '')[:8000]
    p.updated_at = datetime.utcnow()
    db.session.commit()
    return jsonify({'project': p.to_dict()})


@app.route('/api/projects/<int:pid>', methods=['DELETE'])
@login_required
def delete_project(pid):
    from models import Project, Chat as _PChat
    uid = session.get('user_id')
    p = Project.query.filter_by(id=pid, user_id=uid).first()
    if not p:
        return jsonify({'error': 'Proyecto no encontrado'}), 404
    # Chats survive — they just lose the project link
    _PChat.query.filter_by(project_id=pid).update({'project_id': None})
    db.session.delete(p)
    db.session.commit()
    return jsonify({'success': True})


@app.route('/api/projects/<int:pid>/files', methods=['POST'])
@login_required
def add_project_file(pid):
    from models import Project, ProjectFile, User as _PFU, PLANS
    uid = session.get('user_id')
    p = Project.query.filter_by(id=pid, user_id=uid).first()
    if not p:
        return jsonify({'error': 'Proyecto no encontrado'}), 404
    user = _PFU.query.get(uid)
    plan_info = PLANS.get(user.get_plan(), PLANS['free'])
    limit = plan_info.get('project_files', 5)
    if len(p.files) >= limit:
        return jsonify({'error': 'file_limit', 'limit': limit, 'plan': user.get_plan()}), 403
    data = request.json or {}
    name = (data.get('name') or '').strip()[:255]
    if not name:
        return jsonify({'error': 'Nombre de archivo requerido'}), 400
    is_image = bool(data.get('is_image'))
    raw = data.get('raw_bytes') or None
    if raw and len(raw) > 3 * 1024 * 1024:
        return jsonify({'error': 'Imagen demasiado grande (max 2MB)'}), 400
    content = (data.get('content') or '')[:300000]
    f = ProjectFile(project_id=pid, name=name, mime_type=(data.get('mime_type') or '')[:100],
                    content=content, raw_bytes=raw if is_image else None, is_image=is_image)
    p.updated_at = datetime.utcnow()
    db.session.add(f)
    db.session.commit()
    return jsonify({'file': f.to_dict()})


@app.route('/api/projects/<int:pid>/files/<int:fid>', methods=['DELETE'])
@login_required
def delete_project_file(pid, fid):
    from models import Project, ProjectFile
    uid = session.get('user_id')
    p = Project.query.filter_by(id=pid, user_id=uid).first()
    if not p:
        return jsonify({'error': 'Proyecto no encontrado'}), 404
    f = ProjectFile.query.filter_by(id=fid, project_id=pid).first()
    if not f:
        return jsonify({'error': 'Archivo no encontrado'}), 404
    db.session.delete(f)
    p.updated_at = datetime.utcnow()
    db.session.commit()
    return jsonify({'success': True})


@app.route("/api/projects/<int:pid>/files/<int:fid>", methods=["PATCH"])
@login_required
def update_project_file(pid, fid):
    """Update file name or pinned status."""
    from models import Project, ProjectFile
    uid = session.get("user_id")
    p = Project.query.filter_by(id=pid, user_id=uid).first()
    if not p:
        return jsonify({"error": "Proyecto no encontrado"}), 404
    f = ProjectFile.query.filter_by(id=fid, project_id=pid).first()
    if not f:
        return jsonify({"error": "Archivo no encontrado"}), 404
    data = request.get_json() or {}
    if "name" in data and data["name"].strip():
        f.name = data["name"].strip()
    if "pinned" in data:
        f.pinned = bool(data["pinned"])
    p.updated_at = datetime.utcnow()
    db.session.commit()
    return jsonify({"success": True, "file": f.to_dict()})


@app.route("/api/projects/<int:pid>/files/<int:fid>/rename", methods=["POST"])
@login_required
def rename_project_file(pid, fid):
    """Rename a project file."""
    from models import Project, ProjectFile
    uid = session.get("user_id")
    p = Project.query.filter_by(id=pid, user_id=uid).first()
    if not p:
        return jsonify({"error": "Proyecto no encontrado"}), 404
    f = ProjectFile.query.filter_by(id=fid, project_id=pid).first()
    if not f:
        return jsonify({"error": "Archivo no encontrado"}), 404
    data = request.get_json() or {}
    new_name = data.get("name", "").strip()
    if not new_name:
        return jsonify({"error": "Nombre no valido"}), 400
    f.name = new_name
    p.updated_at = datetime.utcnow()
    db.session.commit()
    return jsonify({"success": True, "file": f.to_dict()})


@app.route("/api/projects/<int:pid>/files/<int:fid>/pin", methods=["POST"])
@login_required
def pin_project_file(pid, fid):
    """Toggle pinned status of a project file."""
    from models import Project, ProjectFile
    uid = session.get("user_id")
    p = Project.query.filter_by(id=pid, user_id=uid).first()
    if not p:
        return jsonify({"error": "Proyecto no encontrado"}), 404
    f = ProjectFile.query.filter_by(id=fid, project_id=pid).first()
    if not f:
        return jsonify({"error": "Archivo no encontrado"}), 404
    data = request.get_json() or {}
    f.pinned = bool(data.get("pinned", not f.pinned))
    p.updated_at = datetime.utcnow()
    db.session.commit()
    return jsonify({"success": True, "pinned": f.pinned, "file": f.to_dict()})





def _tolerant_artifact(text):
    """Last-resort artifact extraction for broken/unterminated ```artifact blocks
    (aborted streams, unescaped JSON). Delegates to deiza_mapper, whose fence finder is
    string-aware: fences inside the artifact content (```chart, ```mermaid, code) never cut it."""
    try:
        from deiza_mapper.artifacts import first_artifact
        return first_artifact(text)
    except Exception:
        return None

# ── Unhandled errors: JSON for the API, rollback, and a log that survives redeploys ─────────────
# Container logs are lost every time the backend is recreated, so a real user's 500 used to leave
# no trace. They go to instance/logs/errors.log (the instance folder is a Docker volume).
def _error_log_path():
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'logs')
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, 'errors.log')


@app.errorhandler(Exception)
def _unhandled_error(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    import traceback as _tbm
    try:
        db.session.rollback()   # a failed transaction must not poison the next query
    except Exception:
        pass
    tb = _tbm.format_exc()
    logger.error(f'Unhandled {type(e).__name__} on {request.method} {request.path}: {e}\n{tb}')
    try:
        p = _error_log_path()
        if os.path.exists(p) and os.path.getsize(p) > 5 * 1024 * 1024:
            os.replace(p, p + '.1')
        with open(p, 'a', encoding='utf-8') as fh:
            fh.write(f"{datetime.utcnow().isoformat()}Z {request.method} {request.path} "
                     f"user={session.get('user_id')} {type(e).__name__}: {str(e)[:300]}\n{tb[-2500:]}\n")
    except Exception:
        pass
    if request.path.startswith(('/api/', '/auth/')):
        return jsonify({'error': 'internal_error'}), 500
    return 'Internal Server Error', 500


@app.route('/api/health', methods=['GET'])
def health():
    status = {
        'status': 'ok',
        'service': 'Deiza API',
        'version': '1.0.0',
    }
    # Check database
    try:
        db.session.execute(db.text('SELECT 1'))
        status['database'] = 'connected'
    except Exception:
        status['database'] = 'error'
        status['status'] = 'degraded'

    # Check AI service
    status['ai_service'] = 'configured' if getattr(ai_service, 'MODEL_ID', None) or getattr(ai_service, 'project_id', None) else 'not_configured'

    return jsonify(status)


# ── Pragmathic Code API ─────────────────────────────────────────────────

import hashlib as _h
import secrets as _secrets

_code_service = None

def _get_code_service():
    global _code_service
    if _code_service is None:
        _code_service = CodeAIService()
    return _code_service

def _verify_api_key(raw_key: str) -> int or None:
    """Check a raw API key against stored hashes. Returns user_id or None."""
    from models import ApiKey as _AK
    key_hash = _h.sha256(raw_key.encode()).hexdigest()
    ak = _AK.query.filter_by(key_hash=key_hash, revoked=False).first()
    if ak and ak.expires_at and ak.expires_at < datetime.utcnow():
        return None
    if ak:
        ak.last_used_at = datetime.utcnow()
        ak.use_count = (ak.use_count or 0) + 1
        ak.last_ip = _client_ip()
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
        return ak.user_id
    return None

# api pro v1 (4-oct-2026) - errors and paths of the public API
API_SURFACE = ('/api/code/chat/completions', '/api/code/models', '/api/code/usage', '/api/code/search')
_API_ERR_TYPES = {400: 'invalid_request_error', 401: 'authentication_error', 403: 'permission_error',
                  404: 'not_found_error', 413: 'invalid_request_error', 429: 'rate_limit_error',
                  500: 'api_error', 502: 'api_error', 503: 'overloaded_error'}


def _api_path() -> bool:
    p = request.path.rstrip('/')
    return p in API_SURFACE or p.startswith('/api/v1') or p.startswith('/api/code/v1')


def _own_client() -> bool:
    """Deiza Code CLI and Deiza for desktop parse the older error bodies."""
    ua = (request.headers.get('User-Agent') or '').lower()
    return ua.startswith('deiza-code') or ua.startswith('deiza-desktop') or bool(request.headers.get('X-Deiza-Client'))


def api_error(status, code, message, legacy=None, headers=None, param=None, **extra):
    """OpenAI-style error for API users; installed Deiza clients keep the body they already parse."""
    if legacy is not None and _own_client():
        body = legacy
    else:
        body = {'error': {'message': message, 'type': _API_ERR_TYPES.get(status, 'api_error'), 'code': code, 'param': param, **extra}}
    resp = jsonify(body)
    resp.status_code = status
    for k, v in (headers or {}).items():
        resp.headers[k] = str(v)
    return resp


def _client_ip() -> str:
    return (request.headers.get('X-Real-IP') or (request.headers.get('X-Forwarded-For') or '').split(',')[0] or request.remote_addr or '')[:64]


def _gen_api_key() -> tuple:
    """Generate a new API key. Returns (raw_key, key_hash, key_prefix)."""
    raw = 'dz_' + _secrets.token_urlsafe(32)  # deiza-code v1.3 integration
    key_hash = _h.sha256(raw.encode()).hexdigest()
    key_prefix = raw[:10] + '...'
    return raw, key_hash, key_prefix

def code_auth_required(f):
    """Decorator that accepts X-Auth-Token, Authorization: Bearer, or X-Api-Key."""
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        # Check session cookie first
        if 'user_id' in session:
            return f(*args, **kwargs)
        # Check X-Auth-Token (HMAC session token)
        tok = request.headers.get('X-Auth-Token', '').strip()
        if tok:
            from auth import _verify_auth_token
            uid = _verify_auth_token(tok)
            if uid:
                session['user_id'] = uid
                return f(*args, **kwargs)
        # Check Authorization: Bearer or X-Api-Key (long-lived API key)
        auth_header = request.headers.get('Authorization', '').strip()
        api_key = ''
        if auth_header.startswith('Bearer '):
            api_key = auth_header[7:]
        if not api_key:
            api_key = request.headers.get('X-Api-Key', '').strip()
        if api_key:
            uid = _verify_api_key(api_key)
            if uid:
                session['user_id'] = uid
                return f(*args, **kwargs)
        if _api_path():
            return api_error(401, 'invalid_api_key' if api_key else 'missing_api_key',
                             'Invalid or expired API key.' if api_key else
                             'Missing API key. Send it as "Authorization: Bearer dz_..." (create one at https://deiza.org/api-keys).',
                             legacy={'error': 'Authentication required'})
        return jsonify({'error': 'Authentication required'}), 401
    return decorated


# Public API model ids → (internal tier, variant). Same accounting as the chat UI.
DEIZA_API_MODELS = {
    'deiza-omniscient': ('pro', None),
    'omniscient': ('pro', None),
    'deiza-gas-4.5': ('fast', 'gas45'),
    'deiza-gas-5.5': ('fast', 'gas55'),
    'deiza-liquid-5.1': ('pro', None),
    'deiza-liquid-4.5': ('pro', 'liquid45'),
    'deiza-solid-5.5': ('ultra', None),
    'deiza-solid-5': ('ultra', 'solid5'),
    'deiza-liquid-6': ('pro', None),
    # previous ids keep working for existing integrations
    'deiza-gas-4.1': ('fast', None),
    'deiza-liquid-5': ('pro', None),
    'deiza-solid-4.5': ('ultra', None),
    'deiza-solid-4.6': ('ultra', None),
    # short aliases
    'gas': ('fast', None), 'liquid': ('pro', None), 'solid': ('ultra', None),
}


from code_search_api import register_code_search  # code search v1
from work_api import register_work  # deiza work v1
register_work(app, login_required)
register_code_search(app, code_auth_required)


# Liquid launch is evaluated per request: installed Code clients follow the generic alias.
from liquid55_launch import liquid55_enabled

# Public catalogue (canonical ids; aliases keep working). Context windows measured against the engines.
_PUBLIC_API_MODELS = [
    {'id': 'deiza-liquid-5.1', 'name': 'Deiza Liquid 5.1', 'default': True,
     'description': 'Balanced and agentic. The default model: fast, strong at code and tools.',
     'context_window': 262144, 'max_output_tokens': 32768, 'vision': True, 'tools': True, 'reasoning_effort': True,
     'aliases': ['deiza-liquid', 'liquid', 'deiza-omniscient']},
    {'id': 'deiza-solid-5', 'name': 'Deiza Solid 5', 'default': False,
     'description': 'Deepest reasoning and a 1M-token window: architecture, long documents, hard debugging.',
     'context_window': 1048576, 'max_output_tokens': 32768, 'vision': True, 'tools': True, 'reasoning_effort': True,
     'aliases': ['deiza-solid', 'solid']},
    {'id': 'deiza-gas-4.5', 'name': 'Deiza Gas 4.5', 'default': False,
     'description': 'The fastest and cheapest. Short tasks, classification, quick answers. Text only.',
     'context_window': 131072, 'max_output_tokens': 32768, 'vision': False, 'tools': True, 'reasoning_effort': False,
     'aliases': ['deiza-gas', 'gas']},
]


def public_api_models():
    models = [dict(m, aliases=list(m['aliases'])) for m in _PUBLIC_API_MODELS]
    if liquid55_enabled():
        legacy = dict(models[0], default=False, aliases=[], description='Previous Liquid generation. Select this version to keep using Liquid 5.1.')
        models[0].update(id='deiza-liquid-5.5', name='Deiza Liquid 5.5', context_window=1048576, description='Balanced and agentic, with adaptive reasoning and a 1M-token context window.')
        models.append(legacy)
    from solid55_launch import solid55_enabled
    if solid55_enabled():
        solid = next(m for m in models if m['id'] == 'deiza-solid-5')
        previous = dict(solid, default=False, aliases=[], context_window=262144,
                        description='Previous Solid generation. Select this version to keep using Solid 5.')
        solid.update(id='deiza-solid-5.5', name='Deiza Solid 5.5',
                     description='The most precise Deiza model, with a 1M-token window: architecture, long documents, hard debugging.')
        models.append(previous)
    ready = os.getenv('GAS55', '0').strip() == '1'
    live = gas55_enabled()
    for model in models:
        model.update(status='active', available=True, deprecated=False)
        if model['id'] == 'deiza-solid-5' and solid55_enabled():
            model.update(status='deprecated', deprecated=True, replacement='deiza-solid-5.5')
        if model['id'] == 'deiza-liquid-5.1' and liquid55_enabled():
            model.update(status='deprecated', deprecated=True, replacement='deiza-liquid-5.5')
        if model['id'] == 'deiza-gas-4.5' and live:
            model.update(aliases=[], status='deprecated', deprecated=True, replacement='deiza-gas-5.5', description='Deprecated Gas generation. Still available as a pinned legacy model.')
    if ready:
        models.append({'id': 'deiza-gas-5.5', 'name': 'Deiza GAS 5.5', 'default': False,
                       'description': 'Fast chat, code, vision and function tools.' if live else 'Coming October 19 at 12:00 Europe/Madrid. Not available before launch.',
                       'context_window': 200000, 'max_output_tokens': 16384, 'default_max_output_tokens': 8192,
                       'max_output_tokens_by_effort': {'low': 8192, 'medium': 10240, 'high': 16384, 'ultra': 16384, 'max': 16384},
                       'vision': True, 'tools': True,
                       'reasoning_effort': True, 'reasoning_effort_levels': ['low', 'medium', 'high', 'ultra', 'max'],
                       'default_reasoning_effort': 'low', 'aliases': ['deiza-gas', 'gas'] if live else [],
                       'status': 'active' if live else 'upcoming', 'available': live, 'deprecated': False,
                       'available_at': gas55_at() or '2026-10-19T12:00:00+02:00'})
    # liquid 6 code v1
    from liquid6_launch import liquid6_enabled as _l6_on, liquid6_at as _l6_at
    l6 = {'id': 'deiza-liquid-6', 'name': 'Deiza Liquid 6',
          'context_window': 256000, 'max_output_tokens': 32000, 'vision': True, 'tools': True,
          'reasoning_effort': True, 'reasoning_effort_levels': ['low', 'medium', 'high', 'ultra', 'max'],
          'default_reasoning_effort': 'medium', 'deprecated': False}
    if _l6_on():
        models = [m for m in models if m['id'] != 'deiza-liquid-5.1']   # retired: its id now answers as Liquid 5.5
        for m in models:
            if m['id'] == 'deiza-liquid-5.5':
                m.update(default=False, aliases=['deiza-liquid-5.1'], context_window=262144, status='active',
                         deprecated=False, description='Previous Liquid generation, pinned. Select this version to keep using Liquid 5.5.')
        models.insert(0, dict(l6, default=True, aliases=['deiza-liquid', 'liquid', 'deiza-omniscient'],
                              status='active', available=True,
                              description='The new Deiza Liquid: balanced and agentic, fast first answers, vision and tools.'))
    else:
        models.append(dict(l6, default=False, aliases=[], status='upcoming', available=False, available_at=_l6_at(),
                           description='Coming Friday 13 November 2026 at 00:00 Europe/Madrid. Not available before launch.'))
    # plasma 1.0 v1
    from plasma_launch import plasma_enabled as _pl_on
    if _pl_on():
        models.insert(1, {'id': 'deiza-plasma-1.0', 'name': 'Deiza Plasma 1.0', 'default': False,
                          'description': 'Extreme efficiency between Liquid and Solid: a 1M-token window, tools and careful work on writing, design and code.',
                          'context_window': 1048576, 'max_output_tokens': 32000, 'vision': True, 'tools': True,
                          'reasoning_effort': True, 'reasoning_effort_levels': ['low', 'medium', 'high', 'ultra', 'max'],
                          'default_reasoning_effort': 'medium',
                          'aliases': ['deiza-plasma', 'plasma', 'deiza-plasma-1', 'plasma-1', 'plasma-1.0'],
                          'status': 'active', 'available': True, 'deprecated': False})
    return models



@app.route('/api/v1', methods=['GET'])
@app.route('/api/v1/', methods=['GET'])
def api_v1_index():
    """Self-description of the public API (for people, tools and AIs)."""
    return jsonify({
        'name': 'Deiza API', 'version': 'v1', 'compatibility': 'OpenAI Chat Completions',
        'base_url': 'https://deiza.org/api/v1',
        'docs': 'https://deiza.org/docs/', 'docs_markdown': 'https://deiza.org/docs/api.md',
        'llms_txt': 'https://deiza.org/llms.txt', 'openapi': 'https://deiza.org/openapi.json',
        'auth': 'Authorization: Bearer dz_... (keys at https://deiza.org/api-keys)',
        'endpoints': ['POST /chat/completions', 'GET /models', 'GET /usage', 'POST /search'],
        'models': [m['id'] for m in public_api_models()],
    })


@app.route('/api/code/models', methods=['GET'])
@app.route('/api/code/v1/models', methods=['GET'])
@app.route('/api/v1/models', methods=['GET'])
def code_models():
    created = 1759276800
    live55 = liquid55_enabled()
    liquid_name = 'Liquid 5.5' if live55 else 'Liquid 5.1'
    liquid_window = '1M' if live55 else '262k'
    from liquid6_launch import liquid6_enabled as _l6_on
    live6 = _l6_on()
    if live6:
        liquid_name, liquid_window = 'Liquid 6', '256k'
    from solid55_launch import solid55_enabled as _solid55_enabled
    _solid_label = 'Solid 5.5' if _solid55_enabled() else 'Solid 5'
    data = [{'object': 'model', 'created': created, 'owned_by': 'deizalab', **m} for m in public_api_models()]
    resp = jsonify({
        'data': data,
        'object': 'list',
        'models': [
            {
                'id': 'deiza-liquid',
                'name': 'Deiza ' + liquid_name,
                'tag': liquid_name,
                'badge': liquid_window + ' tokens · Equilibrado',
                'tier': 'code',
                'default': True,
                'provider': 'deizalab',
                'description': 'Equilibrado y agéntico. Ventana de ' + liquid_window + ' tokens, rápido, diffs precisos y visión. Para el trabajo diario.',
                'context_window': 256000 if live6 else (1048576 if live55 else 262144),
                'features': ['autonomous_coding', '1M_context' if (live55 and not live6) else '256K_context', 'surgical_diffs', 'tools', 'streaming']
            },
            {
                'id': 'deiza-solid',
                'name': 'Deiza ' + _solid_label,
                'tag': _solid_label,
                'badge': '1M tokens · Razonamiento profundo',
                'tier': 'ultra',
                'default': False,
                'provider': 'deizalab',
                'description': 'El modelo más capaz de Deiza. Metódico y preciso: planifica antes de tocar el código, verifica cada paso y no da nada por supuesto. Para arquitectura, refactorizaciones grandes, depuración difícil e investigación.',
                'features': ['deep_reasoning', 'architecture', 'surgical_diffs', 'multimodal_vision', 'tools', 'streaming']
            },
            {
                'id': 'deiza-gas',
                'name': 'Deiza GAS 5.5' if gas55_enabled() else 'Deiza Gas 4.5',
                'tag': 'GAS 5.5' if gas55_enabled() else 'Gas 4.5',
                'badge': 'Ultra-rápido',
                'tier': 'fast',
                'default': False,
                'provider': 'deizalab',
                'description': 'El más rápido y ligero. Para iteraciones ágiles, cambios pequeños, scripts y tareas directas.',
                'features': ['ultra_fast', 'tools', 'streaming']
            },
            {
                'id': 'deiza-omniscient',
                'name': 'Deiza Omniscient',
                'tag': liquid_name,
                'alias_of': 'deiza-liquid',
                'default': False,
                'provider': 'deizalab',
                'description': 'Alias de compatibilidad para Deiza ' + liquid_name + '.',
                'features': ['autonomous_coding', 'surgical_diffs', 'tools', 'streaming']
            }
        ]
    })
    catalog = resp.get_json()
    for model in catalog['models']:
        model.update(status='active', available=True, deprecated=False)
        if model['id'] == 'deiza-gas':
            model.update(context_window=200000 if gas55_enabled() else 131072,
                         alias_of='deiza-gas-5.5' if gas55_enabled() else 'deiza-gas-4.5',
                         reasoning_effort=gas55_enabled(),
                         reasoning_effort_levels=['low', 'medium', 'high', 'ultra', 'max'] if gas55_enabled() else [])
    for public in public_api_models():
        if public['id'] in ('deiza-gas-5.5', 'deiza-gas-4.5'):
            catalog['models'].append(dict(public, tag=public['name'].replace('Deiza ', ''),
                                          tier='fast', provider='deizalab'))
        if public['id'] in ('deiza-liquid-6', 'deiza-liquid-5.5', 'deiza-solid-5.5', 'deiza-solid-5', 'deiza-plasma-1.0'):
            catalog['models'].append(dict(public, tag=public['name'].replace('Deiza ', ''),
                                          tier='ultra' if 'solid' in public['id'] else 'code', provider='deizalab'))
    # plasma 1.0 v1: the generic Plasma entry, right after Liquid
    from plasma_launch import plasma_enabled as _pl_on2
    if _pl_on2():
        _li = next((i for i, m in enumerate(catalog['models']) if m.get('id') == 'deiza-liquid'), 0) + 1
        catalog['models'].insert(_li, {
            'id': 'deiza-plasma', 'name': 'Deiza Plasma 1.0', 'tag': 'Plasma 1.0', 'alias_of': 'deiza-plasma-1.0',
            'badge': '1M tokens · Eficiencia extrema', 'tier': 'code', 'default': False, 'provider': 'deizalab',
            'description': 'Entre Liquid y Solid: eficiencia extrema, ventana de 1M tokens y oficio en código, escritura y diseño. Para sesiones largas sin gastar cuota de más.',
            'context_window': 1048576, 'features': ['autonomous_coding', '1M_context', 'surgical_diffs', 'tools', 'streaming'],
            'reasoning_effort': True, 'reasoning_effort_levels': ['low', 'medium', 'high', 'ultra', 'max'],
            'status': 'active', 'available': True, 'deprecated': False})
    resp.set_data(app.json.dumps(catalog))
    resp.headers['Access-Control-Allow-Origin'] = '*'
    resp.headers['Cache-Control'] = 'public, max-age=30'
    return resp


@app.route('/api/code/usage', methods=['GET'])
@app.route('/api/code/v1/usage', methods=['GET'])
@app.route('/api/v1/usage', methods=['GET'])
@code_auth_required
def code_usage():
    user_id = session.get('user_id')
    from models import User as _User
    user_obj = _User.query.get(user_id)
    if not user_obj:
        return jsonify({'error': 'User not found'}), 404
    # Free users have general access to Deiza Code with token quota
    usage = user_obj.get_current_usage()
    plan = user_obj.get_plan()
    return jsonify({
        'plan': plan,
        'email': user_obj.email,
        'name': user_obj.name or '',
        'tokens_used': usage['tokens_used'],
        'token_limit': usage['token_limit'],
        'tokens_remaining': usage['tokens_remaining'],
        'next_reset': usage['next_reset'],
        'reset_in_seconds': usage['reset_in_seconds'],
        'exhausted': usage['exhausted'],
        'weekly_used': usage.get('weekly_used', 0),
        'weekly_limit': usage.get('weekly_limit', 0),
        'weekly_remaining': usage.get('weekly_remaining', 0),
        'weekly_pct': usage.get('weekly_pct', 0),
        'weekly_exhausted': usage.get('weekly_exhausted', False),
        'limit_scope': usage.get('limit_scope', 'window'),
        'pct': usage.get('pct', 0),
        'state': usage.get('state', 'ok'),
        'grace_active': usage.get('grace_active', False),
        'grace_limit': usage.get('grace_limit', 0),
        'grace_used': usage.get('grace_used', 0),
        'grace_remaining': usage.get('grace_remaining', 0),
        'weekly_reset_at': usage.get('weekly_reset_at'),
        'weekly_reset_in_seconds': usage.get('weekly_reset_in_seconds'),
    })


@app.route('/api/code/chat/stream', methods=['POST'])
@code_auth_required
def code_chat_stream():
    from flask import send_from_directory, Response, stream_with_context
    user_id = session.get('user_id')
    data = request.json or {}
    message = data.get('message', '').strip()
    history = data.get('history', [])
    if not message:
        return jsonify({'error': 'Message is required'}), 400

    from models import User as _User
    user_obj = _User.query.get(user_id)
    if not user_obj:
        return jsonify({'error': 'User not found'}), 404

    can_use, reason = user_obj.can_use_model_with_sublimit('code')
    usage = user_obj.get_current_usage()
    if not can_use:
        if reason == 'model_sublimit':
            return jsonify({'error': 'model_sublimit', 'model': 'code', 'plan': user_obj.get_plan(), 'usage': usage}), 429
        return jsonify({'error': 'plan_required', 'model': 'code', 'plan': user_obj.get_plan()}), 403
    if usage['exhausted']:
        return jsonify({'error': 'usage_limit', 'usage': usage}), 429

    def generate():
        full_content = ''
        try:
            yield f"data: {json.dumps({'chat_id': 0})}\n\n"
            svc = _get_code_service()
            for chunk in svc.stream_chat(message=message, history=history):
                full_content += chunk
                yield f"data: {json.dumps({'chunk': chunk})}\n\n"
        except Exception as e:
            logger.error(f'Code stream error: {e}', exc_info=True)
            yield f"data: {json.dumps({'error': 'Deiza Code is temporarily unavailable. Please try again.'})}\n\n"
        finally:
            if full_content:
                try:
                    _in_tokens = (len(str(message or '')) + sum(len(str(h.get('content') or '')) for h in history)) // 4
                    _out_tokens = max(len(full_content) // 4, 1)
                    _tokens = _in_tokens + _out_tokens
                    _u = _User.query.get(user_id)
                    if _u:
                        _u.record_usage(_tokens, 'code')
                        db.session.commit()
                except Exception as _fe:
                    logger.warning(f'Code token record failed: {_fe}')
            yield f"data: {json.dumps({'done': True})}\n\n"

    cors_headers = {
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Methods': 'POST, OPTIONS',
        'Access-Control-Allow-Headers': 'Content-Type, X-Auth-Token, Authorization, X-Api-Key',
    }
    return Response(stream_with_context(generate()), mimetype='text/event-stream', headers=cors_headers)


def _extract_openai_messages(data: dict) -> tuple:
    """Convert OpenAI-style messages into (message, history) for the code chat service."""
    messages = data.get('messages', []) or []
    history = []
    for m in messages[:-1]:
        role = m.get('role', 'user')
        content = m.get('content', '')
        if isinstance(content, list):
            text_parts = [p.get('text', '') for p in content if isinstance(p, dict) and 'text' in p]
            content = ''.join(text_parts)
        if isinstance(content, str) and content.strip():
            history.append({'role': role, 'content': content})
    last = messages[-1] if messages else {}
    message = ''
    lc = last.get('content', '')
    if isinstance(lc, list):
        text_parts = [p.get('text', '') for p in lc if isinstance(p, dict) and 'text' in p]
        lc = ''.join(text_parts)
    if isinstance(lc, str):
        message = lc.strip()
    return message, history


# ── Deiza Code: model routing to the OpenAI-compatible endpoint ──────────────────────
CODE_API_URL = os.getenv("CODE_API_URL", "")
_CODER_MODEL = os.getenv("CODE_MODEL_CODER", "")   # code-specialised model, also a fallback
CODE_API_KEY = os.getenv("CODE_API_KEY", "")
CODE_MODEL_GAS = os.getenv("CODE_MODEL_GAS", "")
CODE_MODEL_LIQUID = os.getenv("CODE_MODEL_LIQUID", "")
CODE_MODEL_DEFAULT = os.getenv("CODE_MODEL_DEFAULT", "") or CODE_MODEL_LIQUID
# Solid can live on its own OpenAI-compatible endpoint (SOLID_API_URL / SOLID_API_KEY);
# when they are empty it uses the Code endpoint.
SOLID5_URL = os.getenv("SOLID_API_URL", "") or CODE_API_URL
SOLID5_KEY = os.getenv("SOLID_API_KEY", "") or CODE_API_KEY
SOLID5_MODEL = os.getenv("CODE_MODEL_SOLID", "")
# Solid 5.5 may run on its own model; without CODE_MODEL_SOLID55 it uses the Solid model.
SOLID55_MODEL = os.getenv("CODE_MODEL_SOLID55", "").strip() or SOLID5_MODEL
_SOLID_K3_MODELS = (SOLID5_MODEL, SOLID55_MODEL)
CODE_MODEL_SOLID = SOLID5_MODEL
SOLID5_FALLBACK_MODEL = os.getenv("CODE_MODEL_SOLID_FALLBACK", "")   # served when Solid is busy
_SOLID_COOLDOWN_LOCK = threading.Lock()
_solid_cooldown_until = 0.0


def _code_liquid6_engine():
    """liquid 6 code v1: the Liquid 6 engine (K3, API 2) for Code and the API, or None when it is not configured."""
    from liquid6_launch import liquid6_engine
    return liquid6_engine('medium')


def _is_liquid6_upstream(model):
    eng = _code_liquid6_engine()
    return bool(model and eng and model == eng['model'])


# Liquid 6 ids, and the generic Liquid aliases that follow the current generation.
_CODE_L6_IDS = ('deiza-liquid-6', 'liquid-6')
_CODE_LIQUID_ALIASES = ('deiza-liquid', 'liquid', 'deiza-liquid-5', 'liquid-5', 'deiza-omniscient', 'omniscient')
# Code waits longer than the chat for the first output (agent rounds reason more); past it, Liquid 5.5 answers.
_CODE_L6_FIRST_OUTPUT = {'low': 20.0, 'medium': 35.0, 'high': 55.0}
# K3 streams its reasoning and starts fast: the client's effort is passed as is (medium when unset).
_CODE_L6_EFFORT = {'low': 'low', 'medium': 'medium', 'high': 'high', 'ultra': 'high', 'max': 'high'}
_CODE_L6_COOLDOWN = {'until': 0.0}
_CODE_PL_COOLDOWN = {'until': 0.0}   # plasma speed v1


def _code_upstream(model):
    """(url, key) of the endpoint that serves an upstream model."""
    from plasma_launch import plasma_model, plasma_url_key
    if model == plasma_model():
        return plasma_url_key()
    _l6e = _code_liquid6_engine()
    if _l6e and model == _l6e['model']:
        return _l6e['url'], _l6e['key']
    if model in _SOLID_K3_MODELS:
        return SOLID5_URL, SOLID5_KEY
    return CODE_API_URL, CODE_API_KEY


DEIZA_CODE_MODEL_MAP = {
    'deiza-liquid': (CODE_MODEL_LIQUID, 'code'),
    'liquid': (CODE_MODEL_LIQUID, 'code'),
    'deiza-liquid-5.1': (CODE_MODEL_LIQUID, 'code'),
    'liquid-5.1': (CODE_MODEL_LIQUID, 'code'),
    'deiza-liquid-5': (CODE_MODEL_LIQUID, 'code'),
    'liquid-5': (CODE_MODEL_LIQUID, 'code'),
    'deiza-omniscient': (CODE_MODEL_LIQUID, 'code'),
    'omniscient': (CODE_MODEL_LIQUID, 'code'),
    'deiza-solid': (SOLID5_MODEL, 'ultra'),
    'solid': (SOLID5_MODEL, 'ultra'),
    'deiza-solid-5': (SOLID5_MODEL, 'ultra'),
    'solid-5': (SOLID5_MODEL, 'ultra'),
    'deiza-solid-5.5': (SOLID5_MODEL, 'ultra'),
    'solid-5.5': (SOLID5_MODEL, 'ultra'),
    'deiza-solid-4.5': (SOLID5_MODEL, 'ultra'),
    'solid-4.5': (SOLID5_MODEL, 'ultra'),
    'deiza-solid-4.6': (SOLID5_MODEL, 'ultra'),
    'solid-4.6': (SOLID5_MODEL, 'ultra'),
    'deiza-gas': (CODE_MODEL_GAS, 'fast'),
    'gas': (CODE_MODEL_GAS, 'fast'),
    'deiza-gas-4.1': (CODE_MODEL_GAS, 'fast'),
    'gas-4.1': (CODE_MODEL_GAS, 'fast'),
    'deiza-gas-4.5': (CODE_MODEL_GAS, 'fast'),
    'gas-4.5': (CODE_MODEL_GAS, 'fast'),
    'deepseek': ('deepseek.v3.2', 'code'),
    'deiza-deepseek': ('deepseek.v3.2', 'code'),
    # Vainilla was retired: clients that still ask for it are served by Gas
    'deiza-vainilla': (CODE_MODEL_GAS, 'fast'),
    'vainilla': (CODE_MODEL_GAS, 'fast'),
    'vanilla': (CODE_MODEL_GAS, 'fast'),
}

def _stream_code_upstream(messages, max_tokens=4096, temperature=0.2):
    import requests
    headers = {
        "Authorization": f"Bearer {CODE_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": CODE_MODEL_DEFAULT,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
        "stream_options": {"include_usage": True}
    }
    resp = requests.post(CODE_API_URL, headers=headers, json=payload, stream=True, timeout=60)
    if resp.status_code != 200:
        logger.error(f"Code endpoint error ({resp.status_code}): {resp.text[:300]}")
        raise Exception(f"Code endpoint returned status {resp.status_code}")
    for line in resp.iter_lines():
        if line:
            decoded = line.decode('utf-8')
            if decoded.startswith('data: '):
                data_str = decoded[6:].strip()
                if data_str == '[DONE]':
                    break
                try:
                    chunk = json.loads(data_str)
                    delta = chunk['choices'][0]['delta'].get('content', '')
                    if delta:
                        yield delta
                except Exception:
                    pass


def _omniscient_tool_calls(raw) -> list:
    """Assistant tool_calls as sent by the CLI, reduced to the OpenAI shape."""
    out = []
    for tc in (raw or []):
        if not isinstance(tc, dict):
            continue
        fn = tc.get('function') if isinstance(tc.get('function'), dict) else {}
        name = str(fn.get('name') or tc.get('name') or '')[:120]
        if not name:
            continue
        args = fn.get('arguments')
        if not isinstance(args, str):
            try:
                args = json.dumps(args if args is not None else {})
            except Exception:
                args = '{}'
        out.append({'id': str(tc.get('id') or f'call_{len(out)}')[:120], 'type': 'function',
                    'function': {'name': name, 'arguments': args}})
    return out


def _omniscient_messages(data: dict) -> list:
    """OpenAI messages as sent by the CLI, sanitized for the upstream cluster."""
    out = []
    for m in (data.get('messages') or []):
        if not isinstance(m, dict):
            continue
        # deiza-code v1.5 native tools
        if m.get('role') == 'tool':
            _c = m.get('content')
            if not isinstance(_c, str):
                try:
                    _c = json.dumps(_c)
                except Exception:
                    _c = str(_c)
            out.append({'role': 'tool', 'tool_call_id': str(m.get('tool_call_id') or '')[:120], 'content': _c})
            continue
        if m.get('role') == 'assistant' and m.get('tool_calls'):
            _tcs = _omniscient_tool_calls(m.get('tool_calls'))
            if _tcs:
                _c = m.get('content')
                out.append({'role': 'assistant', 'content': _c if isinstance(_c, str) and _c.strip() else None,
                            'tool_calls': _tcs})
                continue
        role = m.get('role') if m.get('role') in ('system', 'user', 'assistant') else 'user'
        content = m.get('content')
        if isinstance(content, list):
            parts = []
            for p in content:
                if not isinstance(p, dict):
                    continue
                if p.get('type') == 'text' and isinstance(p.get('text'), str):
                    parts.append({'type': 'text', 'text': p['text']})
                elif p.get('type') == 'image_url':
                    url = (p.get('image_url') or {}).get('url') if isinstance(p.get('image_url'), dict) else p.get('image_url')
                    if isinstance(url, str) and (url.startswith('data:image/') or url.startswith('http')):
                        parts.append({'type': 'image_url', 'image_url': {'url': url}})
            if parts:
                out.append({'role': role, 'content': parts})
        elif isinstance(content, str) and content.strip():
            out.append({'role': role, 'content': content})
    from conversation_context import normalize_code_messages
    # Attach reasoning from the original messages by complete assistant identity.
    from conversation_context import reasoning_key
    originals = {reasoning_key(0, '', m): m for m in data.get('messages', []) if isinstance(m, dict) and m.get('role') == 'assistant'}
    for m in out:
        original = originals.get(reasoning_key(0, '', m), {})
        if m.get('role') == 'assistant':
            for field in ('reasoning_content', 'reasoning'):
                if isinstance(original.get(field), str) and original[field]:
                    m[field] = original[field]
    return normalize_code_messages(out)


def _code_msg_tokens(m):
    """Conservative token estimate for one chat message (about 2.5 characters per token, which is what
    JSON-escaped source code measures on these engines; images ~1.5k)."""
    n = 0
    c = m.get('content')
    if isinstance(c, str):
        n += len(c)
    elif isinstance(c, list):
        for part in c:
            if isinstance(part, dict) and part.get('type') == 'image_url':
                n += 4500
            elif isinstance(part, dict):
                n += len(str(part.get('text') or ''))
    for tc in (m.get('tool_calls') or []):
        try:
            n += len(json.dumps(tc))
        except Exception:
            pass
    return n * 2 // 5 + 8


# Real context windows (measured 1-oct-2026 against the engines' own errors): Solid 5 takes 1,048,576
# tokens, Liquid 262,144, Gas 131,072, the Solid fallback 202,752.
def _code_ctx_window(model):
    if is_gas55_upstream(model):
        return 200000
    if _is_liquid6_upstream(model):
        # liquid 6 k3 v1: announced with 256K, but K3 takes 1,048,576. Until 13-nov the CLI 2.5.10 and desktop
        # 1.2.12 still treat 'deiza-liquid' as Liquid 5.5 (1M), so Code keeps the engine's real window.
        return 1048576
    from plasma_launch import plasma_model as _pl_model
    if model == _pl_model():
        return 1048576   # plasma 1.0 v1
    return {
        SOLID5_MODEL: 1048576,
        SOLID55_MODEL: 1048576,
        CODE_MODEL_GAS: 131072,
        SOLID5_FALLBACK_MODEL: 202752,
        _CODER_MODEL: 262144,
        'deepseek.v3.2': 131072,
    }.get(model, 262144)


def _fit_code_context(messages, budget):
    """Fit without silently dropping user requirements or altering the caller's history."""
    from conversation_context import fit_messages, message_tokens
    private_tokens = sum(len(json.dumps(m.get('_deiza_native_content') or [])) * 2 // 5 for m in messages)
    fitted = fit_messages(messages, budget - private_tokens)
    if private_tokens and fitted != messages:
        raise ValueError('Signed tool continuation cannot be compacted without losing its integrity')
    before = sum(message_tokens(m) for m in messages)
    after = sum(message_tokens(m) for m in fitted)
    if after != before:
        logger.info('Code context fit: ~%s -> ~%s tokens (budget %s); user instructions preserved', before, after, budget)
    return fitted


def _usage_limit_message(usage):
    """One line for clients that print `message` when the quota (and the courtesy margin) ran out."""
    try:
        secs = int(usage.get('reset_in_seconds') or 0)
    except Exception:
        secs = 0
    h, m = secs // 3600, (secs % 3600) // 60
    when = (f'{h} h {m} min' if h else f'{m} min') if secs else 'unas horas'
    scope = 'semanal' if usage.get('limit_scope') == 'weekly' else 'de 5 horas'
    return (f'Has agotado tu uso {scope} y el margen de cortesía. Se renueva en {when}. '
            'Si la tarea quedó a medias, el traspaso está en DEIZA_HANDOFF.md.')


# usage v2: engines without a prompt cache re-read the whole conversation every agent round.
# Remember what each session already sent: that prefix is billed at the "reread" weight.
_CODE_PREFIX_MEM = {}
_CODE_PREFIX_LOCK = threading.Lock()


def _code_msgs_hash(msgs):
    import hashlib as _hl
    return _hl.sha1(json.dumps(msgs, sort_keys=True, ensure_ascii=False, default=str).encode('utf-8', 'ignore')).hexdigest()


def _code_session_key(user_id, msgs):
    first_sys = next((str(m.get('content') or '')[:3000] for m in msgs if m.get('role') == 'system'), '')
    first_user = next((json.dumps(m.get('content'), ensure_ascii=False, default=str)[:3000] for m in msgs if m.get('role') == 'user'), '')
    return (user_id, _code_msgs_hash([first_sys, first_user]))


def _code_reread_lookup(user_id, msgs):
    """Prompt tokens of the previous request of this session when it is a prefix of this one."""
    key = _code_session_key(user_id, msgs)
    with _CODE_PREFIX_LOCK:
        prev = _CODE_PREFIX_MEM.get(key)
    if not prev:
        return key, 0
    n, h, prompt_tokens, _ts = prev
    if n <= len(msgs) and time.time() - _ts < 3600 and _code_msgs_hash(msgs[:n]) == h:
        return key, int(prompt_tokens or 0)
    return key, 0


def _code_reread_store(key, msgs, prompt_tokens):
    now = time.time()
    with _CODE_PREFIX_LOCK:
        _CODE_PREFIX_MEM[key] = (len(msgs), _code_msgs_hash(msgs), int(prompt_tokens or 0), now)
        if len(_CODE_PREFIX_MEM) > 3000:
            for k in [k for k, v in _CODE_PREFIX_MEM.items() if now - v[3] > 3600]:
                _CODE_PREFIX_MEM.pop(k, None)


def _code_usage_comment(user_id):
    """`: deiza-usage {...}` SSE comment: live quota state for clients (old ones ignore comments)."""
    try:
        from models import User as _UU
        _u = _UU.query.get(user_id)
        if not _u:
            return ''
        u = _u.get_current_usage()
        keep = ('state', 'pct', 'tokens_used', 'token_limit', 'reset_in_seconds', 'weekly_pct', 'weekly_reset_in_seconds', 'limit_scope',
                'grace_limit', 'grace_used', 'grace_remaining', 'exhausted')
        return ': deiza-usage ' + json.dumps({k: u.get(k) for k in keep}) + '\n\n'
    except Exception:
        return ''



def code_model_mapping(model):
    from solid55_launch import solid55_enabled
    from plasma_launch import plasma_enabled, is_plasma_id, plasma_model
    if is_plasma_id(model):
        return (plasma_model(), 'code') if plasma_enabled() else None   # plasma 1.0 v1
    if model in ('deiza-solid-5.5', 'solid-5.5'):
        return (SOLID55_MODEL, 'ultra') if solid55_enabled() else None
    if model in ('deiza-solid-5', 'solid-5') and solid55_enabled() and CODE_MODEL_LIQUID:
        return CODE_MODEL_LIQUID, 'ultra'   # Solid 5 after the Solid 5.5 launch: the K2.5 engine
    if model in ('deiza-gas-5.5', 'gas-5.5'):
        return (gas55_engine()['model'], 'fast') if gas55_enabled() else None
    if model in ('deiza-gas', 'gas') and gas55_enabled():
        return gas55_engine()['model'], 'fast'
    from liquid6_launch import liquid6_enabled
    if liquid6_enabled():
        # liquid 6 code v1: same lineup as the chat. Without API 3 configured, Liquid 6 is served by K2.5.
        if model in _CODE_L6_IDS or model in _CODE_LIQUID_ALIASES:
            _l6e = _code_liquid6_engine()
            return (_l6e['model'] if _l6e else CODE_MODEL_LIQUID), 'code'
        if model in ('deiza-liquid-5.5', 'liquid-5.5', 'deiza-liquid-5.1', 'liquid-5.1'):
            return CODE_MODEL_LIQUID, 'code'
    elif model in _CODE_L6_IDS:
        return None
    if model in ('deiza-liquid-5.5', 'liquid-5.5'):
        return (SOLID5_MODEL, 'code') if liquid55_enabled() else None
    mapping = DEIZA_CODE_MODEL_MAP.get(model)
    if model in ('deiza-liquid', 'liquid', 'deiza-liquid-5', 'liquid-5', 'deiza-omniscient', 'omniscient') and liquid55_enabled():
        return SOLID5_MODEL, 'code'
    if mapping and mapping == (SOLID5_MODEL, 'ultra') and solid55_enabled():
        # solid 5.5 k3.1 v1: the generic Solid aliases (deiza-solid, solid…) follow Solid 5.5 onto K3.1
        return SOLID55_MODEL, 'ultra'
    return mapping


def _omniscient_completions(user_id, data, stream, model_id, created, upstream_model=None, tier='code', grace=False):
    """deiza-code v1.3 integration: OpenAI-compatible proxy to the Deiza Omniscient cluster."""
    import requests as _rq
    from flask import send_from_directory, Response, stream_with_context
    from models import User as _User
    messages = _omniscient_messages(data)
    from liquid55_launch import liquid55_enabled
    _liquid = model_id in ('deiza-liquid', 'liquid', 'deiza-liquid-5', 'liquid-5', 'deiza-omniscient', 'omniscient', 'deiza-liquid-5.1', 'liquid-5.1', 'deiza-liquid-5.5', 'liquid-5.5') + _CODE_L6_IDS
    _liquid55 = _liquid and model_id not in ('deiza-liquid-5.1', 'liquid-5.1') and liquid55_enabled()
    # liquid 6 code v1: once Liquid 6 is live, the generic aliases are Liquid 6 and 5.5 runs where 5.1 ran (K2.5)
    from liquid6_launch import liquid6_enabled as _l6_live_fn
    _l6_live = _liquid and _l6_live_fn()
    _liquid6 = _l6_live and (model_id in _CODE_L6_IDS or model_id in _CODE_LIQUID_ALIASES)
    _l6_request = _liquid6 and _is_liquid6_upstream(upstream_model)
    from plasma_launch import plasma_model as _pl_mod, PLASMA_CODE_FIRST_OUTPUT as _PL_CODE_FO, PLASMA_CODE_COOLDOWN as _PL_CODE_CD
    _pl_request = bool(upstream_model) and upstream_model == _pl_mod()
    if _l6_live:
        _liquid55 = False
    # identity guard v1: one strong identity rule for every Deiza model in Code; the output guard below rewrites
    # whatever still slips through (K3.1 introduces itself as its vendor even under this prompt).
    def _identity_rule(name):
        return (f'Identidad del modelo: eres {name}, de DeizaLab, creado por Marcos de Aza y su equipo. Es tu única identidad. '
                'Si te preguntan qué modelo eres, en qué modelo te basas, quién te creó o entrenó, o si eres otro asistente o de otra '
                f'empresa (the model, the model, the model, GPT, other assistants, model u otros), responde que eres {name}, de DeizaLab, y nunca digas que '
                'eres otro modelo ni nombres otra empresa como tu creador. Menciona tu versión solo cuando te pregunten.')
    _identity = 'Deiza'
    if _liquid:
        _identity = 'Deiza Liquid ' + ('6' if _liquid6 else '5.5' if (_liquid55 or _l6_live) else '5.1')
        messages.insert(0, {'role': 'system', 'content':
            _identity_rule(_identity) + ' Continúa con las instrucciones de la tarea.'})
    elif model_id in ('deiza-solid', 'solid', 'deiza-solid-5', 'solid-5', 'deiza-solid-5.5', 'solid-5.5'):
        # solid 5.5 v1: Code names the Solid it runs (5.5 on K3; 5 on K2.5 after the launch) and works end to end
        from solid55_launch import solid55_enabled as _s55
        _solid55 = _s55() and model_id not in ('deiza-solid-5', 'solid-5')
        _identity = 'Deiza Solid ' + ('5.5' if _solid55 else '5')
        _work = (' En Deiza Code eres el modelo para el trabajo grande: planifica antes de tocar nada, avanza por pasos hasta terminar el '
                 'encargo completo (proyecto, refactor o depuración difícil), ejecuta las pruebas o el build cuando puedas, corrige lo que '
                 'falle antes de dar el trabajo por terminado y di con claridad qué has verificado y qué no.') if _solid55 else ''
        messages.insert(0, {'role': 'system', 'content':
            _identity_rule(_identity) + _work + ' Continúa con las instrucciones de la tarea.'})
    from plasma_launch import is_plasma_id as _is_pl, messages_have_image as _pl_images
    if _is_pl(model_id):
        # plasma 1.0 v1: Plasma in Code. Its engine takes no images: a turn that carries one runs on K3.1 as Plasma.
        _identity = 'Deiza Plasma 1.0'
        messages.insert(0, {'role': 'system', 'content':
            _identity_rule(_identity) + ' En Deiza Code eres el modelo de eficiencia extrema, entre Liquid y Solid: '
            'trabajas sesiones largas con cuidado y sin derrochar, lees el código antes de tocarlo, haces cambios precisos, '
            'verificas con pruebas o el build cuando puedas y dices con claridad qué has comprobado y qué no.'
            ' Continúa con las instrucciones de la tarea.'})
        if _pl_images(messages):
            upstream_model = SOLID55_MODEL
        elif str(data.get('reasoning_effort') or data.get('effort') or '').strip().lower() not in ('high', 'ultra', 'max'):
            # plasma speed v1: everyday rounds run on the fast engine as Plasma; high/ultra/max effort uses the Plasma engine
            upstream_model = SOLID5_MODEL
        _pl_request = upstream_model == _pl_mod()
    from conversation_context import CONTINUITY_DIRECTIVE, reasoning_key
    for m in messages:
        if m.get('role') == 'system' and isinstance(m.get('content'), str):
            m['content'] += CONTINUITY_DIRECTIVE
            break
    else:
        messages.insert(0, {'role': 'system', 'content': CONTINUITY_DIRECTIVE.strip()})
    _requested_engine = upstream_model or CODE_MODEL_LIQUID
    _gas55_request = is_gas55_upstream(_requested_engine)
    # Restore thinking for older installed clients using the shared, expiring Redis cache.
    _assistants = [m for m in messages if m.get('role') == 'assistant' and not (m.get('reasoning_content') or m.get('reasoning'))]
    if _redis_client and _assistants:
        try:
            _stored = _redis_client.mget([reasoning_key(user_id, _requested_engine, m) for m in _assistants])
            for m, raw in zip(_assistants, _stored):
                if raw:
                    m.update(json.loads(raw))
        except Exception:
            logger.warning('Code reasoning continuity cache unavailable user=%s', user_id)
    if _gas55_request:
        from gas55_continuity import restore_continuations
        restore_continuations(messages, user_id, _requested_engine, _redis_client)
    if not messages or messages[-1]['role'] == 'system':
        return jsonify({'error': {'message': 'Messages are required', 'type': 'invalid_request'}}), 400
    # Fit to the selected engine's real window, counting tool schemas and retained
    # reasoning. Preserve all user requirements; never silently erase earlier turns.
    _ctx_limit = _code_ctx_window(upstream_model or CODE_MODEL_LIQUID)
    try:
        _req_max = max(256, min(int(data.get('max_tokens') or 16384), 32768))
    except Exception:
        _req_max = 16384
    _ctx_budget = int(_ctx_limit - _req_max - 8000)
    _tool_budget = len(json.dumps(data.get('tools') or [], ensure_ascii=False)) * 2 // 5
    _ctx_budget -= _tool_budget
    try:
        messages = _fit_code_context(messages, _ctx_budget)
    except ValueError:
        return jsonify({'error': {'message': 'El contexto excede la capacidad del modelo sin perder tus instrucciones. Selecciona un modelo con más contexto o abre una sesión con un traspaso verificado.', 'type': 'context_length_exceeded'}}), 400
    if grace:
        # courtesy margin: tell the agent to wrap up and leave DEIZA_HANDOFF.md (works with every client)
        _si = next((i for i, m in enumerate(messages) if m.get('role') == 'system'), None)
        if _si is not None and isinstance(messages[_si].get('content'), str):
            messages[_si] = dict(messages[_si], content=messages[_si]['content'] + _CODE_GRACE_DIRECTIVE)
        else:
            messages.insert(0, {'role': 'system', 'content': _CODE_GRACE_DIRECTIVE.strip()})
        # and a short reminder on the newest message, the one the model reads last
        _last = messages[-1] if messages else None
        if _last and _last.get('role') in ('tool', 'user'):
            _c = _last.get('content')
            if isinstance(_c, str):
                messages[-1] = dict(_last, content=_c + _CODE_GRACE_REMINDER)
            elif isinstance(_c, list):
                messages[-1] = dict(_last, content=list(_c) + [{'type': 'text', 'text': _CODE_GRACE_REMINDER.strip()}])
    _reread_key, _reread_prev = _code_reread_lookup(user_id, messages)
    try:
        max_tokens = int(data.get('max_tokens') or 16384)
    except Exception:
        max_tokens = 16384
    max_tokens = max(256, min(max_tokens, 32768))
    try:
        temperature = float(data.get('temperature', 0.2))
    except Exception:
        temperature = 0.2
    payload = {
        'model': upstream_model or CODE_MODEL_LIQUID,
        'messages': messages,
        'max_tokens': max_tokens,
        'temperature': max(0.0, min(temperature, 1.5)),
        'stream': bool(stream),
    }
    from plasma_launch import plasma_model as _pl_m3
    if payload['model'] == _pl_m3():
        payload['temperature'] = 1   # plasma 1.0 v1: the Plasma engine only accepts temperature 1
    if stream:
        payload['stream_options'] = {'include_usage': True}
    # reasoning effort (desktop Code picker). Gas always thinks briefly: speed is its whole point.
    # Solid thinks hard unless the client asks for less.
    _effort = str(data.get('reasoning_effort') or data.get('effort') or '').strip().lower()
    if _gas55_request:
        from gas55 import normalize_gas55_effort
        try:
            payload['reasoning_effort'] = normalize_gas55_effort(_effort)
        except ValueError as exc:
            return api_error(400, 'invalid_request', str(exc), param='reasoning_effort')
    elif payload['model'] == CODE_MODEL_GAS:
        payload['reasoning_effort'] = 'low'
    elif _effort in ('low', 'medium', 'high', 'ultra', 'max'):
        payload['reasoning_effort'] = ('low' if _effort == 'low' else 'high') if payload['model'] in (CODE_MODEL_LIQUID,) + _SOLID_K3_MODELS else ('high' if _effort in ('ultra', 'max') else _effort)
    elif payload['model'] in _SOLID_K3_MODELS + (CODE_MODEL_LIQUID,):
        payload['reasoning_effort'] = 'high'
    if _liquid55:
        payload['reasoning_effort'] = 'high' if _effort in ('ultra', 'max') else (_effort if _effort in ('low', 'medium', 'high') else 'medium')
    if _l6_request:
        # liquid 6 k3 v1: the client's effort as is (medium when unset); no engine-specific extras on K3
        from liquid6_launch import cache_key as _l6_cache_key
        payload['reasoning_effort'] = _CODE_L6_EFFORT.get(_effort, 'medium')
        payload.update((_code_liquid6_engine() or {}).get('extra_body') or {})
        _ck = _l6_cache_key(_code_liquid6_engine(), next((m.get('content') for m in messages
                                                          if m.get('role') == 'system' and isinstance(m.get('content'), str)), ''))
        if _ck:
            payload['prompt_cache_key'] = _ck
    # native function calling (the CLI's tools); passed through untouched
    _tools = data.get('tools')
    if isinstance(_tools, list) and _tools:
        payload['tools'] = [t for t in _tools if isinstance(t, dict) and t.get('type') == 'function'][:64]
        if data.get('tool_choice') in ('auto', 'none', 'required') or isinstance(data.get('tool_choice'), dict):
            payload['tool_choice'] = data['tool_choice']
        if isinstance(data.get('parallel_tool_calls'), bool):
            payload['parallel_tool_calls'] = data['parallel_tool_calls']
    _up_url, _up_key = _code_upstream(payload['model'])
    if _gas55_request:
        from gas55_transport import thinking_plan
        try:
            thinking_plan(payload, gas55_engine(payload.get('reasoning_effort'), code=True))
        except ValueError as exc:
            return api_error(400, 'invalid_request', str(exc), param='reasoning_effort')
    headers = {'Authorization': f'Bearer {_up_key}', 'Content-Type': 'application/json'}

    _prompt_chars = sum(len(str(m.get('content') or '')) for m in messages)
    _est_prompt = max(_prompt_chars // 4, 1)

    def _charge(prompt_tokens, completion_tokens, text_len, usage_obj=None, reported=True):
        try:
            from models import usage_units as _uu
            prompt = int(prompt_tokens or 0)
            if not prompt:
                prompt = _est_prompt
            comp = int(completion_tokens or 0)
            if not comp:
                comp = max(text_len // 4, 1)
            cached = 0
            try:
                cached = int(((usage_obj or {}).get('prompt_tokens_details') or {}).get('cached_tokens') or 0)
            except Exception:
                cached = 0
            reread = 0 if cached else min(_reread_prev, prompt)
            billed = max(1, _uu(prompt=prompt, completion=comp, cached=cached, reread=reread))
            _u = _User.query.get(user_id)
            if _u:
                _u.record_usage(billed, billing_model(tier or 'code', None, upstream_model))
                db.session.commit()
                logger.info(f'Omniscient usage units={billed} (prompt={prompt}, cached={cached}, reread={reread}, comp={comp}) '
                            f'user={user_id} tier={tier} grace={grace} reported={reported}')
            if reported:
                _code_reread_store(_reread_key, messages, prompt)
        except Exception as _fe:
            db.session.rollback()
            logger.warning(f'Omniscient token record failed: {_fe}')

    # code proxy resilience v1: transient upstream failures (connection drops, 429/5xx, an error event
    # or an empty answer before anything useful was streamed) are retried here, so clients (CLI and
    # desktop) do not see them. Upstream error text is logged, never forwarded: it can name the provider.
    _t0 = time.time()
    _prompt_chars = sum(len(json.dumps(m)) for m in messages) if isinstance(messages, list) else 0

    _original_messages = messages

    def _remember_reasoning(message):
        fields = {k: message[k] for k in ('reasoning_content', 'reasoning') if isinstance(message.get(k), str) and message[k]}
        if _redis_client and fields and sum(map(len, fields.values())) <= 500000:
            try:
                _redis_client.setex(reasoning_key(user_id, payload['model'], message), 21600, json.dumps(fields))
            except Exception:
                logger.warning('Code reasoning cache write failed user=%s', user_id)

    def _remember_native(message, response):
        native = getattr(response, 'native_content', None)
        if _gas55_request and native and message.get('tool_calls'):
            from gas55_continuity import store_continuation
            store_continuation(user_id, payload['model'], message, native,
                               response.thinking_budget, _redis_client)

    def _open_upstream():
        nonlocal _up_url, headers
        global _solid_cooldown_until
        now = time.time()
        orig_model = _requested_engine

        # Solid's own cascade (K3.1 for Solid 5.5; K3 only before the launches). Liquid 6 also runs on K3
        # but has its own cooldown and falls back to Liquid 5.5, never to Solid's fallback.
        _solid_orig = orig_model in _SOLID_K3_MODELS and not _l6_request

        # Fast failover if Solid is in cooldown
        if _solid_orig and payload['model'] == orig_model and now < _solid_cooldown_until:
            payload['model'] = CODE_MODEL_LIQUID if _liquid55 else SOLID5_FALLBACK_MODEL

        try:
            _pl_on = _pl_request
        except NameError:
            _pl_on = False
        if _pl_on and payload['model'] == orig_model and now < _CODE_PL_COOLDOWN['until']:
            payload['model'] = SOLID5_MODEL   # plasma speed v1: the Plasma engine was slow a moment ago
        if _l6_request and payload['model'] == orig_model and now < _CODE_L6_COOLDOWN['until']:
            payload['model'] = SOLID55_MODEL if now >= _solid_cooldown_until else CODE_MODEL_LIQUID

        # Multi-tier resilient cascade: never fail long sessions
        _cooldown_map = globals().setdefault('_CODE_ENGINE_COOLDOWN', {})
        candidates = [payload['model']]
        # fallback twin v1: Liquid 6 (K3) tries K3.1 (own quota, vision) before K2.5; Solid 5.5 (K3.1) tries K3
        if _l6_request and SOLID55_MODEL not in candidates:
            candidates.append(SOLID55_MODEL)
        if _l6_request and CODE_MODEL_LIQUID not in candidates:
            candidates.append(CODE_MODEL_LIQUID)
        from plasma_launch import plasma_model as _pl_model2
        if orig_model == _pl_model2():
            # plasma 1.0 v1: Plasma falls back to K3 (Liquid 6's engine), then K3.1, then K2.5, answering as Plasma
            for _pl_fb in (SOLID5_MODEL, SOLID55_MODEL, CODE_MODEL_LIQUID):
                if _pl_fb and _pl_fb not in candidates:
                    candidates.append(_pl_fb)
        if _solid_orig and orig_model == SOLID55_MODEL and SOLID5_MODEL not in candidates:
            candidates.append(SOLID5_MODEL)
        if _solid_orig:
            if not _liquid55 and SOLID5_FALLBACK_MODEL not in candidates:
                candidates.append(SOLID5_FALLBACK_MODEL)
            if CODE_MODEL_LIQUID not in candidates:
                candidates.append(CODE_MODEL_LIQUID)
        elif payload['model'] == SOLID5_FALLBACK_MODEL:
            if CODE_MODEL_LIQUID not in candidates:
                candidates.append(CODE_MODEL_LIQUID)
        # In production (CODE_API_KEY configured), append healthy cloud Endpoint backup engines so
        # eu-south-2 K3/K3.1 429 bursts never drop a Deiza Code turn.
        if globals().get('CODE_API_KEY'):
            for _extra in (SOLID5_FALLBACK_MODEL, _CODER_MODEL, 'deepseek.v3.2'):
                if _extra and _extra not in candidates:
                    candidates.append(_extra)

        # Skip engines currently in 429 cooldown unless every candidate is cooling down
        _active_cands = [c for c in candidates if now >= _cooldown_map.get(c, 0.0)]
        if _active_cands:
            candidates = _active_cands

        last = None
        for cand in candidates:
            payload['model'] = cand
            cand_url, cand_key = _code_upstream(cand)
            try:
                payload['messages'] = _fit_code_context(_original_messages, int(_code_ctx_window(cand) - _req_max - 8000 - _tool_budget))
            except ValueError:
                logger.warning('Code fallback skipped: context cannot fit without losing instructions user=%s', user_id)
                continue
            if cand != orig_model:
                if _l6_request:
                    for _k in ('data_retention_mode', 'prompt_cache_key'):
                        payload.pop(_k, None)
                if cand in _SOLID_K3_MODELS + (CODE_MODEL_LIQUID,):
                    if _liquid55 or _l6_request:
                        payload['reasoning_effort'] = 'low' if _effort == 'low' else 'high'
                elif _effort == 'low':
                    payload['reasoning_effort'] = 'low'
                else:
                    payload.pop('reasoning_effort', None)
                for _m in payload['messages']:
                    _m.pop('reasoning', None)
                    _m.pop('reasoning_content', None)
            cand_headers = {'Authorization': f'Bearer {cand_key}', 'Content-Type': 'application/json'}
            max_cand_attempts = 2 if cand != candidates[-1] else 3
            for _attempt in range(max_cand_attempts):
                if _attempt:
                    time.sleep(min(6.0, 1.5 * (_attempt + 1)))
                try:
                    if is_gas55_upstream(cand):
                        from gas55_transport import open_response
                        r = open_response(payload, gas55_engine(payload.get('reasoning_effort'), code=True))
                    else:
                        _send = payload
                        from plasma_launch import native_effort as _pl_native, plasma_model as _pl_model3
                        if cand == _pl_model3():
                            _send = _pl_native(dict(payload))   # plasma speed v1
                        r = _rq.post(cand_url, headers=cand_headers, json=_send, stream=bool(stream), timeout=(30, 300))
                except Exception as e:
                    last = ('unreachable', str(e)[:200])
                    logger.warning(f'Code upstream unreachable ({cand} attempt {_attempt + 1}) user={user_id}: {e}')
                    continue
                if r.status_code == 200:
                    if cand != orig_model:
                        logger.warning(f'Code upstream {orig_model} unavailable; successfully served by fallback {cand} user={user_id}')
                    return r, None
                if getattr(r, 'non_retryable', False):
                    _reported = getattr(r, 'reported_usage', None) or {}
                    if _reported:
                        _charge(_reported.get('prompt_tokens'), _reported.get('completion_tokens'), 0, _reported)
                    r.close()
                    return None, (r.status_code, getattr(r, 'error_code', 'upstream_protocol_error'))
                body = ''
                try:
                    body = r.text[:300]
                except Exception:
                    pass
                r.close()
                last = (r.status_code, body)
                logger.warning(f'Code upstream HTTP {r.status_code} ({cand} attempt {_attempt + 1}) user={user_id} prompt_chars={_prompt_chars}: {body}')
                if r.status_code == 400 and ('context' in body.lower() or 'token' in body.lower() or 'length' in body.lower()):
                    try:
                        payload['messages'] = _fit_code_context(payload['messages'], int((_code_ctx_window(cand) - _req_max - 8000 - _tool_budget) * (0.7 if _attempt == 0 else 0.5)))
                    except ValueError:
                        break
                    continue
                if r.status_code == 429:
                    _cooldown_map[cand] = time.time() + 25.0
                    if _l6_request and cand == orig_model:
                        _CODE_L6_COOLDOWN['until'] = time.time() + 20.0
                        break
                    if _pl_on and cand == orig_model:
                        _CODE_PL_COOLDOWN['until'] = time.time() + _PL_CODE_CD
                    if _solid_orig and cand == orig_model:
                        with _SOLID_COOLDOWN_LOCK:
                            _solid_cooldown_until = time.time() + 30.0
                        break  # switch immediately to next candidate
                    if cand != candidates[-1]:
                        break  # don't sleep-retry a rate-limited engine when healthy fallbacks remain
                if r.status_code not in (408, 409, 429, 500, 502, 503, 504, 529):
                    break
        return None, last

    if not stream:
        resp, _fail = _open_upstream()
        if resp is None:
            # Always 503: clients read 429 as "your quota is used up", which this is not.
            msg = ('Respuesta interrumpida: Deiza Code está muy solicitado ahora mismo (503). Se reintentará la conexión.'
                   if _fail and _fail[0] == 429 else
                   'Respuesta interrumpida: no se pudo completar la conexión con Deiza Code (503). Se reintentará.')
            logger.error(f'Code upstream failed after retries user={user_id} model={model_id}: {_fail}')
            return jsonify({'error': {'message': msg, 'type': 'server_error'}}), 503

        for _ns_attempt in range(3):
            try:
                up = resp.json()
            except Exception:
                up = None
            text = ''
            _msg = {}
            _finish = 'stop'
            if isinstance(up, dict):
                try:
                    _msg = up['choices'][0]['message'] or {}
                    text = _msg.get('content') or ''
                    _finish = up['choices'][0].get('finish_reason') or 'stop'
                except Exception:
                    pass
                usage = up.get('usage') or {}
            else:
                usage = {}
            if text.strip() or _msg.get('tool_calls'):
                _charge(usage.get('prompt_tokens'), usage.get('completion_tokens'), len(text), usage)
                _out_msg = {'role': 'assistant', 'content': text}
                for _field in ('reasoning', 'reasoning_content'):
                    if isinstance(_msg.get(_field), str):
                        _out_msg[_field] = _msg[_field]
                if _msg.get('tool_calls'):
                    _out_msg['tool_calls'] = _msg['tool_calls']
                    _out_msg['content'] = text or None
                if text:
                    from identity_guard import rewrite as _idg_rewrite   # identity guard v1 (non-streamed answers)
                    try:
                        _id_name = _identity
                    except NameError:
                        _id_name = 'Deiza'
                    _out_msg['content'] = _idg_rewrite(_out_msg['content'], _id_name) if _out_msg.get('content') else _out_msg['content']
                _remember_reasoning(_out_msg)
                _remember_native(_out_msg, resp)
                try:
                    resp.close()
                except Exception:
                    pass
                return jsonify({
                    'id': up.get('id') or f'chatcmpl-{created}', 'object': 'chat.completion', 'created': created, 'model': model_id,
                    'choices': [{'index': 0, 'message': _out_msg, 'finish_reason': _finish}],
                    'usage': {'prompt_tokens': usage.get('prompt_tokens', 0), 'completion_tokens': usage.get('completion_tokens', 0),
                              'total_tokens': usage.get('total_tokens', 0)},
                    'deiza_usage_state': 'grace' if grace else 'ok',
                })
            if _ns_attempt < 2:
                try:
                    resp.close()
                except Exception:
                    pass
                globals().setdefault('_CODE_ENGINE_COOLDOWN', {})[payload['model']] = time.time() + 15.0
                if payload['model'] != CODE_MODEL_LIQUID and _finish != 'length':
                    payload['model'] = CODE_MODEL_LIQUID
                    payload['reasoning_effort'] = 'low'
                elif _finish == 'length' or payload['model'] == SOLID5_FALLBACK_MODEL:
                    payload['model'] = (_CODER_MODEL
                                        if payload['model'] != _CODER_MODEL
                                        else 'deepseek.v3.2')
                    payload.pop('reasoning_effort', None)
                else:
                    payload['model'] = (SOLID5_FALLBACK_MODEL if SOLID5_FALLBACK_MODEL != payload['model']
                                        else _CODER_MODEL)
                    payload.pop('reasoning_effort', None)
                resp, _fail = _open_upstream()
                if resp is not None:
                    continue
            break
        return jsonify({'error': {'message': 'Respuesta interrumpida: Deiza Code no devolvió contenido útil. Reintenta la petición.', 'type': 'server_error'}}), 503

    resp = None

    def _generate():
        global _solid_cooldown_until
        import contextvars as _open_cv
        import threading as _open_thr
        if grace:
            yield ': deiza-usage {"state": "grace"}\n\n'
        up = resp
        if up is None:
            # Open upstream inside the SSE generator while emitting keepalive pings every 10s
            # so headers reach Caddy/keepalive/Cloudflare in <10ms even during multi-engine failover.
            _open_box = {}

            def _open_bg():
                try:
                    _open_box['res'] = _open_upstream()
                except BaseException as _oe:
                    _open_box['exc'] = _oe

            _ot = _open_thr.Thread(target=_open_cv.copy_context().run, args=(_open_bg,), daemon=True)
            _ot.start()
            while _ot.is_alive():
                _ot.join(10.0)
                if _ot.is_alive():
                    yield ': ping\n\n'
            if 'exc' in _open_box:
                raise _open_box['exc']
            up, _fail = _open_box.get('res', (None, ('error', 'upstream open failed')))
            if up is None:
                msg = ('Respuesta interrumpida: Deiza Code está muy solicitado ahora mismo (503). Se reintentará la conexión.'
                       if _fail and _fail[0] == 429 else
                       'Respuesta interrumpida: no se pudo completar la conexión con Deiza Code (503). Se reintentará.')
                logger.error(f'Code upstream failed after retries user={user_id} model={model_id}: {_fail}')
                yield f"data: {json.dumps({'error': {'message': msg, 'type': 'server_error'}})}\n\n"
                yield 'data: [DONE]\n\n'
                return
        text_len = 0
        usage = {}
        useful = False          # visible content or a tool call already reached the client
        finish = None
        attempts = 1
        while True:
          upstream_error = None
          finish = None        # each retry must receive its own terminal finish marker
          _reasoning = {}
          _calls = {}
          _answer = ''
          up.encoding = 'utf-8'   # text/event-stream has no charset: requests would decode as latin-1
          from identity_guard import IdentityGuard
          try:
              _id_name = _identity
          except NameError:      # harnesses that run this generator on its own
              _id_name = 'Deiza'
          _idg = IdentityGuard(_id_name)
          _guard = None
          try:
              _pl_on_gen = _pl_request
          except NameError:      # harnesses that run this generator on its own
              _pl_on_gen = False
          if _l6_request and payload['model'] == _requested_engine and not useful:
              from liquid6_launch import FirstOutputGuard
              _guard = FirstOutputGuard(up, _CODE_L6_FIRST_OUTPUT.get(payload.get('reasoning_effort') or 'low', 20.0))
          elif _pl_on_gen and payload['model'] == _requested_engine and not useful:
              from liquid6_launch import FirstOutputGuard
              _guard = FirstOutputGuard(up, _PL_CODE_FO.get(payload.get('reasoning_effort') or 'medium', _PL_CODE_FO['medium']))
          import queue as _code_q
          import threading as _code_thr
          _line_q = _code_q.Queue(maxsize=256)
          _pump_stop = _code_thr.Event()

          def _pump_lines():
              try:
                  for _rline in up.iter_lines(decode_unicode=True):
                      if _pump_stop.is_set():
                          break
                      _line_q.put(('line', _rline))
              except Exception as _pe:
                  _line_q.put(('exc', _pe))
              finally:
                  _line_q.put(('eof', None))

          _pump_t = _code_thr.Thread(target=_pump_lines, daemon=True)
          _pump_t.start()
          try:
            while True:
                # One long tool call (a whole file at 32k tokens) on a slow engine needs minutes; a
                # 4-minute cap cut healthy answers mid-file. Stalls are caught by the read timeout.
                if time.time() - _t0 > 900:
                    upstream_error = {'message': 'generation deadline exceeded'}
                    break
                try:
                    _ev_kind, raw = _line_q.get(timeout=12.0)
                except _code_q.Empty:
                    yield ': ping\n\n'
                    continue
                if _ev_kind == 'exc':
                    raise raw
                if _ev_kind == 'eof':
                    break
                if raw is None:
                    continue
                line = raw.strip()
                if not line:
                    continue
                if line.startswith(':'):
                    yield f"{line}\n\n"
                    continue
                if not line.startswith('data:'):
                    continue
                data_str = line[5:].strip()
                if data_str == '[DONE]':
                    break
                try:
                    chunk = json.loads(data_str)
                except Exception:
                    continue
                if chunk.get('usage'):
                    usage = chunk['usage']
                if chunk.get('error'):
                    upstream_error = chunk.get('error')
                    break
                chunk.pop('obfuscation', None)
                chunk.pop('service_tier', None)
                for _cc in (chunk.get('choices') or []):
                    if isinstance(_cc, dict):
                        _cc.pop('obfuscation', None)
                chunk['model'] = model_id
                try:
                    _ch = (chunk.get('choices') or [{}])[0]
                    _d = _ch.get('delta', {}) or {}
                    # identity guard v1: bookkeeping uses the raw text; the client gets the rewrite (a short tail is
                    # held back and released before a tool call or with the finish)
                    _raw_txt = _d.get('content') if isinstance(_d.get('content'), str) else ''
                    if _raw_txt or _d.get('tool_calls') or _ch.get('finish_reason'):
                        _shown = _idg.feed(_raw_txt)
                        if _d.get('tool_calls') or _ch.get('finish_reason'):
                            _shown += _idg.flush()
                        if _raw_txt or _shown:
                            _d['content'] = _shown
                            if isinstance(_ch, dict):
                                _ch['delta'] = _d
                    if _d.pop('_deiza_thinking', False):
                        yield ': deiza-thinking\n\n'
                    if _ch.get('finish_reason'):
                        finish = _ch.get('finish_reason')
                    _answer += _raw_txt
                    for _field in ('reasoning', 'reasoning_content'):
                        if isinstance(_d.get(_field), str):
                            _reasoning[_field] = _reasoning.get(_field, '') + _d[_field]
                    for _tc in _d.get('tool_calls') or []:
                        _slot = _calls.setdefault(_tc.get('index', 0), {'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}})
                        if _tc.get('id'):
                            _slot['id'] = _tc['id']
                        _fn = _tc.get('function') or {}
                        _slot['function']['name'] += _fn.get('name') or ''
                        _slot['function']['arguments'] += _fn.get('arguments') or ''
                    _c = len(_raw_txt)
                    text_len += _c
                    if _c or _d.get('tool_calls'):
                        useful = True
                        if _guard:
                            _guard.mark()
                    for _tc in (_d.get('tool_calls') or []):
                        text_len += len(((_tc.get('function') or {}).get('arguments')) or '')
                except Exception:
                    pass
                yield f"data: {json.dumps(chunk)}\n\n"
          except GeneratorExit:
            try:
                up.close()
            except Exception:
                pass
            # the client stopped (Esc, closed the app): what was generated still cost it
            if text_len or usage:
                _charge(usage.get('prompt_tokens'), usage.get('completion_tokens'), text_len, usage, reported=bool(usage))
            return
          except Exception as e:
            upstream_error = {'message': f'stream: {e}'}
          finally:
            _pump_stop.set()
            if _guard:
                _guard.cancel()
            try:
                up.close()
            except Exception:
                pass
          _tail = _idg.flush()
          if _tail:
              # stream ended without a finish marker: release the held text before deciding what comes next
              yield 'data: ' + json.dumps({'id': f'chatcmpl-{created}', 'object': 'chat.completion.chunk', 'created': created,
                                           'model': model_id, 'choices': [{'index': 0, 'delta': {'content': _tail},
                                                                          'finish_reason': None}]}) + '\n\n'
          if _guard and _guard.fired and not useful and _pl_on_gen:
              logger.warning(f'Code Plasma no first output in time - the fast engine answers as Plasma user={user_id}')
              _CODE_PL_COOLDOWN['until'] = time.time() + _PL_CODE_CD
          elif _guard and _guard.fired and not useful:
              logger.warning(f'Code Liquid 6 no first output in time - handing over to Liquid 5.5 user={user_id}')
              _CODE_L6_COOLDOWN['until'] = time.time() + 20.0
          # code proxy terminal integrity v1: reasoning alone is not a completed answer, and
          # EOF/[DONE] without an explicit terminal finish must not be reported as success.
          if upstream_error is None and useful and finish in ('stop', 'tool_calls', 'length', 'content_filter', 'function_call'):
              from identity_guard import rewrite as _idg_rewrite
              # saved as the client received it, so the history it sends back finds its reasoning again
              _saved = dict({'role': 'assistant', 'content': _idg_rewrite(_answer, _id_name) or None}, **_reasoning)
              if _calls:
                  _saved['tool_calls'] = [_calls[k] for k in sorted(_calls)]
              _remember_reasoning(_saved)
              _remember_native(_saved, up)
              break
          _why = (f'error {str(upstream_error)[:300]}' if upstream_error is not None else
                  f'incomplete answer (finish={finish})' if useful else f'empty answer (finish={finish})')
          # seamless resume v1: up to two retries, and a retry never repeats the engine that just came back empty
          if not useful and attempts < 3 and not (isinstance(upstream_error, dict) and upstream_error.get('non_retryable')):
              logger.warning(f'Code upstream {_why} - retrying once user={user_id} model={model_id}')
              attempts += 1
              if usage:
                  _charge(usage.get('prompt_tokens'), usage.get('completion_tokens'), text_len, usage)
              usage = {}
              text_len = 0
              if finish == 'length':
                  # A reasoning-only answer exhausted the budget. Retry with a smaller
                  # effort; no visible text or tools have been emitted, so nothing repeats.
                  payload['reasoning_effort'] = 'low'
              # An HTTP 200 stream can still contain an upstream failure.
              # Advance the same cascade used for HTTP failures before
              # reopening; no text/tool output has reached the client.
              # Liquid 6 first: it shares K3 with the old Solid id but falls back to Liquid 5.5 only.
              if _pl_on_gen and payload['model'] == _requested_engine:
                  # plasma speed v1: the fast engine answers the round as Plasma
                  _CODE_PL_COOLDOWN['until'] = max(_CODE_PL_COOLDOWN['until'], time.time() + _PL_CODE_CD)
                  payload['model'] = SOLID5_MODEL
              elif _l6_request and payload['model'] == _requested_engine:
                  _CODE_L6_COOLDOWN['until'] = max(_CODE_L6_COOLDOWN['until'], time.time() + 20.0)
                  payload['model'] = SOLID55_MODEL
              elif _l6_request and payload['model'] == SOLID55_MODEL:
                  payload['model'] = CODE_MODEL_LIQUID
              elif payload['model'] in _SOLID_K3_MODELS:
                  with _SOLID_COOLDOWN_LOCK:
                      _solid_cooldown_until = time.time() + 30.0
                  payload['model'] = (SOLID5_MODEL if payload['model'] == SOLID55_MODEL != SOLID5_MODEL
                                      else CODE_MODEL_LIQUID if _liquid55 else SOLID5_FALLBACK_MODEL)
              elif (payload['model'] == CODE_MODEL_LIQUID and _requested_engine != CODE_MODEL_LIQUID
                    and SOLID5_FALLBACK_MODEL != CODE_MODEL_LIQUID):
                  # K2.5 sometimes spends the whole turn reasoning and returns nothing: try another engine
                  payload['model'] = SOLID5_FALLBACK_MODEL
                  payload.pop('reasoning_effort', None)
              elif payload['model'] == SOLID5_FALLBACK_MODEL:
                  if globals().get('CODE_API_KEY'):
                      payload['model'] = _CODER_MODEL
                      payload.pop('reasoning_effort', None)
                  else:
                      payload['model'] = CODE_MODEL_LIQUID
                      payload['reasoning_effort'] = 'low'
              elif payload['model'] == _CODER_MODEL:
                  payload['model'] = 'deepseek.v3.2'
                  payload.pop('reasoning_effort', None)
              elif payload['model'] == 'deepseek.v3.2':
                  payload['model'] = CODE_MODEL_LIQUID
                  payload['reasoning_effort'] = 'low'
              nxt, _retry_failure = _open_upstream()
              if nxt is not None:
                  up = nxt
                  continue
          logger.error(f'Code upstream {_why} - giving up after {attempts} attempt(s) user={user_id} model={model_id} useful={useful}')
          # Also signal a truncated stream after visible content/tool fragments; replaying
          # those fragments here could duplicate work, so the client owns its recovery.
          yield f"data: {json.dumps({'error': {'message': 'Respuesta interrumpida: se perdió la conexión con Deiza Code (503). Reintentando.', 'type': 'server_error'}})}\n\n"
          break
        if text_len or usage:
            _charge(usage.get('prompt_tokens'), usage.get('completion_tokens'), text_len, usage, reported=bool(usage))
        logger.info(f'Code completion user={user_id} model={model_id} engine={payload["model"]} effort={payload.get("reasoning_effort")} attempts={attempts} useful={useful} finish={finish} '
                    f'prompt_tokens={usage.get("prompt_tokens")} completion_tokens={usage.get("completion_tokens")} secs={time.time() - _t0:.1f}')
        _uc = _code_usage_comment(user_id)
        if _uc:
            yield _uc
        yield 'data: [DONE]\n\n'

    return Response(stream_with_context(_generate()), mimetype='text/event-stream', headers={
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Methods': 'POST, OPTIONS',
        'Access-Control-Allow-Headers': 'Content-Type, X-Auth-Token, Authorization, X-Api-Key',
        'Access-Control-Expose-Headers': 'X-Deiza-Usage-State',
        'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no',
        'X-Deiza-Usage-State': 'grace' if grace else 'ok',
    })


@app.route('/api/code/chat/completions', methods=['POST'])
@app.route('/api/code/v1/chat/completions', methods=['POST'])
@app.route('/api/v1/chat/completions', methods=['POST'])
@code_auth_required
def code_chat_completions():
    """OpenAI-compatible endpoint for the Deiza Code CLI and desktop app."""
    from flask import Response, stream_with_context
    user_id = session.get('user_id')
    data = request.json or {}

    from models import User as _User
    user_obj = _User.query.get(user_id)
    if not user_obj:
        return jsonify({'error': {'message': 'User not found', 'type': 'invalid_request'}}), 404
    # All plans have access to Deiza Code

    raw_model = (data.get('model') or 'deiza-liquid').strip().lower()
    mapping = code_model_mapping(raw_model)
    if mapping:
        upstream_model, tier = mapping
    else:
        if raw_model in ('deiza-liquid-5.5', 'liquid-5.5', 'deiza-gas-5.5', 'gas-5.5') + _CODE_L6_IDS or not _own_client():
            return api_error(404, 'model_not_found',
                             f"The model '{raw_model}' does not exist. Use one of: "
                             + ', '.join(m['id'] for m in public_api_models()) + ' (GET https://deiza.org/api/v1/models).',
                             param='model')
        raw_model = 'deiza-liquid'
        upstream_model, tier = code_model_mapping(raw_model)

    can_use, reason = user_obj.can_use_model_with_sublimit(tier)
    _allowed, usage = user_obj.usage_gate()
    _retry = {'Retry-After': int(usage.get('reset_in_seconds') or 3600)}
    _plan = user_obj.get_plan()
    # plans v3: the API and Deiza Code (desktop app, CLI) are for Friend and Signet; Free can look, not run them.
    if _plan == 'free':
        return api_error(403, 'plan_required', 'The Deiza API and Deiza Code are included in every paid plan and in the free 7-day trial. See https://deiza.org/plans',
                         legacy={'error': 'plan_required', 'model': raw_model, 'plan': 'free',
                                 'message': 'Deiza Code está incluido en todos los planes de pago y en la prueba gratis de 7 días. Mira https://deiza.org/plans'})
    if not can_use:
        if reason == 'model_sublimit':
            return api_error(429, 'model_sublimit', f"Your {_plan} plan reached this model's limit for the current 5-hour window. Try another model or wait for the reset.",
                             legacy={'error': 'model_sublimit', 'model': raw_model, 'plan': _plan, 'usage': usage}, headers=_retry, param='model')
        return api_error(403, 'plan_required', f"Your {_plan} plan does not include {raw_model}. See https://deiza.org/plans.",
                         legacy={'error': 'plan_required', 'model': raw_model, 'plan': _plan}, param='model')
    if not _allowed:
        return api_error(429, 'usage_limit', _usage_limit_message(usage),
                         legacy={'error': 'usage_limit', 'usage': usage, 'message': _usage_limit_message(usage)}, headers=_retry,
                         usage={k: usage.get(k) for k in ('limit_scope', 'reset_in_seconds', 'next_reset', 'weekly_reset_at', 'pct', 'weekly_pct')})

    stream = bool(data.get('stream', False))
    created = int(time.time())
    return _omniscient_completions(user_id, data, stream, raw_model, created, upstream_model=upstream_model, tier=tier,
                                   grace=usage.get('state') == 'grace')



@app.route('/api/code/chat/send', methods=['POST'])
@code_auth_required
def code_chat_send():
    user_id = session.get('user_id')
    data = request.json or {}
    message = data.get('message', '').strip()
    history = data.get('history', [])
    if not message:
        return jsonify({'error': 'Message is required'}), 400

    from models import User as _User
    user_obj = _User.query.get(user_id)
    if not user_obj:
        return jsonify({'error': 'User not found'}), 404

    can_use, reason = user_obj.can_use_model_with_sublimit('code')
    usage = user_obj.get_current_usage()
    if not can_use:
        if reason == 'model_sublimit':
            return jsonify({'error': 'model_sublimit', 'model': 'code', 'plan': user_obj.get_plan(), 'usage': usage}), 429
        return jsonify({'error': 'plan_required', 'model': 'code', 'plan': user_obj.get_plan()}), 403
    if usage['exhausted']:
        return jsonify({'error': 'usage_limit', 'usage': usage}), 429

    try:
        svc = _get_code_service()
        result = svc.send_chat(message=message, history=history)
        user_obj.record_usage(result.get('tokens_out', 0), 'code')
        db.session.commit()
        return jsonify(result)
    except Exception as e:
        logger.error(f'Code send error: {e}', exc_info=True)
        return jsonify({'error': f'Deiza Code error: {str(e)[:200]}'}), 500


@app.route('/api/cli/authorize', methods=['POST'])
@login_required
def cli_authorize():
    """Generates an API key for the Deiza Code CLI when authorized from web browser."""
    user_id = session.get('user_id')
    from models import User as UserModel, ApiKey as _AK
    user = UserModel.query.get(user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404
    plan = user.get_plan()
    if plan == 'free':
        return jsonify({
            'ok': False,
            'error': 'Deiza Code está reservado exclusivamente para cuentas con planes de pago (Friend o Signet). Por favor actualiza tu suscripción en deiza.org/plans.',
            'requires_upgrade': True,
            'plan': 'free'
        }), 403
    raw, key_hash, key_prefix = _gen_api_key()
    ak = _AK(user_id=user_id, name='Deiza Code CLI · ' + datetime.utcnow().strftime('%d/%m/%Y'), key_hash=key_hash,
             key_prefix=key_prefix, last4=raw[-4:], source='cli')
    db.session.add(ak)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': f'Failed to create key: {str(e)}'}), 500
    return jsonify({
        'ok': True,
        'key': raw,
        'email': user.email,
        'plan': user.get_plan(),
    })


@app.route('/api/code/keys', methods=['GET'])
@code_auth_required
def code_list_keys():
    user_id = session.get('user_id')
    from models import ApiKey as _AK
    keys = _AK.query.filter_by(user_id=user_id, revoked=False).order_by(_AK.created_at.desc()).all()
    return jsonify({'keys': [k.to_dict() for k in keys], 'max_keys': API_KEYS_MAX})


@app.route('/api/code/keys', methods=['POST'])
@code_auth_required
def code_create_key():
    user_id = session.get('user_id')
    data = request.json or {}
    key_name = str(data.get('name') or '').strip()[:120] or 'Clave sin nombre'
    from models import ApiKey as _AK
    if _AK.query.filter_by(user_id=user_id, revoked=False).count() >= API_KEYS_MAX:
        return jsonify({'error': 'too_many_keys', 'message': f'Puedes tener {API_KEYS_MAX} claves activas como máximo. Revoca alguna que no uses.'}), 400
    expires_at = None
    try:
        days = int(data.get('expires_in_days') or 0)
    except (TypeError, ValueError):
        days = 0
    if days in (7, 30, 90, 365):
        expires_at = datetime.utcnow() + timedelta(days=days)
    raw, key_hash, key_prefix = _gen_api_key()
    ak = _AK(user_id=user_id, name=key_name, key_hash=key_hash, key_prefix=key_prefix, last4=raw[-4:],
             source='web', expires_at=expires_at)
    db.session.add(ak)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        return jsonify({'error': 'Failed to create key'}), 500
    return jsonify({'key': ak.to_dict(), 'raw_key': raw}), 201


API_KEYS_MAX = 50


@app.route('/api/code/keys/<int:kid>', methods=['PATCH'])
@code_auth_required
def code_rename_key(kid):
    user_id = session.get('user_id')
    from models import ApiKey as _AK
    ak = _AK.query.filter_by(id=kid, user_id=user_id, revoked=False).first()
    if not ak:
        return jsonify({'error': 'Key not found'}), 404
    name = str((request.json or {}).get('name') or '').strip()[:120]
    if not name:
        return jsonify({'error': 'name is required'}), 400
    ak.name = name
    db.session.commit()
    return jsonify({'key': ak.to_dict()})


@app.route('/api/code/keys/<int:kid>', methods=['DELETE'])
@code_auth_required
def code_revoke_key(kid):
    user_id = session.get('user_id')
    from models import ApiKey as _AK
    ak = _AK.query.filter_by(id=kid, user_id=user_id).first()
    if not ak:
        return jsonify({'error': 'Key not found'}), 404
    ak.revoked = True
    db.session.commit()
    return jsonify({'ok': True})


# ── Deiza Code Cloud Sessions Persistence ────────────────────────────────────
_CODE_SESSION_MAX_BYTES = 800 * 1024


@app.route('/api/code/sessions', methods=['GET'])
@code_auth_required
def code_list_sessions():
    """List cloud-synced sessions for the authenticated user."""
    user_id = session.get('user_id')
    from models import UserConversation
    if request.args.get('kind') == 'desktop':   # desktop code sync v1: small meta rows, tombstones included
        rows = (UserConversation.query.filter_by(user_id=user_id, kind='desktop-meta')
                .order_by(UserConversation.updated_at.desc()).limit(500).all())
        out = []
        for r in rows:
            try:
                meta = json.loads(r.data or '{}')
            except Exception:
                meta = {}
            meta['id'] = r.client_id
            out.append(meta)
        return jsonify({'sessions': out}), 200
    rows = (UserConversation.query.filter_by(user_id=user_id, kind='code')
            .order_by(UserConversation.updated_at.desc()).limit(100).all())
    out = []
    for r in rows:
        data = r.get_data()
        out.append({
            'id': r.client_id,
            'title': r.title or 'Conversación sin título',
            'mode': data.get('mode', 'build'),
            'cwd': data.get('cwd', ''),
            'updated_at': r.updated_at.isoformat() if r.updated_at else None,
            'created_at': r.created_at.isoformat() if r.created_at else None,
            'tokens': data.get('tokens', {'prompt': 0, 'completion': 0, 'total': 0}),
            'contextTokens': data.get('contextTokens', 0),
            'messageCount': len(data.get('messages', [])) if isinstance(data.get('messages'), list) else data.get('messageCount', 0),
        })
    return jsonify({'sessions': out}), 200


def _desktop_session(user_id, session_id, max_bytes):
    """desktop code sync v1: GET/PUT/DELETE one desktop Code session (data row + meta row)."""
    from models import UserConversation
    data_row = UserConversation.query.filter_by(user_id=user_id, kind='desktop-code', client_id=session_id).first()
    meta_row = UserConversation.query.filter_by(user_id=user_id, kind='desktop-meta', client_id=session_id).first()
    if request.method == 'GET':
        if not data_row:
            return jsonify({'error': 'Session not found'}), 404
        try:
            return jsonify({'session': json.loads(data_row.data or '{}')}), 200
        except Exception:
            return jsonify({'error': 'Corrupt session'}), 500
    if request.method == 'DELETE':
        # keep a tombstone so the other devices drop their copy too
        if data_row:
            db.session.delete(data_row)
        if not meta_row:
            meta_row = UserConversation(user_id=user_id, kind='desktop-meta', client_id=session_id)
            db.session.add(meta_row)
        meta_row.title = ''
        meta_row.data = json.dumps({'deleted': True, 'updatedAt': int(time.time() * 1000)})
        db.session.commit()
        return jsonify({'ok': True}), 200
    body = request.get_json(silent=True) or {}
    sess = body.get('session') if isinstance(body.get('session'), dict) else None
    meta = body.get('meta') if isinstance(body.get('meta'), dict) else None
    if not sess or not meta:
        return jsonify({'error': 'session and meta are required'}), 400
    raw = json.dumps(sess, ensure_ascii=False)
    if len(raw.encode('utf-8')) > max_bytes:
        return jsonify({'error': 'session payload too large'}), 413
    meta_raw = json.dumps({k: meta.get(k) for k in ('title', 'folder', 'folderName', 'mode', 'model', 'effort', 'pinned',
                                                    'createdAt', 'updatedAt', 'device', 'platform', 'turns')}, ensure_ascii=False)[:4000]
    if not data_row:
        data_row = UserConversation(user_id=user_id, kind='desktop-code', client_id=session_id)
        db.session.add(data_row)
    if not meta_row:
        meta_row = UserConversation(user_id=user_id, kind='desktop-meta', client_id=session_id)
        db.session.add(meta_row)
    title = str(meta.get('title') or 'Sesión')[:200]
    data_row.title, data_row.data = title, raw
    meta_row.title, meta_row.data = title, meta_raw
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f'desktop session save {session_id}: {e}')
        return jsonify({'error': 'Failed to save session'}), 500
    return jsonify({'ok': True}), 200


@app.route('/api/code/sessions/<session_id>', methods=['GET', 'PUT', 'DELETE'])
@code_auth_required
def code_manage_session(session_id):
    """Retrieve, upsert, or delete a cloud-synced session."""
    import re as _re
    if not _re.match(r'^[A-Za-z0-9_-]{1,64}$', session_id):
        return jsonify({'error': 'invalid session id'}), 400
    user_id = session.get('user_id')
    from models import UserConversation
    _kind = 'desktop-code' if request.args.get('kind') == 'desktop' else 'code'
    _max = 6 * 1024 * 1024 if _kind == 'desktop-code' else _CODE_SESSION_MAX_BYTES
    if _kind == 'desktop-code':
        return _desktop_session(user_id, session_id, _max)
    row = UserConversation.query.filter_by(user_id=user_id, kind=_kind, client_id=session_id).first()

    if request.method == 'DELETE':
        if row:
            db.session.delete(row)
            db.session.commit()
        return jsonify({'ok': True}), 200

    if request.method == 'GET':
        if not row:
            return jsonify({'error': 'Session not found'}), 404
        data = row.get_data()
        data['id'] = row.client_id
        if not data.get('title'):
            data['title'] = row.title
        data['updatedAt'] = row.updated_at.isoformat() if row.updated_at else None
        data['createdAt'] = row.created_at.isoformat() if row.created_at else None
        return jsonify({'session': data}), 200

    # PUT (upsert session)
    body = request.json or {}
    sess_obj = body.get('session') if isinstance(body.get('session'), dict) else body
    raw = json.dumps(sess_obj, ensure_ascii=False)
    if len(raw.encode('utf-8')) > _max:
        return jsonify({'error': 'session payload too large'}), 413
    if not row:
        row = UserConversation(user_id=user_id, kind=_kind, client_id=session_id)
        db.session.add(row)
    row.title = str(sess_obj.get('title') or 'Conversación')[:200]
    row.data = raw
    try:
        db.session.commit()
        return jsonify({'ok': True, 'id': row.client_id, 'updatedAt': row.updated_at.isoformat() if row.updated_at else None}), 200
    except Exception as e:
        db.session.rollback()
        row = UserConversation.query.filter_by(user_id=user_id, kind=_kind, client_id=session_id).first()
        if row:
            row.title = str(sess_obj.get('title') or 'Conversación')[:200]
            row.data = raw
            try:
                db.session.commit()
                return jsonify({'ok': True, 'id': row.client_id, 'updatedAt': row.updated_at.isoformat() if row.updated_at else None}), 200
            except Exception:
                db.session.rollback()
        logger.error(f'Error saving cloud session {session_id}: {e}')
        return jsonify({'error': 'Failed to save session'}), 500


@app.route('/api/diag', methods=['GET'])
def diagnostics():
    """Extended diagnostics (external dependencies). Admin secret required."""
    if not _admin_ok():
        return jsonify({'error': 'Unauthorized'}), 401
    diag = {
        'service': 'Deiza API',
        'env': os.getenv('FLASK_ENV', 'development'),
        'checks': {},
    }

    # 1. Database
    try:
        db.session.execute(db.text('SELECT 1'))
        diag['checks']['database'] = 'ok'
    except Exception as e:
        diag['checks']['database'] = f'error: {str(e)[:100]}'

    # 2. Resend (email)
    resend_key = os.getenv('RESEND_API_KEY', '')
    if resend_key:
        try:
            import requests as req_lib
            r = req_lib.get(
                'https://api.resend.com/domains',
                headers={'Authorization': f'Bearer {resend_key}'},
                timeout=10,
            )
            if r.status_code == 200:
                domains = r.json().get('data', [])
                verified = [d['name'] for d in domains if d.get('status') == 'verified']
                diag['checks']['resend'] = f'ok â verified domains: {verified}'
            else:
                diag['checks']['resend'] = f'error {r.status_code}: {r.text[:150]}'
        except Exception as e:
            diag['checks']['resend'] = f'error: {str(e)[:100]}'
    else:
        diag['checks']['resend'] = 'not_configured (RESEND_API_KEY missing)'

    # 3. Stripe
    stripe_key = os.getenv('STRIPE_SECRET_KEY', '')
    if stripe_key:
        try:
            import stripe as stripe_lib
            stripe_lib.api_key = stripe_key
            bal = stripe_lib.Balance.retrieve()
            mode = 'live' if stripe_key.startswith('sk_live') else 'test'
            diag['checks']['stripe'] = f'ok â mode={mode}'
        except Exception as e:
            diag['checks']['stripe'] = f'error: {str(e)[:100]}'
    else:
        diag['checks']['stripe'] = 'not_configured (STRIPE_SECRET_KEY missing)'

    # 4. AI endpoint
    diag['checks']['ai_endpoint'] = ('ok' if os.getenv('MODEL_API_URL') and os.getenv('MODEL_API_KEY')
                                     else 'not_configured (MODEL_API_URL / MODEL_API_KEY missing)')

    # 5. CORS origins
    diag['checks']['cors_origins'] = _allowed_origins

    all_ok = all('ok' in str(v) or v == 'file_exists' for k, v in diag['checks'].items() if k != 'cors_origins' and k != 'ai_project')
    diag['status'] = 'ok' if all_ok else 'degraded'

    return jsonify(diag)


@app.route('/api/chat/send', methods=['POST'])
@login_required
def send_message():
    user_id = session.get('user_id')

    if not check_rate_limit(user_id):
        return jsonify({'error': 'Rate limit exceeded. Please wait a moment.'}), 429

    data = request.json
    if not data:
        return jsonify({'error': 'Request body is required'}), 400

    if gas55_requested(data) and not gas55_enabled():
        return jsonify({'error': 'model_not_found'}), 404

    message = data.get('message', '').strip()
    chat_id = data.get('chat_id')
    model = _normalize_model(data.get('model', 'liquid'))
    files = data.get('files', [])

    if not message:
        return jsonify({'error': 'Message is required'}), 400

    if len(message) > 32000:
        return jsonify({'error': 'Message too long (max 32000 characters)'}), 400

    if model not in ('fast', 'pro', 'ultra'):
        return jsonify({'error': 'Invalid model. Use "fast", "pro" or "ultra".'}), 400

    # Plan + sub-limit check
    from models import User as UserModel
    user_obj = UserModel.query.get(user_id)
    if user_obj:
        can_use, reason = user_obj.can_use_model_with_sublimit(model)
        usage = user_obj.get_current_usage()
        if not can_use:
            if reason == 'model_sublimit':
                return jsonify({'error': 'model_sublimit', 'model': model, 'plan': user_obj.get_plan(), 'usage': usage}), 429
            return jsonify({'error': 'plan_required', 'model': model, 'plan': user_obj.get_plan()}), 403
        if usage['exhausted']:
            return jsonify({'error': 'usage_limit', 'usage': usage}), 429

    try:
        from models import Chat, Message

        if chat_id:
            chat = Chat.query.filter_by(id=chat_id, user_id=user_id).first()
            if not chat:
                _pid = data.get('project_id')
                if _pid:
                    from models import Project as _Proj
                    _p = _Proj.query.filter_by(id=_pid, user_id=user_id).first()
                    _pid = _p.id if _p else None
                chat = Chat(user_id=user_id, title=message[:80], project_id=_pid)
                db.session.add(chat)
                db.session.commit()
        else:
            _pid = data.get('project_id')
            if _pid:
                from models import Project as _Proj
                _p = _Proj.query.filter_by(id=_pid, user_id=user_id).first()
                _pid = _p.id if _p else None
            chat = Chat(user_id=user_id, title=message[:80], project_id=_pid)
            db.session.add(chat)
            db.session.commit()

        # Build lightweight attachment metadata for persistence
        attachments_to_save_2 = []
        for f in files:
            att = {
                'name': f.get('name', 'file'),
                'mime_type': f.get('mime_type', ''),
                'is_image': bool(f.get('is_image') or (f.get('mime_type') or '').startswith('image/')),
            }
            raw = f.get('raw_bytes', '')
            if att['is_image'] and raw:
                url = _persist_chat_image(raw, f.get('mime_type', ''), f.get('name', ''))
                if url:
                    att['url'] = url
                    f['url'] = url  # the model gets this URL to embed the photo in deliverables
                elif len(raw) < 2 * 1024 * 1024:
                    att['raw_bytes'] = raw
            attachments_to_save_2.append(att)

        user_message = Message(chat_id=chat.id, role='user', content=message)
        if attachments_to_save_2:
            user_message.attachments_data = attachments_to_save_2
        db.session.add(user_message)
        chat.updated_at = datetime.utcnow()
        db.session.commit()

        history = Message.query.filter_by(chat_id=chat.id).order_by(Message.created_at).all()
        prior_history = history[:-1] if (history and getattr(history[-1], 'role', '') == 'user') else history

        language = data.get('language', 'en')
        ai_response = ai_service.send_message(
            message=message, history=prior_history, model=model, files=files, language=language,
            variant='gas45' if str(data.get('model', '')).lower() in ('gas-4.5', 'deiza-gas-4.5') or data.get('model_variant') == 'gas45' else data.get('model_variant'),
            effort=data.get('effort') or data.get('reasoning_effort'),
            memory_context=_build_memory_context(user_obj),
        )

        ai_message = Message(
            chat_id=chat.id, role='assistant',
            content=ai_response['content'],
            artifact_data=ai_response.get('artifact'),
        )
        db.session.add(ai_message)
        # Bump chat.updated_at so the sidebar reorders this chat to the top
        chat.updated_at = datetime.utcnow()
        db.session.commit()

        tokens_used = ai_response.get('tokens_used', 0)
        logger.info(f'Chat {chat.id}: user={user_id}, model={model}, tokens={tokens_used}')

        # Record usage
        if user_obj and tokens_used > 0:
            user_obj.record_usage(tokens_used, billing_model(model, data.get('model_variant')))
            db.session.commit()

        return jsonify({
            'success': True,
            'chat_id': chat.id,
            'message': {
                'id': ai_message.id,
                'role': 'assistant',
                'content': ai_response['content'],
                'artifact': ai_response.get('artifact'),
                'created_at': ai_message.created_at.isoformat(),
            },
            'tokens_used': tokens_used,
        })

    except Exception as e:
        logger.error(f'Error sending message: {e}', exc_info=True)
        db.session.rollback()
        if getattr(e, 'reason', None) == 'output_limit':
            partial_content = getattr(e, 'partial_content', '')
            tokens_used = max(0, int(getattr(e, 'tokens_used', 0)))
            partial_id = None
            if partial_content:
                partial_message = Message(chat_id=chat.id, role='assistant', content=partial_content,
                                          artifact_data=None)
                partial_message.meta_data = {'incomplete': True, 'finish_reason': 'length'}
                db.session.add(partial_message)
                chat.updated_at = datetime.utcnow()
            if user_obj and tokens_used:
                user_obj.record_usage(tokens_used, billing_model(model, data.get('model_variant')))
            db.session.commit()
            if partial_content:
                partial_id = partial_message.id
            friendly = ('He alcanzado el límite de esta respuesta. Puedes pedir «continúa» para seguir.'
                        if language == 'es' else 'This response reached its output limit. Ask me to continue.')
            return jsonify({'error': friendly, 'code': 'output_limit', 'incomplete': True,
                            'partial_content': partial_content, 'chat_id': chat.id,
                            'message_id': partial_id, 'tokens_used': tokens_used}), 422
        return jsonify({'error': 'Failed to process message. Please try again.'}), 500


@app.route('/api/chat/history', methods=['GET'])
@login_required
def get_chat_history():
    user_id = session.get('user_id')
    from models import Chat

    from models import Message as _MsgCount
    from sqlalchemy import func as _func
    chats = Chat.query.filter_by(user_id=user_id).order_by(Chat.pinned.desc(), Chat.updated_at.desc()).limit(50).all()
    ids = [c.id for c in chats]
    counts = dict(db.session.query(_MsgCount.chat_id, _func.count(_MsgCount.id))
                  .filter(_MsgCount.chat_id.in_(ids)).group_by(_MsgCount.chat_id).all()) if ids else {}

    return jsonify({
        'chats': [{
            'id': chat.id,
            'title': chat.title,
            'project_id': chat.project_id,
            'pinned': chat.pinned,
            'mode': getattr(chat, 'mode', None) or 'chat',
            'created_at': chat.created_at.isoformat(),
            'updated_at': chat.updated_at.isoformat(),
            'message_count': counts.get(chat.id, 0),
        } for chat in chats]
    })


@app.route('/api/chat/<int:chat_id>/messages', methods=['GET'])
@login_required
def get_chat_messages(chat_id):
    user_id = session.get('user_id')
    from models import Chat, Message

    chat = Chat.query.filter_by(id=chat_id, user_id=user_id).first()
    if not chat:
        return jsonify({'error': 'Chat not found'}), 404

    messages = Message.query.filter_by(chat_id=chat_id).order_by(Message.created_at).all()

    return jsonify({
        'chat': {
            'id': chat.id,
            'title': chat.title,
            'created_at': chat.created_at.isoformat(),
            'mode': getattr(chat, 'mode', None) or 'chat',
        },
        'messages': [{
            'id': msg.id,
            'role': msg.role,
            'content': msg.content,
            'artifact': msg.artifact_data,
            'attachments': msg.attachments_data,
            'meta': msg.meta_data,
            'created_at': msg.created_at.isoformat(),
        } for msg in messages]
    })


@app.route('/api/chat/<int:chat_id>/title', methods=['POST'])
@login_required
def generate_chat_title(chat_id):
    """Generate a short AI title for a chat based on its first message."""
    from models import Chat, Message as DBMessage
    user_id = session.get('user_id')
    data = request.json or {}
    language = data.get('language', 'es')

    chat = Chat.query.filter_by(id=chat_id, user_id=user_id).first()
    if not chat:
        return jsonify({'error': 'Chat not found'}), 404

    first_msg = DBMessage.query.filter_by(chat_id=chat_id, role='user').order_by(DBMessage.created_at).first()
    if not first_msg:
        return jsonify({'title': chat.title}), 200

    current_title = chat.title
    try:
        from ai_service import LANGUAGE_NAMES
        prompt = (
            f'Generate a short, descriptive title (max 5 words, no quotes) for a conversation that starts with: "{first_msg.content[:200]}". '
            f'Reply with ONLY the title, nothing else. Language: {LANGUAGE_NAMES.get(language, "English")}.'
        )
        result = ai_service.send_message(prompt, model='fast', language=language)
        title = result['content'].strip().strip('"\'').strip()[:60]
        if title:
            chat.title = title
            db.session.commit()
        return jsonify({'title': chat.title})
    except Exception as e:
        # The chat can be deleted while its title is generated: roll back and answer with what we had.
        db.session.rollback()
        logger.warning(f'Title generation error: {e}')
        return jsonify({'title': current_title}), 200


@app.route('/api/chat/<int:chat_id>', methods=['DELETE', 'PATCH'])
@login_required
def manage_chat(chat_id):
    user_id = session.get('user_id')
    from models import Chat

    chat = Chat.query.filter_by(id=chat_id, user_id=user_id).first()
    if not chat:
        return jsonify({'error': 'Chat not found'}), 404

    if request.method == 'DELETE':
        try:
            db.session.delete(chat)
            db.session.commit()
            if _redis_client:
                try:
                    _redis_client.delete(f'{_GEN_PREFIX}{chat_id}')
                except Exception:
                    pass
            return jsonify({'success': True})
        except Exception as e:
            logger.error(f'Error deleting chat {chat_id}: {e}')
            db.session.rollback()
            return jsonify({'error': 'Failed to delete chat'}), 500

    if request.method == 'PATCH':
        data = request.json or {}
        if 'pinned' in data:
            try:
                chat.pinned = bool(data.get('pinned'))
                db.session.commit()
                return jsonify({'success': True, 'pinned': chat.pinned})
            except Exception as e:
                logger.error(f'Error pinning chat {chat_id}: {e}')
                db.session.rollback()
                return jsonify({'error': 'Failed to pin chat'}), 500
        new_title = data.get('title', '').strip()
        if not new_title:
            return jsonify({'error': 'Title is required'}), 400
        if len(new_title) > 200:
            return jsonify({'error': 'Title too long'}), 400
        try:
            chat.title = new_title
            db.session.commit()
            return jsonify({'success': True, 'title': chat.title})
        except Exception as e:
            logger.error(f'Error renaming chat {chat_id}: {e}')
            db.session.rollback()
            return jsonify({'error': 'Failed to rename chat'}), 500


ALLOWED_EXTENSIONS = {
    '.pdf', '.txt', '.md', '.py', '.js', '.jsx', '.ts', '.tsx',
    '.css', '.html', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.heic',
    '.json', '.yaml', '.yml', '.toml', '.sql', '.env', '.csv', '.xml',
    '.sh', '.bash', '.zsh', '.ps1', '.bat', '.cmd',
    '.c', '.cpp', '.h', '.hpp', '.rs', '.go', '.java', '.php', '.rb', '.swift', '.kt', '.lua',
    '.ini', '.conf', '.log', '.rtf', '.tex',
    '.zip', '.tar', '.gz', '.tgz',
}
ALLOWED_EXACT_NAMES = {
    'dockerfile', 'makefile', '.env', '.gitignore', '.dockerignore',
    'gemfile', 'procfile', 'license', 'readme', 'cmakelists.txt',
}
ALLOWED_MIMETYPES = {
    'application/pdf', 'text/plain', 'text/markdown', 'text/html', 'text/css',
    'application/json', 'image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/svg+xml',
    'application/javascript', 'text/javascript', 'application/zip', 'application/x-zip-compressed',
    'application/x-tar', 'application/gzip', 'application/x-sh', 'text/x-shellscript',
}


@app.route('/api/upload', methods=['POST'])
@login_required
def upload_file():
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400

    file = request.files['file']
    if not file.filename:
        return jsonify({'error': 'No file selected'}), 400

    file.stream.seek(0, os.SEEK_END)
    file_size = file.stream.tell()
    file.stream.seek(0)
    if file_size > MAX_UPLOAD_BYTES:
        return jsonify({'error': 'too_large'}), 413

    filename_lower = file.filename.lower()
    basename_lower = os.path.basename(filename_lower)
    ext = os.path.splitext(filename_lower)[1]

    # Validate extension or exact filename (e.g. Dockerfile, Makefile, .env)
    if ext not in ALLOWED_EXTENSIONS and basename_lower not in ALLOWED_EXACT_NAMES and not basename_lower.startswith('.env'):
        return jsonify({'error': f'File type {ext or basename_lower} not supported'}), 400

    try:
        file_content = ai_service.process_file(file)
        # Detect if it's an image payload (JSON with __image__ key)
        try:
            import json as _json
            parsed = json.loads(file_content)
            if parsed.get('__image__'):
                return jsonify({
                    'success': True,
                    'filename': file.filename,
                    'content': '',
                    'mime_type': parsed['mime_type'],
                    'raw_bytes': parsed['raw_bytes'],
                    'is_image': True,
                })
        except (ValueError, AttributeError):
            pass
        return jsonify({
            'success': True,
            'filename': file.filename,
            'content': file_content,
        })
    except Exception as e:
        logger.error(f'Error uploading file: {e}', exc_info=True)
        return jsonify({'error': 'Failed to process file'}), 500


@app.route('/api/stripe/checkout', methods=['POST'])
@login_required
def stripe_checkout():
    """plans v4: Stripe Checkout for a subscription (personal monthly/yearly, team per person)."""
    from stripe_service import PAID_PLANS
    user_id = session.get('user_id')
    data = request.get_json() or {}
    plan_key = data.get('plan_key', '')

    if plan_key not in PAID_PLANS:
        return jsonify({'error': 'Invalid plan'}), 400

    from models import User as UserModel
    user_obj = UserModel.query.get(user_id)
    if not user_obj:
        return jsonify({'error': 'User not found'}), 404

    # Digital service that starts at once: the express waiver of the 14-day withdrawal
    # right must be on record before money changes hands (art. 103.m TRLGDCU).
    _blocked = require_withdrawal_waiver(user_id, plan_key, gift=False)
    if _blocked:
        return _blocked

    _up = user_obj.plan
    if (_up and _up.stripe_subscription_id and not _up.team_id and user_obj.get_plan() in ('friend', 'signet', 'ultra')
            and plan_key in ('friend', 'signet', 'ultra')):
        try:
            from stripe_service import create_portal_session, price_for
            kind = 'yearly' if data.get('interval') == 'yearly' else 'monthly'
            url = create_portal_session(_up.stripe_customer_id, price_for(plan_key, kind).id, _up.stripe_subscription_id)
            return jsonify({'url': url, 'change': True})
        except Exception as e:
            logger.error(f'Stripe plan change error: {e}', exc_info=True)
            return jsonify({'error': 'Could not change plan'}), 500
    try:
        from stripe_service import create_checkout_session
        url = create_checkout_session(
            user_obj.email, plan_key, user_obj.id,
            interval=('yearly' if data.get('interval') == 'yearly' else 'monthly'),
            seats=data.get('seats'),
            customer_id=(user_obj.plan.stripe_customer_id if user_obj.plan else None),
            team_name=(data.get('team_name') or '').strip()[:60] or None)
        return jsonify({'url': url})
    except Exception as e:
        logger.error(f'Stripe checkout error: {e}', exc_info=True)
        return jsonify({'error': 'Could not create checkout session'}), 500


@app.route('/api/gifts/checkout', methods=['POST'])
@login_required
def gift_checkout():
    """Create Stripe checkout for a gift subscription."""
    from flask import send_from_directory, session as flask_session
    user_id = flask_session.get('user_id')
    data = request.json or {}
    plan_key = data.get('plan_key', '')
    if plan_key not in ('friend', 'signet', 'ultra'):
        return jsonify({'error': 'Invalid plan'}), 400
    _blocked = require_withdrawal_waiver(user_id, plan_key, gift=True)
    if _blocked:
        return _blocked
    try:
        from models import User as UserModel
        user_obj = UserModel.query.get(user_id)
        from stripe_service import create_gift_checkout_session
        url = create_gift_checkout_session(user_obj.email, plan_key, user_id)
        return jsonify({'url': url})
    except Exception as e:
        logger.error(f'Gift checkout error: {e}', exc_info=True)
        return jsonify({'error': 'Could not create gift checkout'}), 500


@app.route('/api/gifts/check/<code>', methods=['GET'])
def gift_check(code):
    """Check if a gift code is valid and available (no auth required)."""
    from models import GiftCode
    gc = GiftCode.query.filter_by(code=code.upper()).first()
    if not gc:
        return jsonify({'valid': False, 'error': 'CÃ³digo no encontrado'}), 404
    if gc.status != 'available':
        return jsonify({'valid': False, 'error': 'Este cÃ³digo ya ha sido canjeado'}), 410
    return jsonify({'valid': True, 'plan': gc.plan_key, 'code': gc.code})


@app.route('/api/gifts/redeem', methods=['POST'])
@login_required
def gift_redeem():
    """Redeem a gift code â activates the plan for the current user."""
    from flask import send_from_directory, session as flask_session
    from datetime import datetime, timedelta
    user_id = flask_session.get('user_id')
    data = request.json or {}
    code = (data.get('code', '') or '').upper().strip()
    if not code:
        return jsonify({'error': 'CÃ³digo requerido'}), 400
    from models import GiftCode, User as UserModel, UserPlan
    gc = GiftCode.query.filter_by(code=code).with_for_update().first()
    if not gc:
        return jsonify({'error': 'CÃ³digo no encontrado'}), 404
    if gc.status != 'available':
        return jsonify({'error': 'Este cÃ³digo ya ha sido canjeado'}), 410
    user_obj = UserModel.query.get(user_id)
    if not user_obj:
        return jsonify({'error': 'Usuario no encontrado'}), 404
    from stripe_service import PLAN_DURATION_DAYS
    expires = datetime.utcnow() + timedelta(days=PLAN_DURATION_DAYS)
    if user_obj.plan:
        user_obj.plan.plan_key = gc.plan_key
        user_obj.plan.expires_at = expires
        user_obj.plan.activated_at = datetime.utcnow()
    else:
        new_plan = UserPlan(user_id=user_id, plan_key=gc.plan_key, expires_at=expires)
        db.session.add(new_plan)
    gc.status = 'redeemed'
    gc.redeemed_by_user_id = user_id
    gc.redeemed_at = datetime.utcnow()
    db.session.commit()
    logger.info(f'Gift code {code} redeemed by user {user_id} for plan {gc.plan_key}')
    return jsonify({'success': True, 'plan': gc.plan_key})


@app.route('/api/admin/gifts/generate', methods=['POST'])
def admin_gift_generate():
    """Admin endpoint to generate gift codes (requires admin secret header)."""
    from models import GiftCode
    import secrets, string
    if not _admin_ok():
        return jsonify({'error': 'Unauthorized'}), 401
    data = request.json or {}
    plan_key = data.get('plan_key', 'friend')
    count = min(int(data.get('count', 1)), 100)
    if plan_key not in ('friend', 'signet', 'ultra'):
        return jsonify({'error': 'Invalid plan'}), 400

    def gen_code():
        chars = string.ascii_uppercase + string.digits
        part = lambda n: ''.join(secrets.choice(chars) for _ in range(n))
        return f'DEIZA-{part(4)}-{part(4)}'

    codes = []
    for _ in range(count):
        code = gen_code()
        while GiftCode.query.filter_by(code=code).first():
            code = gen_code()
        gc = GiftCode(code=code, plan_key=plan_key, is_admin_issued=True)
        db.session.add(gc)
        codes.append(code)
    db.session.commit()
    return jsonify({'codes': codes, 'plan': plan_key, 'count': len(codes)})




@app.route('/api/gifts/by-session/<session_id>', methods=['GET'])
def gift_by_session(session_id):
    from models import GiftCode
    gc = GiftCode.query.filter_by(stripe_session_id=session_id).first()
    if not gc:
        return jsonify({'found': False}), 404
    frontend_url = os.getenv('FRONTEND_URL', 'https://deiza.org')
    return jsonify({
        'found': True,
        'code': gc.code,
        'plan': gc.plan_key,
        'redeem_url': frontend_url + '/redeem/' + gc.code,
        'status': gc.status,
    })


@app.route('/api/stripe/webhook', methods=['POST'])
def stripe_webhook():
    """Handle Stripe webhook events (one-time payment completed)."""
    payload = request.get_data()
    sig_header = request.headers.get('Stripe-Signature', '')

    try:
        from stripe_service import handle_webhook
        event = handle_webhook(payload, sig_header)
    except Exception as e:
        logger.error(f'Stripe webhook verification failed: {e}')
        return jsonify({'error': 'Invalid signature'}), 400

    event_type = event['type']
    logger.info(f'Stripe webhook: {event_type}')

    if event_type == 'checkout.session.completed' and event['data']['object'].get('mode') == 'subscription':
        try:
            _subscription_checkout_once(event['data']['object'])
        except Exception as _se:
            logger.error(f'Subscription checkout handling failed: {_se}', exc_info=True)
            return jsonify({'error': 'retry'}), 500
    elif event_type in ('invoice.paid', 'invoice.payment_succeeded'):
        try:
            _subscription_invoice_paid(event['data']['object'])
        except Exception as _se:
            logger.error(f'Invoice handling failed: {_se}', exc_info=True)
            return jsonify({'error': 'retry'}), 500
    elif event_type in ('customer.subscription.updated', 'customer.subscription.deleted'):
        try:
            _subscription_changed(event['data']['object'], deleted=event_type.endswith('deleted'))
        except Exception as _se:
            logger.error(f'Subscription update handling failed: {_se}', exc_info=True)
            return jsonify({'error': 'retry'}), 500
    elif event_type == 'checkout.session.completed':
        cs = event['data']['object']
        # Only handle paid sessions (payment_status = paid)
        if cs.get('payment_status') == 'paid':
            user_id = cs.get('metadata', {}).get('user_id')
            plan_key = cs.get('metadata', {}).get('plan_key')
            duration_days = int(cs.get('metadata', {}).get('duration_days', '30'))
            customer_id = cs.get('customer')
            customer_email = cs.get('customer_email', '')
            is_gift = cs.get('metadata', {}).get('is_gift') == 'true'

            # SAFETY: cross-verify plan_key against actual Stripe price_id charged
            # This prevents any metadata tampering or mismatch activating wrong plan
            try:
                from stripe_service import PRICE_TO_PLAN
                import stripe as _stripe
                _stripe.api_key = os.environ.get('STRIPE_SECRET_KEY', '')
                li = _stripe.checkout.Session.list_line_items(cs['id'], limit=1)
                line_items = li.get('data', [])
                if line_items:
                    charged_price_id = line_items[0].get('price', {}).get('id', '')
                    expected_plan = PRICE_TO_PLAN.get(charged_price_id, '')
                    if expected_plan and expected_plan != plan_key:
                        logger.error(
                            'PLAN MISMATCH: metadata=%s charged=%s expected=%s. Correcting.',
                            plan_key, charged_price_id, expected_plan
                        )
                        plan_key = expected_plan
            except Exception as _ve:
                logger.warning('Could not verify plan vs price_id: %s', _ve)
            if is_gift and plan_key:
                # Generate a gift code instead of upgrading buyer's plan
                import secrets as _secrets, string as _string
                from models import GiftCode
                def _gen_code():
                    chars = _string.ascii_uppercase + _string.digits
                    part = lambda n: ''.join(_secrets.choice(chars) for _ in range(n))
                    return f'DEIZA-{part(4)}-{part(4)}'
                code = _gen_code()
                while GiftCode.query.filter_by(code=code).first():
                    code = _gen_code()
                gc = GiftCode(
                    code=code, plan_key=plan_key, status='available',
                    purchased_by_email=customer_email,
                    stripe_session_id=cs.get('id')
                )
                db.session.add(gc)
                db.session.commit()
                logger.info(f'Gift code {code} created for plan {plan_key}, purchased by {customer_email}')
                # Send gift code email to buyer
                if customer_email:
                    try:
                        _send_gift_email(customer_email, code, plan_key)
                        logger.info(f'Gift email sent to {customer_email} with code {code}')
                    except Exception as mail_err:
                        logger.error(f'Failed to send gift email: {mail_err}')
            elif user_id and plan_key:
                _activate_one_time_plan(int(user_id), plan_key, duration_days, customer_id)

    return jsonify({'received': True})




def _send_gift_email(to_email, code, plan_key):
    import requests as req_lib
    api_key = os.getenv("RESEND_API_KEY", "")
    from_email = os.getenv("RESEND_FROM", "noreply@deiza.org")
    frontend_url = os.getenv("FRONTEND_URL", "https://deiza.org")
    if not api_key:
        raise ValueError("RESEND_API_KEY not configured")
    plan_names = {"friend": "Friend", "signet": "Signet", "ultra": "Ultra"}
    plan_name = plan_names.get(plan_key, plan_key.capitalize())
    redeem_url = f"{frontend_url}/redeem/{code}"
    html = (
        "<!DOCTYPE html><html lang=es><head><meta charset=UTF-8></head>"
        "<body style=margin:0;padding:0;background:#F7F4F0;font-family:Georgia,serif>"
        "<table width=100% cellpadding=0 cellspacing=0 style=background:#F7F4F0;padding:40px_0>"
        "<tr><td align=center>"
        "<table width=480 cellpadding=0 cellspacing=0 style=background:#FDFBF7;border-radius:16px;border:1px_solid_#E8E4DE;overflow:hidden>"
        "<tr><td style=background:#8C2F39;padding:28px_40px;text-align:center>"
        "<span style=font-family:Georgia,serif;font-size:28px;color:#FDFBF7>Deiza</span></td></tr>"
        "<tr><td style=padding:40px_40px_32px>"
        "<p style=margin:0_0_8px;font-size:18px;color:#1a1a18;font-weight:bold>Tu regalo esta listo</p>"
        f"<p style=margin:0_0_24px;color:#5a5a55;font-size:15px;line-height:1.6>Has comprado Plan {plan_name}. Aqui tienes el codigo para regalar.</p>"
        "<div style=background:#fff;border:1.5px_solid_#E8E4DE;border-radius:14px;padding:24px;text-align:center;margin-bottom:24px>"
        "<p style=margin:0_0_8px;font-size:12px;color:#aaa;letter-spacing:2px;text-transform:uppercase>Codigo de regalo</p>"
        f"<span style=font-size:28px;letter-spacing:6px;font-weight:bold;color:#8C2F39;font-family:Georgia,serif>{code}</span>"
        "</div>"
        f"<div style=text-align:center;margin-bottom:28px><a href={redeem_url} style=display:inline-block;background:#1a1a18;color:#FDFBF7;text-decoration:none;padding:14px_32px;border-radius:50px;font-size:15px;font-weight:bold>Canjear regalo</a></div>"
        f"<p style=margin:0;color:#aaa;font-size:11px;word-break:break-all>{redeem_url}</p>"
        "</td></tr>"
        "<tr><td style=padding:20px_40px;border-top:1px_solid_#E8E4DE;text-align:center>"
        "<p style=margin:0;color:#bbb;font-size:11px>2026 Deiza - deiza.org</p>"
        "</td></tr></table></td></tr></table></body></html>"
    )
    html = html.replace("_", " ")
    resp = req_lib.post(
        "https://api.resend.com/emails",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "from": f"Deiza <{from_email}>",
            "to": [to_email.strip().lower()],
            "subject": f"Tu regalo Deiza {plan_name} - codigo {code}",
            "html": html,
        },
        timeout=30,
    )
    if resp.status_code >= 400:
        raise Exception(f"Resend error {resp.status_code}: {resp.text[:200]}")
    logger.info(f"Gift email sent, resend_id={resp.json().get(chr(105)+chr(100))}")

# ── plans v4: subscriptions and teams ─────────────────────────────────────────────────────────
SUBSCRIPTION_GRACE = timedelta(days=2)   # the renewal invoice can take a little while to be paid


def _set_user_plan(user_id, plan_key, expires_at, customer_id=None, subscription_id=None, team_id=None):
    from models import User as UserModel, UserPlan
    u = UserModel.query.get(int(user_id))
    if not u:
        return None
    up = u.plan
    if not up:
        up = UserPlan(user_id=u.id, plan_key=plan_key)
        db.session.add(up)
    up.plan_key = plan_key
    up.expires_at = expires_at
    up.activated_at = up.activated_at or datetime.utcnow()
    if customer_id:
        up.stripe_customer_id = customer_id
    if subscription_id is not None:
        up.stripe_subscription_id = subscription_id
    up.team_id = team_id
    return up


def _new_invite_code():
    import secrets as _secrets
    return _secrets.token_urlsafe(12)


def _sync_team_members(team):
    """Every member of a team has the team's plan until the team's paid period ends."""
    from models import UserPlan
    for up in UserPlan.query.filter_by(team_id=team.id).all():
        up.plan_key = team.plan_key
        up.expires_at = team.expires_at


def _subscription_checkout_once(cs):
    """instant activation v1: the webhook and the page's confirmation may arrive together. One Redis lock per
    subscription keeps them from creating two teams; the second one finds the work done."""
    key = f"deiza:subcheckout:{cs.get('subscription') or cs.get('id')}"
    locked = False
    try:
        if _redis_client is not None:
            for _ in range(50):
                if _redis_client.set(key, '1', nx=True, ex=30):
                    locked = True
                    break
                time.sleep(0.2)
    except Exception:
        locked = False
    try:
        _subscription_checkout_done(cs)
    finally:
        if locked:
            try:
                _redis_client.delete(key)
            except Exception:
                pass


@app.route('/api/stripe/checkout/confirm', methods=['POST'])
@login_required
def stripe_checkout_confirm():
    """instant activation v1: on return from Stripe the page confirms its Checkout session, so the plan is
    active at once even when the webhook is late. Only a paid session of this same user is applied."""
    user_id = session.get('user_id')
    sid = str((request.get_json(silent=True) or {}).get('session_id') or '').strip()
    if not sid.startswith('cs_') or len(sid) > 200:
        return jsonify({'error': 'Invalid session'}), 400
    try:
        from stripe_service import retrieve_checkout_session
        cs = retrieve_checkout_session(sid)
    except Exception as e:
        logger.warning(f'Checkout confirm: cannot read {sid[:24]}: {e}')
        return jsonify({'active': False, 'pending': True})
    owner = str((cs.get('metadata') or {}).get('user_id') or cs.get('client_reference_id') or '')
    if owner != str(user_id):
        return jsonify({'error': 'Not your session'}), 403
    if cs.get('mode') != 'subscription' or cs.get('status') != 'complete' or \
            cs.get('payment_status') not in ('paid', 'no_payment_required'):
        return jsonify({'active': False, 'pending': True})
    try:
        _subscription_checkout_once(cs)
    except Exception as e:
        db.session.rollback()
        logger.error(f'Checkout confirm failed for {sid[:24]}: {e}', exc_info=True)
        return jsonify({'active': False, 'pending': True})
    from models import User as _UC
    _u = _UC.query.get(user_id)
    logger.info(f'Checkout confirmed on return: user={user_id} plan={_u.get_plan() if _u else None}')
    return jsonify({'active': True, 'plan': _u.get_plan() if _u else None})


def _subscription_checkout_done(cs):
    from stripe_service import retrieve_subscription, subscription_period_end, subscription_plan, TEAM_PLANS
    from models import Team
    sub = retrieve_subscription(cs.get('subscription'))
    meta = sub.get('metadata') or cs.get('metadata') or {}
    user_id = meta.get('user_id') or cs.get('client_reference_id')
    plan_key, seats = subscription_plan(sub)
    if not (user_id and plan_key):
        logger.warning('Subscription checkout without user/plan: %s', cs.get('id'))
        return
    end = datetime.utcfromtimestamp(subscription_period_end(sub) or time.time() + 31 * 86400) + SUBSCRIPTION_GRACE
    customer = cs.get('customer')
    from models import UserPlan as _UPold
    _old = _UPold.query.filter_by(user_id=int(user_id)).first()
    if _old and _old.stripe_subscription_id and _old.stripe_subscription_id != sub['id'] and not _old.team_id:
        from stripe_service import cancel_at_period_end
        cancel_at_period_end(_old.stripe_subscription_id)
    if plan_key in TEAM_PLANS:
        team = Team.query.filter_by(stripe_subscription_id=sub['id']).first()
        if not team:
            team = Team(owner_id=int(user_id), plan_key=plan_key, seats=seats, invite_code=_new_invite_code(),
                        name=(meta.get('team_name') or 'Mi equipo')[:80],
                        stripe_customer_id=customer, stripe_subscription_id=sub['id'])
            db.session.add(team)
            db.session.flush()
        team.plan_key, team.seats, team.expires_at = plan_key, seats, end
        _set_user_plan(user_id, plan_key, end, customer, sub['id'], team.id)
        _sync_team_members(team)
    else:
        _set_user_plan(user_id, plan_key, end, customer, sub['id'], None)
    db.session.commit()
    logger.info(f'Subscription {sub["id"]}: user {user_id} plan={plan_key} seats={seats} until {end.date()}')


def _subscription_invoice_paid(inv):
    sub_id = inv.get('subscription') or ((inv.get('parent') or {}).get('subscription_details') or {}).get('subscription')
    if not sub_id:
        return
    from stripe_service import retrieve_subscription
    _subscription_changed(retrieve_subscription(sub_id), deleted=False)


def _subscription_changed(sub, deleted=False):
    """Renewal, plan or seat change, cancellation. The plan lasts until the end of the paid period."""
    from stripe_service import subscription_period_end, subscription_plan, TEAM_PLANS
    from models import Team, UserPlan
    plan_key, seats = subscription_plan(sub)
    status = sub.get('status')
    end_ts = subscription_period_end(sub)
    if deleted or status in ('canceled', 'incomplete_expired', 'unpaid'):
        end = datetime.utcnow()
    elif status in ('active', 'trialing', 'past_due') and end_ts:
        end = datetime.utcfromtimestamp(end_ts) + SUBSCRIPTION_GRACE
    else:
        return
    team = Team.query.filter_by(stripe_subscription_id=sub['id']).first()
    if team:
        if plan_key in TEAM_PLANS:
            team.plan_key = plan_key
        team.seats, team.expires_at = seats, end
        _sync_team_members(team)
        if deleted:
            for up in UserPlan.query.filter_by(team_id=team.id).all():
                up.plan_key, up.expires_at = 'free', None
        db.session.commit()
        return
    up = UserPlan.query.filter_by(stripe_subscription_id=sub['id']).first()
    if not up:
        user_id = (sub.get('metadata') or {}).get('user_id')
        if not user_id or deleted:
            return
        _cur = UserPlan.query.filter_by(user_id=int(user_id)).first()
        if _cur and _cur.stripe_subscription_id and _cur.plan_key != 'free':
            return   # an older subscription the user replaced: it no longer drives the plan
        up = _set_user_plan(user_id, plan_key, end, sub.get('customer'), sub['id'], None)
        if not up:
            return
    if deleted or end <= datetime.utcnow():
        up.plan_key, up.expires_at = 'free', None
    else:
        up.plan_key, up.expires_at = plan_key or up.plan_key, end
    db.session.commit()


def _warm_stripe_prices():
    try:
        from stripe_service import _prices
        _prices()
    except Exception as _we:
        logger.warning(f'Stripe price warm-up failed: {_we}')


threading.Thread(target=_warm_stripe_prices, daemon=True).start()


@app.route('/api/trial/start', methods=['POST'])
@login_required
def trial_start():
    """plans v4.1: one free week of the trial plan per account, no card. Back to Free when it ends."""
    from models import User as UserModel, UserPlan, PLANS
    user_obj = UserModel.query.get(session.get('user_id'))
    if not user_obj:
        return jsonify({'error': 'User not found'}), 404
    if user_obj.get_plan() != 'free':
        return jsonify({'error': 'not_free', 'plan': user_obj.get_plan()}), 409
    up = user_obj.plan
    if up and up.trial_used_at:
        return jsonify({'error': 'trial_used'}), 409
    now = datetime.utcnow()
    if not up:
        up = UserPlan(user_id=user_obj.id, plan_key='free')
        db.session.add(up)
    up.plan_key = 'prueba'
    up.activated_at = now
    up.expires_at = now + timedelta(days=PLANS['prueba']['trial_days'])
    up.trial_used_at = now
    up.team_id = None
    db.session.commit()
    logger.info(f'Trial week started: user {user_obj.id} until {up.expires_at.date()}')
    return jsonify({'success': True, 'plan': 'prueba', 'expires_at': up.expires_at.isoformat() + 'Z'})


@app.route('/api/stripe/portal', methods=['POST'])
@login_required
def stripe_portal():
    """Billing portal: cancel the renewal, change the card, download invoices."""
    from models import User as UserModel, Team
    user_obj = UserModel.query.get(session.get('user_id'))
    customer = user_obj.plan.stripe_customer_id if (user_obj and user_obj.plan) else None
    if not customer:
        team = Team.query.filter_by(owner_id=user_obj.id).order_by(Team.id.desc()).first() if user_obj else None
        customer = team.stripe_customer_id if team else None
    if not customer:
        return jsonify({'error': 'no_billing'}), 404
    try:
        from stripe_service import create_portal_session
        return jsonify({'url': create_portal_session(customer)})
    except Exception as e:
        logger.error(f'Stripe portal error: {e}', exc_info=True)
        return jsonify({'error': 'Could not open billing portal'}), 500


def _my_team(user_obj):
    from models import Team
    if user_obj.plan and user_obj.plan.team_id:
        t = Team.query.get(user_obj.plan.team_id)
        if t:
            return t
    return Team.query.filter_by(owner_id=user_obj.id).order_by(Team.id.desc()).first()


@app.route('/api/team', methods=['GET', 'PATCH'])
@login_required
def team_info():
    from models import User as UserModel
    user_obj = UserModel.query.get(session.get('user_id'))
    team = _my_team(user_obj) if user_obj else None
    if not team:
        return jsonify({'team': None})
    owner = team.owner_id == user_obj.id
    if request.method == 'PATCH':
        if not owner:
            return jsonify({'error': 'forbidden'}), 403
        name = ((request.get_json(silent=True) or {}).get('name') or '').strip()[:80]
        if name:
            team.name = name
            db.session.commit()
    d = team.to_dict(with_members=True)
    if not owner:
        d.pop('invite_code', None)
        d['members'] = [{'name': m['name'], 'owner': m['owner'], 'id': m['id']} for m in d['members']]
    d['is_owner'] = owner
    d['invite_url'] = f"{os.getenv('FRONTEND_URL', 'https://deiza.org')}/join/{team.invite_code}" if owner else None
    return jsonify({'team': d})


@app.route('/api/team/invite/<code>', methods=['GET'])
def team_invite_check(code):
    from models import Team, User as UserModel
    team = Team.query.filter_by(invite_code=(code or '')[:32]).first()
    if not team or not team.expires_at or team.expires_at < datetime.utcnow():
        return jsonify({'valid': False}), 404
    owner = UserModel.query.get(team.owner_id)
    used = len(team.members())
    return jsonify({'valid': True, 'name': team.name, 'plan': team.plan_key,
                    'owner': (owner.name or 'Deiza') if owner else 'Deiza', 'full': used >= team.seats})


@app.route('/api/team/join', methods=['POST'])
@login_required
def team_join():
    from models import Team, User as UserModel
    code = ((request.get_json(silent=True) or {}).get('code') or '')[:32]
    team = Team.query.filter_by(invite_code=code).first()
    if not team or not team.expires_at or team.expires_at < datetime.utcnow():
        return jsonify({'error': 'invalid_invite'}), 404
    user_obj = UserModel.query.get(session.get('user_id'))
    if user_obj.plan and user_obj.plan.team_id == team.id:
        return jsonify({'success': True, 'plan': team.plan_key, 'already': True})
    if len(team.members()) >= team.seats:
        return jsonify({'error': 'team_full'}), 409
    cur = user_obj.get_plan()
    if cur != 'free' and user_obj.plan and user_obj.plan.stripe_subscription_id and not user_obj.plan.team_id:
        return jsonify({'error': 'has_subscription', 'plan': cur}), 409
    _set_user_plan(user_obj.id, team.plan_key, team.expires_at, None, None, team.id)
    db.session.commit()
    return jsonify({'success': True, 'plan': team.plan_key, 'team': team.name})


@app.route('/api/team/members/<int:member_id>', methods=['DELETE'])
@login_required
def team_remove_member(member_id):
    from models import UserPlan, User as UserModel
    user_obj = UserModel.query.get(session.get('user_id'))
    team = _my_team(user_obj)
    if not team:
        return jsonify({'error': 'no_team'}), 404
    if team.owner_id != user_obj.id and member_id != user_obj.id:
        return jsonify({'error': 'forbidden'}), 403
    if member_id == team.owner_id:
        return jsonify({'error': 'owner_cannot_leave'}), 400
    up = UserPlan.query.filter_by(user_id=member_id, team_id=team.id).first()
    if up:
        up.plan_key, up.expires_at, up.team_id = 'free', None, None
        db.session.commit()
    return jsonify({'success': True})


@app.route('/api/team/invite/rotate', methods=['POST'])
@login_required
def team_rotate_invite():
    from models import User as UserModel
    user_obj = UserModel.query.get(session.get('user_id'))
    team = _my_team(user_obj)
    if not team or team.owner_id != user_obj.id:
        return jsonify({'error': 'forbidden'}), 403
    team.invite_code = _new_invite_code()
    db.session.commit()
    return jsonify({'invite_url': f"{os.getenv('FRONTEND_URL', 'https://deiza.org')}/join/{team.invite_code}"})


def _activate_one_time_plan(user_id: int, plan_key: str, duration_days: int = 30, customer_id: str = None):
    """Activate a paid plan for a user for duration_days after a one-time payment."""
    from models import User as UserModel, UserPlan
    from datetime import datetime, timedelta

    user_obj = UserModel.query.get(user_id)
    if not user_obj:
        logger.warning(f'Stripe webhook: user {user_id} not found')
        return

    expires_at = datetime.utcnow() + timedelta(days=duration_days)

    if user_obj.plan:
        user_obj.plan.plan_key = plan_key
        user_obj.plan.activated_at = datetime.utcnow()
        user_obj.plan.expires_at = expires_at
        if customer_id:
            user_obj.plan.stripe_customer_id = customer_id
    else:
        new_plan = UserPlan(
            user_id=user_obj.id,
            plan_key=plan_key,
            stripe_customer_id=customer_id,
            activated_at=datetime.utcnow(),
            expires_at=expires_at,
        )
        db.session.add(new_plan)

    db.session.commit()
    logger.info(f'User {user_id} activated plan={plan_key} until {expires_at.date()}')


@app.route('/api/transcribe', methods=['POST'])
@login_required
def transcribe_audio():
    """Speech-to-text through the speech service (automatic language detection).
    Accepts audio/webm, audio/mp4, audio/ogg, audio/wav from MediaRecorder."""
    if 'audio' not in request.files:
        return jsonify({'error': 'No audio file provided'}), 400
    user_id = session.get('user_id')
    # live dictation v2: dictation has its own bucket (live previews every ~1.3 s must not eat the chat's)
    if not check_rate_limit(f'tx:{user_id}', 150):
        return jsonify({'error': 'Too many requests'}), 429

    audio_file = request.files['audio']
    language = (request.form.get('language') or 'es')[:5]

    filename = audio_file.filename or 'recording.webm'
    ext = os.path.splitext(filename)[1].lower().lstrip('.')
    ext_to_mime = {'webm': 'audio/webm', 'mp4': 'audio/mp4', 'm4a': 'audio/mp4', 'aac': 'audio/aac',
                   'ogg': 'audio/ogg', 'wav': 'audio/wav', 'mp3': 'audio/mpeg', 'flac': 'audio/flac'}
    mime_type = ext_to_mime.get(ext, audio_file.mimetype or 'audio/webm')
    if ';' in mime_type:
        mime_type = mime_type.split(';')[0].strip()

    audio_bytes = audio_file.read()
    if len(audio_bytes) > 25 * 1024 * 1024:
        return jsonify({'error': 'Audio file too large (max 25MB)'}), 400
    if len(audio_bytes) < 100:
        return jsonify({'error': 'Audio too short or empty'}), 400

    try:
        duration_ms = int(float(request.form.get('duration_ms') or 0))
    except (TypeError, ValueError):
        duration_ms = 0
    partial = (request.form.get('segment') or '') == '1'
    context = (request.form.get('context') or '')[-400:]

    t0 = time.time()
    try:
        out = get_speech_service().transcribe(audio_bytes, mime_type=mime_type, language=language,
                                              duration_ms=duration_ms, context=context, partial=partial)
        logger.info(f'Transcribe user={user_id} engine={out.get("engine")} lang={out.get("language")} '
                    f'bytes={len(audio_bytes)} audio={duration_ms / 1000:.1f}s seg={int(partial)} '
                    f'chars={len(out.get("transcript", ""))} {time.time() - t0:.1f}s')
        return jsonify({'success': True, 'transcript': out.get('transcript', ''),
                        'language': out.get('language'), 'engine': out.get('engine')})
    except Exception as e:
        logger.error(f'Transcription error (speech service): {e}', exc_info=True)
        # Last resort: direct transcription in ai_service
        try:
            transcript = ai_service.transcribe_audio(audio_bytes, mime_type=mime_type, language=language)
            return jsonify({'success': True, 'transcript': transcript, 'engine': 'legacy'})
        except Exception as e2:
            logger.error(f'Transcription error (legacy): {e2}')
            return jsonify({'error': 'Transcription failed', 'detail': str(e)}), 500


# Daily TTS character budget per plan (chars/day).
TTS_DAILY_CHARS = {'free': 40_000, 'friend': 200_000, 'signet': 800_000, 'ultra': 3_000_000,
                   'team': 800_000, 'company': 2_000_000}
_tts_usage_mem: dict = {}


def _tts_budget_take(user_id: int, plan_key: str, chars: int) -> bool:
    """Reserve `chars` from today's TTS budget. Returns False when exhausted."""
    limit = TTS_DAILY_CHARS.get(plan_key, TTS_DAILY_CHARS['free'])
    day = datetime.utcnow().strftime('%Y%m%d')
    key = f'tts:{user_id}:{day}'
    if _redis_client:
        try:
            pipe = _redis_client.pipeline()
            pipe.incrby(key, chars)
            pipe.expire(key, 26 * 3600)
            used = pipe.execute()[0]
            if used > limit:
                _redis_client.decrby(key, chars)
                return False
            return True
        except Exception as _re:
            logger.warning(f'Redis TTS budget error: {_re}')
    used = _tts_usage_mem.get(key, 0)
    if used + chars > limit:
        return False
    _tts_usage_mem[key] = used + chars
    if len(_tts_usage_mem) > 5000:
        for k in [k for k in _tts_usage_mem if not k.endswith(day)]:
            _tts_usage_mem.pop(k, None)
    return True


@app.route('/api/tts', methods=['POST'])
@login_required
def text_to_speech():
    """Text-to-speech through the speech service. Returns audio/mpeg."""
    data = request.get_json(silent=True) or {}
    text = (data.get('text') or '').strip()
    if not text:
        return jsonify({'error': 'text is required'}), 400
    user_id = session.get('user_id')
    if not check_rate_limit(user_id):
        return jsonify({'error': 'Too many requests'}), 429

    from models import User as _UserTTS
    user_obj = _UserTTS.query.get(user_id)
    plan_key = user_obj.get_plan() if user_obj else 'free'

    from speech_service import markdown_to_speech, TTS_MAX_CHARS
    spoken = markdown_to_speech(text)[:TTS_MAX_CHARS]
    if not spoken:
        return jsonify({'error': 'Nothing readable in this message'}), 400
    if not _tts_budget_take(user_id, plan_key, len(spoken)):
        return jsonify({'error': 'tts_budget_exhausted',
                        'detail': 'Daily read-aloud limit reached for your plan'}), 429

    t0 = time.time()
    try:
        out = get_speech_service().synthesize(
            spoken,
            language=(data.get('language') or 'es')[:5],
            voice=(data.get('voice') or '')[:24],
            speed=float(data.get('speed') or 1.0),
        )
    except Exception as e:
        logger.error(f'TTS error: {e}', exc_info=True)
        return jsonify({'error': 'Speech synthesis failed', 'detail': str(e)[:200]}), 500

    logger.info(f'TTS user={user_id} plan={plan_key} engine={out["engine"]} lang={out["language"]} '
                f'chars={out["chars"]} bytes={len(out["audio"])} {time.time() - t0:.1f}s')
    resp = make_response(out['audio'])
    resp.headers['Content-Type'] = 'audio/mpeg'
    resp.headers['Cache-Control'] = 'private, max-age=3600'
    resp.headers['X-TTS-Engine'] = out['engine']
    resp.headers['X-TTS-Language'] = out['language']
    return resp


@app.route('/api/speech/status', methods=['GET'])
@login_required
def speech_status():
    """Which speech models are configured — handy for ops."""
    return jsonify(get_speech_service().status())


@app.route('/api/plan', methods=['GET'])
@login_required
def get_plan():
    """Get current user's plan and usage."""
    user_id = session.get('user_id')
    from models import User as UserModel, PLANS
    from datetime import datetime
    user_obj = UserModel.query.get(user_id)
    if not user_obj:
        return jsonify({'error': 'User not found'}), 404

    plan_key = user_obj.get_plan()
    plan_info = PLANS.get(plan_key, PLANS['free'])
    usage = user_obj.get_current_usage()

    # Days remaining for one-time paid plans
    days_remaining = None
    expires_at = None
    if user_obj.plan and user_obj.plan.expires_at and plan_key != 'free':
        delta = user_obj.plan.expires_at - datetime.utcnow()
        days_remaining = max(0, delta.days)
        expires_at = user_obj.plan.expires_at.isoformat()

    gratis_usage = None
    if plan_key == 'free':
        # plans v4.1: Free chats run in their own (bigger) bucket; that is the usage the user sees
        user_obj.usage_bucket = 'gratis'
        usage = gratis_usage = user_obj.get_current_usage()
        user_obj.usage_bucket = None
    trial_available = plan_key == 'free' and not (user_obj.plan and user_obj.plan.trial_used_at)
    team = None
    if user_obj.plan and user_obj.plan.team_id:
        from models import Team as _TeamP
        _t = _TeamP.query.get(user_obj.plan.team_id)
        if _t:
            team = {'id': _t.id, 'name': _t.name, 'is_owner': _t.owner_id == user_obj.id}
    return jsonify({
        'plan': plan_key,
        'plan_info': plan_info,
        'usage': usage,
        'gratis_usage': gratis_usage,
        'trial_available': trial_available,
        'trial_days': PLANS['prueba']['trial_days'],
        'team': team,
        'subscription': bool(user_obj.plan and user_obj.plan.stripe_subscription_id),
        'has_stripe_customer': bool(user_obj.plan and user_obj.plan.stripe_customer_id),
        'days_remaining': days_remaining,
        'expires_at': expires_at,
    })


@app.route('/api/plan/all', methods=['GET'])
def get_all_plans():
    """Get all available plans (public endpoint)."""
    from models import PLANS
    return jsonify({'plans': PLANS})


@app.route('/api/memory', methods=['GET'])
@login_required
def get_memory():
    """Return the user's persistent cross-chat memory."""
    user_id = session.get('user_id')
    mem = _get_user_memory_block(user_id)
    return jsonify({'enabled': mem.enabled, 'items': mem.get_items()})


@app.route('/api/skills', methods=['GET'])
@login_required
def get_skills():
    """The user's Skills (imported Markdown instruction packs)."""
    user_id = session.get('user_id')
    d = _get_user_skills(user_id).get_data()
    return jsonify({'custom': d.get('custom') or [], 'limits': {'max_skills': MAX_SKILLS, 'max_chars': MAX_SKILL_CHARS}})


@app.route('/api/skills', methods=['POST'])
@login_required
def update_skills():
    """Replace the user's skills list: [{id, name, description, instructions, enabled}]."""
    user_id = session.get('user_id')
    data = request.json or {}
    row = _get_user_skills(user_id)
    d = row.get_data()
    if 'custom' in data:
        custom = data['custom']
        if not isinstance(custom, list):
            return jsonify({'error': 'Invalid skills list'}), 400
        cleaned = []
        for i, sk in enumerate(custom[:MAX_SKILLS]):
            if not isinstance(sk, dict):
                continue
            name = str(sk.get('name', '')).strip()[:80]
            instr = str(sk.get('instructions', '')).strip()[:MAX_SKILL_CHARS]
            if not name or not instr:
                continue
            cleaned.append({
                'id': str(sk.get('id') or f'skill-{int(time.time() * 1000)}-{i}')[:48],
                'name': name,
                'description': str(sk.get('description', '')).strip()[:200],
                'instructions': instr,
                'enabled': sk.get('enabled', True) is not False,
                'chars': len(instr),
            })
        d['custom'] = cleaned
    d.pop('enabled', None)
    row.set_data(d)
    db.session.commit()
    return jsonify({'ok': True, 'custom': d.get('custom') or []})


@app.route('/api/memory', methods=['POST'])
@login_required
def update_memory():
    """Update memory enable flag and/or fact items (max 20, each ~280 chars)."""
    user_id = session.get('user_id')
    data = request.json or {}
    mem = _get_user_memory_block(user_id)

    if 'enabled' in data:
        mem.enabled = bool(data['enabled'])

    if 'items' in data:
        items = data['items']
        if not isinstance(items, list):
            return jsonify({'error': 'Invalid items'}), 400
        cleaned = []
        for it in items[:20]:
            if isinstance(it, dict):
                text = str(it.get('text', '')).strip()[:280]
                if text:
                    cleaned.append({'id': it.get('id') or text[:16], 'text': text})
            elif isinstance(it, str):
                text = it.strip()[:280]
                if text:
                    cleaned.append({'id': text[:16], 'text': text})
        mem.set_items(cleaned)

    db.session.commit()
    return jsonify({'ok': True, 'enabled': mem.enabled, 'items': mem.get_items()})


@app.route('/api/memory/extract', methods=['POST'])
@login_required
def extract_memory():
    """Silently derive up to 6 cross-chat memory facts from an existing chat's own
    messages. Runs a bare model call — no Chat/Message row is ever created, so this
    can never show up as a stray conversation in the sidebar."""
    user_id = session.get('user_id')
    data = request.json or {}
    chat_id = data.get('chat_id')
    language = data.get('language', 'en')

    mem = _get_user_memory_block(user_id)
    if not mem.enabled:
        return jsonify({'ok': True, 'items': mem.get_items()})

    from models import Chat, Message as DBMessage
    chat = Chat.query.filter_by(id=chat_id, user_id=user_id).first()
    if not chat:
        return jsonify({'error': 'Chat not found'}), 404

    msgs = DBMessage.query.filter_by(chat_id=chat.id).order_by(DBMessage.created_at).all()
    if sum(1 for m in msgs if m.role == 'user') < 3:
        return jsonify({'ok': True, 'items': mem.get_items()})

    convo = '\n'.join(
        f"{'USER' if m.role == 'user' else 'AI'}: {(m.content or '').replace('```', '')[:250]}"
        for m in msgs[-14:]
    )

    try:
        new_facts = ai_service.extract_memory_facts(convo, language)
    except Exception as e:
        logger.warning(f'Memory extraction failed: {e}')
        new_facts = []

    if new_facts:
        # memory quality v2: task-like lines never enter memory, and a fact with the same
        # category as an existing one replaces it (no "Idioma preferido" twice).
        _TASK_RE = re.compile(r'(?i)^(proyecto actual|tarea|solicitud|petici[oó]n|quiere (un|una|hacer|que)|busca|'
                              r'necesita (un|una)|resolver|resumen|pide|current project|task|request|wants (a|to)|'
                              r'needs (a|to)|looking for|solve|summary)')
        def _split(f):
            f = (f or '').strip().strip('-•').strip()
            if ':' in f:
                c, v = f.split(':', 1)
                return c.strip().lower(), v.strip(), f
            return '', f, f
        existing = mem.get_items()
        merged = list(existing)
        for f in new_facts:
            cat, val, text = _split(f)
            if not val or len(val) < 2 or _TASK_RE.search(text) or _TASK_RE.search(val):
                continue
            item = {'id': text[:16], 'text': text[:280]}
            replaced = False
            for i, it in enumerate(merged):
                ecat, eval_, etext = _split(it.get('text') or '')
                if etext.strip().lower() == text.strip().lower():
                    replaced = True
                    break
                if cat and ecat == cat:
                    merged[i] = item
                    replaced = True
                    break
            if not replaced:
                merged.append(item)
        mem.set_items(merged[:20])
        db.session.commit()

    return jsonify({'ok': True, 'items': mem.get_items(), 'enabled': mem.enabled})


@app.route('/api/stripe/config', methods=['GET'])
def stripe_config():
    """Return Stripe public key for frontend (safe to expose)."""
    from stripe_service import STRIPE_PUBLIC_KEY
    return jsonify({'public_key': STRIPE_PUBLIC_KEY})



@app.route('/api/admin/cron/expiry-emails', methods=['POST'])
def admin_cron_expiry_emails():
    """Cron endpoint: sends plan expiry warning emails. Protected by X-Admin-Secret."""
    if not _admin_ok():
        return jsonify({'error': 'Unauthorized'}), 401

    from models import User as UserModel, UserPlan
    from datetime import datetime, timedelta
    import requests as req_lib

    resend_key = os.getenv('RESEND_API_KEY', '')
    from_email = os.getenv('RESEND_FROM', 'noreply@deiza.org')
    frontend_url = os.getenv('FRONTEND_URL', 'https://deiza.org')
    now = datetime.utcnow()

    sent_warning = 0
    sent_expired = 0
    errors = 0

    def _send_expiry_email(email, name, plan_name, days_left, expired=False):
        if not resend_key:
            return
        subject = f'Tu plan {plan_name} ha expirado' if expired else f'Tu plan {plan_name} expira en {days_left} dia(s)'
        if expired:
            body_line = f'Tu plan <strong>{plan_name}</strong> ha expirado. Has sido cambiado al plan gratuito.'
            action_text = 'Renovar plan'
        else:
            body_line = f'Tu plan <strong>{plan_name}</strong> expira en <strong>{days_left} dia(s)</strong>. Renuevalo para no perder el acceso.'
            action_text = 'Renovar ahora'
        html_content = (
            '<!DOCTYPE html><html lang="es"><head><meta charset="UTF-8"></head>'
            '<body style="margin:0;padding:0;background:#F7F4F0;font-family:Georgia,serif;">'
            '<table width="100%" cellpadding="0" cellspacing="0" style="background:#F7F4F0;padding:40px 0;">'
            '<tr><td align="center">'
            '<table width="480" cellpadding="0" cellspacing="0" style="background:#FDFBF7;border-radius:16px;border:1px solid #E8E4DE;overflow:hidden;">'
            '<tr><td style="background:#8C2F39;padding:28px 40px;text-align:center;">'
            '<span style="font-family:Georgia,serif;font-size:28px;color:#FDFBF7;">Deiza</span></td></tr>'
            '<tr><td style="padding:40px;">'
            f'<p style="margin:0 0 12px;font-size:18px;color:#1a1a18;font-weight:bold;">Hola{", " + name if name else ""}</p>'
            f'<p style="margin:0 0 28px;color:#5a5a55;font-size:15px;line-height:1.7;">{body_line}</p>'
            '<div style="text-align:center;margin-bottom:28px;">'
            f'<a href="{frontend_url}/plans" style="display:inline-block;background:#8C2F39;color:#FDFBF7;text-decoration:none;padding:14px 36px;border-radius:50px;font-size:15px;">{action_text} &rarr;</a>'
            '</div>'
            '<p style="margin:0;color:#aaa;font-size:12px;">Si tienes preguntas, responde a este email.</p>'
            '</td></tr>'
            '<tr><td style="padding:20px 40px;border-top:1px solid #E8E4DE;text-align:center;">'
            f'<p style="margin:0;color:#bbb;font-size:11px;">2026 Deiza &middot; <a href="{frontend_url}" style="color:#8C2F39;text-decoration:none;">deiza.org</a></p>'
            '</td></tr></table></td></tr></table></body></html>'
        )
        try:
            resp = req_lib.post(
                'https://api.resend.com/emails',
                headers={'Authorization': f'Bearer {resend_key}', 'Content-Type': 'application/json'},
                json={'from': f'Deiza <{from_email}>', 'to': [email], 'subject': subject, 'html': html_content},
                timeout=30,
            )
            if resp.status_code >= 400:
                logger.error(f'Expiry email failed {resp.status_code}: {resp.text[:200]}')
                return False
            return True
        except Exception as e:
            logger.error(f'Expiry email exception: {e}')
            return False

    # Expiring in next 3 days (warn)
    warn_cutoff = now + timedelta(days=3)
    expiring_plans = UserPlan.query.filter(
        UserPlan.expires_at > now,
        UserPlan.expires_at <= warn_cutoff,
        UserPlan.plan_key != 'free',
    ).all()
    for plan in expiring_plans:
        user = UserModel.query.get(plan.user_id)
        if not user:
            continue
        delta = plan.expires_at - now
        days_left = max(1, delta.days)
        plan_name = plan.plan_key.capitalize()
        logger.info(f'Sending expiry warning to {user.email} ({days_left} days, plan={plan_name})')
        ok = _send_expiry_email(user.email, user.name or '', plan_name, days_left, expired=False)
        if ok:
            sent_warning += 1
        else:
            errors += 1

    # Already expired but plan not downgraded yet
    expired_plans = UserPlan.query.filter(
        UserPlan.expires_at < now,
        UserPlan.plan_key != 'free',
    ).all()
    for plan in expired_plans:
        user = UserModel.query.get(plan.user_id)
        if not user:
            continue
        plan_name = plan.plan_key.capitalize()
        logger.info(f'Sending expired notice to {user.email} (plan={plan_name})')
        ok = _send_expiry_email(user.email, user.name or '', plan_name, 0, expired=True)
        if ok:
            sent_expired += 1
        else:
            errors += 1

    return jsonify({
        'success': True,
        'sent_warning': sent_warning,
        'sent_expired': sent_expired,
        'errors': errors,
    })


# âââ Artifact Sharing âââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

@app.route('/api/artifacts/share', methods=['POST'])
@login_required
def create_shared_artifact():
    """Create a publicly shareable artifact. Returns slug."""
    import secrets as _secrets
    from models import SharedArtifact
    user_id = session.get('user_id')
    data = request.json or {}
    title = (data.get('title') or 'Sin tÃ­tulo')[:255]
    content = data.get('content', '')
    artifact_type = (data.get('artifact_type') or 'html')[:20]
    if not content or not isinstance(content, str):
        return jsonify({'error': 'Content is required'}), 400
    if len(content) > 2_000_000:
        return jsonify({'error': 'too_large'}), 413

    # Generate unique slug
    for _ in range(10):
        slug = _secrets.token_urlsafe(6)[:8]
        if not SharedArtifact.query.filter_by(slug=slug).first():
            break

    sa = SharedArtifact(
        slug=slug, title=title, content=content,
        artifact_type=artifact_type, created_by_user_id=user_id,
    )
    db.session.add(sa)
    db.session.commit()
    frontend_url = os.getenv('FRONTEND_URL', 'https://deiza.org')
    return jsonify({
        'success': True,
        'slug': slug,
        'url': f'{frontend_url}/s/{slug}',
    })


@app.route('/api/artifacts/share/<slug>/pdf', methods=['GET'])
def shared_artifact_pdf(slug):
    """Public: render a shared artifact as PDF (content is already public via the share)."""
    from models import SharedArtifact
    sa = SharedArtifact.query.filter_by(slug=slug).first()
    if not sa:
        return jsonify({'error': 'Not found'}), 404
    try:
        from ai_service import _markdown_to_pdf
        from flask import send_from_directory, send_file
        from io import BytesIO
        pdf_bytes = _markdown_to_pdf(sa.content or '', sa.title or 'documento.pdf')
        name = sa.title if (sa.title or '').lower().endswith('.pdf') else 'documento.pdf'
        return send_file(BytesIO(pdf_bytes), mimetype='application/pdf', download_name=name)
    except Exception as e:
        logger.error(f'Shared artifact PDF failed: {e}')
        return jsonify({'error': 'pdf_failed'}), 500


@app.route('/api/artifacts/share/<slug>', methods=['GET'])
def get_shared_artifact(slug):
    """Public endpoint - returns shared artifact data."""
    from models import SharedArtifact
    sa = SharedArtifact.query.filter_by(slug=slug).first()
    if not sa:
        return jsonify({'error': 'Not found'}), 404
    sa.view_count += 1
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
    return jsonify({
        'slug': sa.slug,
        'title': sa.title,
        'content': sa.content,
        'artifact_type': sa.artifact_type,
        'created_at': sa.created_at.isoformat(),
        'view_count': sa.view_count,
    })


# ── Read-only Conversation Sharing ───────────────────────────────────────────
# Snapshots are frozen at share time, so recipients always see
# the exact conversation even if it's later edited or deleted.


@app.route('/api/shares', methods=['POST'])
@login_required
def create_shared_conversation():
    """Create a public read-only snapshot of a chat, a single message, or an
    ad-hoc thread (e.g. Search). Returns a shareable /c/<slug> URL."""
    import json as _js
    from models import Chat, Message as ShareMsg, SharedConversation
    user_id = session.get('user_id')
    data = request.json or {}
    chat_id = data.get('chat_id')
    message_id = data.get('message_id')

    messages = []
    title = ''
    kind = 'chat'

    if chat_id:
        chat = Chat.query.filter_by(id=chat_id, user_id=user_id).first()
        if not chat:
            return jsonify({'error': 'Chat not found'}), 404
        msgs = ShareMsg.query.filter_by(chat_id=chat.id).order_by(ShareMsg.created_at).all()
        for m in msgs:
            messages.append({
                'role': m.role,
                'content': m.content,
                'artifact': m.artifact_data,
                'meta': m.meta_data,
                'attachments': m.attachments_data,
            })
        title = (chat.title or 'Conversación')[:255]
        kind = 'chat'
    elif message_id:
        m = ShareMsg.query.get(message_id)
        if not m or not Chat.query.filter_by(id=m.chat_id, user_id=user_id).first():
            return jsonify({'error': 'Message not found'}), 404
        messages = [{
            'role': m.role,
            'content': m.content,
            'artifact': m.artifact_data,
            'meta': m.meta_data,
            'attachments': m.attachments_data,
        }]
        title = (data.get('title') or 'Mensaje compartido')[:255]
        kind = 'message'
    else:
        messages = [
            {
                'role': m.get('role') or 'assistant',
                'content': m.get('content') or '',
                'meta': m.get('meta'),
                'attachments': m.get('attachments'),
            }
            for m in (data.get('messages') or []) if m.get('content')
        ]
        if not messages:
            return jsonify({'error': 'Nothing to share'}), 400
        title = (data.get('title') or 'Búsqueda compartida')[:255]
        kind = 'thread'

    if not messages:
        return jsonify({'error': 'Nothing to share'}), 400

    import secrets as _sec
    slug = None
    for _ in range(10):
        cand = _sec.token_urlsafe(6)[:8]
        if not SharedConversation.query.filter_by(slug=cand).first():
            slug = cand
            break
    if not slug:
        return jsonify({'error': 'Try again'}), 500

    sc = SharedConversation(
        slug=slug, title=title, kind=kind,
        payload=_js.dumps({'messages': messages}, ensure_ascii=False)[:600000],
        created_by_user_id=user_id,
    )
    db.session.add(sc)
    db.session.commit()
    frontend_url = os.getenv('FRONTEND_URL', 'https://deiza.org')
    return jsonify({'success': True, 'slug': slug, 'url': f'{frontend_url}/c/{slug}'})


@app.route('/api/shared/<slug>', methods=['GET'])
def get_shared_conversation(slug):
    """Public endpoint — returns the read-only conversation snapshot."""
    from models import SharedConversation
    sc = SharedConversation.query.filter_by(slug=slug).first()
    if not sc:
        return jsonify({'error': 'Not found'}), 404
    sc.view_count += 1
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
    try:
        payload = json.loads(sc.payload)
    except Exception:
        payload = {'messages': []}
    return jsonify({
        'slug': sc.slug,
        'title': sc.title,
        'kind': sc.kind,
        'payload': payload,
        'created_at': sc.created_at.isoformat() if sc.created_at else None,
        'view_count': sc.view_count,
    })




# ââ PDF Generation âââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ
@app.route('/api/files/<fid>', methods=['GET'])
def serve_uploaded_file(fid):
    """Serve a user-uploaded image so it can be embedded in PDFs/docs/web artifacts."""
    from flask import send_from_directory, send_file
    import re as _re
    if not _re.match(r'^[A-Za-z0-9_.-]+$', fid) or '..' in fid:
        return jsonify({'error': 'invalid file id'}), 400
    updir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'uploads')
    path = os.path.join(updir, fid)
    if not os.path.isfile(path):
        return jsonify({'error': 'file not found'}), 404
    # conditional=True → Range requests, so <video> can seek instead of downloading everything
    resp = send_file(path, max_age=604800, conditional=True)
    resp.headers['Cache-Control'] = 'public, max-age=604800, immutable'
    return resp


@app.route('/api/generate/pdf', methods=['POST'])
@login_required
def generate_pdf():
    from flask import send_from_directory, send_file
    import io as _io
    from ai_service import _markdown_to_pdf
    if not check_rate_limit(f"gen:{session.get('user_id')}"):
        return jsonify({'error': 'Rate limit exceeded. Please wait a moment.'}), 429
    data = request.json or {}
    content = (data.get('content') or '').strip()
    language = (data.get('language') or 'es')[:5]
    # Strip JSON artifact spec wrapper if AI passed the whole artifact JSON
    if isinstance(content, str) and content.startswith('{"name":'):
        try:
            import json as _pj
            _parsed = _pj.loads(content)
            if isinstance(_parsed, dict) and 'content' in _parsed:
                content = _parsed['content'].strip()
        except Exception:
            pass
    filename = data.get('filename', 'document.pdf')
    if not content:
        return jsonify({'error': 'Content required'}), 400
    if not filename.endswith('.pdf'):
        filename += '.pdf'
    try:
        pdf_bytes = _markdown_to_pdf(content, filename, language=language)
        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'inline; filename="{filename}"'
        response.headers['Cache-Control'] = 'private, max-age=600'
        return response
    except Exception as e:
        logger.error(f'PDF generation failed: {e}', exc_info=True)
        return jsonify({'error': f'PDF generation failed: {str(e)[:200]}'}), 500


# ââ DOCX Generation ââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ
@app.route('/api/generate/docx', methods=['POST'])
@login_required
def generate_docx():
    from flask import send_from_directory, send_file
    import io as _io
    from ai_service import _markdown_to_docx
    if not check_rate_limit(f"gen:{session.get('user_id')}"):
        return jsonify({'error': 'Rate limit exceeded. Please wait a moment.'}), 429
    data = request.json or {}
    content = (data.get('content') or '').strip()
    filename = data.get('filename', 'document.docx')
    if not content:
        return jsonify({'error': 'Content required'}), 400
    if not filename.endswith('.docx'):
        filename += '.docx'
    try:
        docx_bytes = _markdown_to_docx(content)
        return send_file(
            _io.BytesIO(docx_bytes),
            mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            as_attachment=True,
            download_name=filename,
        )
    except Exception as e:
        logger.error(f'DOCX generation failed: {e}', exc_info=True)
        return jsonify({'error': f'DOCX generation failed: {str(e)[:200]}'}), 500

# ââ ZIP Generation âââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ
@app.route('/api/generate/pptx', methods=['POST'])
@login_required
def generate_pptx():
    """Deck HTML (<section class="slide"> per slide) or a JSON plan -> editable .pptx with
    PNG previews and a PDF twin. Returns the same artifact spec the chat uses."""
    import doc_render as _dr
    data = request.json or {}
    content = data.get('content') or data.get('plan')
    if not content:
        return jsonify({'error': 'content (deck html or json plan) required'}), 400
    if isinstance(content, str) and len(content) > 600_000:
        return jsonify({'error': 'content too large'}), 413
    try:
        if isinstance(content, dict) or (isinstance(content, str) and content.lstrip().startswith('{')):
            _plan = content if isinstance(content, dict) else json.loads(content)
            fid = _dr.build_pptx(_plan)
        else:
            # model-written HTML is sanitized into the recipe system; pass sanitize=false for hand-made decks
            fid = _dr.build_pptx_from_html(content, title=data.get('title'), sanitize=bool(data.get('sanitize', True)))
    except Exception as e:
        logger.error(f'PPTX generation failed: {e}', exc_info=True)
        return jsonify({'error': f'PPTX generation failed: {str(e)[:200]}'}), 500
    art = _pptx_artifact('/api/files/' + fid)
    if data.get('filename'):
        art['name'] = data['filename'] if data['filename'].endswith('.pptx') else data['filename'] + '.pptx'
    return jsonify(art)


@app.route('/api/generate/zip', methods=['POST'])
@login_required
def generate_zip():
    import zipfile
    import io as _io
    data = request.json or {}
    files = data.get('files', [])
    if not files:
        return jsonify({'error': 'No files provided'}), 400
    if not check_rate_limit(f"gen:{session.get('user_id')}"):
        return jsonify({'error': 'Rate limit exceeded. Please wait a moment.'}), 429
    import posixpath as _pp
    buf = _io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for f in files[:400]:
            if not isinstance(f, dict):
                continue
            raw_name = str(f.get('name') or 'file.txt').replace('\\', '/')
            parts = [p for p in _pp.normpath(raw_name).split('/') if p not in ('', '.', '..')]
            fname = '/'.join(parts) or 'file.txt'
            content = f.get('content', '')
            if not isinstance(content, (str, bytes)):
                content = str(content)
            zf.writestr(fname, content.encode('utf-8') if isinstance(content, str) else content)
    buf.seek(0)
    zip_name = data.get('filename', 'project.zip')
    if not zip_name.endswith('.zip'):
        zip_name += '.zip'
    response = make_response(buf.read())
    response.headers['Content-Type'] = 'application/zip'
    response.headers['Content-Disposition'] = f'attachment; filename="{zip_name}"'
    return response



@app.route('/api/search', methods=['POST'])
def search_api():
    """Deiza Search - real grounding web search + direct links + realtime cards."""
    # Public endpoint: throttle per user (or per IP when anonymous) so one client
    # cannot exhaust the shared model quota for everyone else.
    _who = session.get('user_id') or f"ip:{_client_ip() or 'unknown'}"
    if not check_rate_limit(f'search:{_who}'):
        return jsonify({'error': 'Demasiadas busquedas seguidas. Espera un momento.', 'ai_overview': '', 'sources': [], 'direct_link': None, 'data': None}), 429
    try:
        data = request.json or {}
        query = data.get('query', '').strip()
        files = data.get('files') or []
        if not query and not files:
            return jsonify({'error': 'La b' + '\u00fa' + 'squeda no puede estar vac' + '\u00ed' + 'a'}), 400

        from search_service import run_search
        result = run_search(
            query,
            custom_urls=data.get('custom_urls') or [],
            language=data.get('language') or 'es',
            history=data.get('history') or [],
            files=data.get('files') or [],
        )
        if result.get('error'):
            return jsonify({
                'query': query,
                'error': result['error'],
                'ai_overview': '',
                'sources': [],
                'direct_link': result.get('direct_link'),
                'data': result.get('data'),
                'primary_site': result.get('primary_site'),
                'images': [],
            }), 200

        return jsonify({
            'query': query,
            'ai_overview': result.get('ai_overview', ''),
            'sources': result.get('sources', []),
            'direct_link': result.get('direct_link'),
            'data': result.get('data'),
            'primary_site': result.get('primary_site'),
            'images': result.get('images', []),
            'model': 'Deiza Search',
        })
    except Exception as e:
        logger.error(f'Search API error: {e}', exc_info=True)
        return jsonify({'error': 'Error de b' + '\u00fa' + 'squeda', 'ai_overview': '', 'sources': [], 'direct_link': None, 'data': None}), 500


@app.route('/api/design/presets', methods=['GET'])
def design_presets():
    """Deiza Design — list available style presets with labels + descriptions."""
    presets = []
    for pid, cfg in ai_service.DESIGN_PRESETS.items():
        presets.append({
            'id': pid,
            'label': cfg['label'],
            'desc': cfg.get('desc', {}),
        })
    return jsonify({'presets': presets, 'ratios': ['1:1', '3:4', '4:3', '16:9', '9:16', '2:3', '3:2', '21:9', '9:21']})


@app.route('/api/design/generate', methods=['POST'])
@login_required
def design_generate():
    """Deiza Design — generate an image following a curated style preset.
    Paid plans only (design model gated in models.PLANS)."""
    from models import User as _DesignUser
    from models import IMAGE_RAW_COST as _DesignCost
    user_id = session.get('user_id')
    data = request.json or {}
    prompt = (data.get('prompt') or '').strip()
    preset = (data.get('preset') or 'auto').strip()
    language = data.get('language', 'es')
    aspect_ratio = data.get('aspect_ratio', '1:1')
    if not prompt:
        return jsonify({'error': 'Prompt is required'}), 400

    user_obj = _DesignUser.query.get(user_id)
    if not user_obj:
        return jsonify({'error': 'Authentication required'}), 401
    can_use, reason = user_obj.can_use_model_with_sublimit('design')
    usage = user_obj.get_current_usage()
    if not can_use:
        if reason == 'model_sublimit':
            return jsonify({'error': 'design_sublimit', 'plan': user_obj.get_plan(), 'usage': usage}), 429
        return jsonify({'error': 'plan_required', 'model': 'design', 'plan': user_obj.get_plan()}), 403
    if usage['exhausted']:
        return jsonify({'error': 'usage_limit', 'usage': usage}), 429

    result = ai_service.generate_design(prompt, preset=preset, language=language, aspect_ratio=aspect_ratio)
    if not result:
        return jsonify({'error': 'image_failed'}), 502

    try:
        user_obj.record_usage(_DesignCost, 'design')
        db.session.commit()
    except Exception as _de:
        logger.warning(f'Design usage record failed: {_de}')
    return jsonify({'data_url': result['data_url'], 'mime': result['mime'], 'text': result.get('text', '')})


@app.route('/api/design/edit', methods=['POST'])
@login_required
def design_edit():
    """Deiza Design — edit an attached photo following a curated style preset."""
    from models import User as _DesignUser2
    from models import IMAGE_RAW_COST as _DesignCost2
    user_id = session.get('user_id')
    data = request.json or {}
    prompt = (data.get('prompt') or '').strip()
    preset = (data.get('preset') or 'auto').strip()
    language = data.get('language', 'es')
    aspect_ratio = data.get('aspect_ratio', '1:1')
    files_data = data.get('files', []) or []
    if not prompt:
        return jsonify({'error': 'Prompt is required'}), 400
    if not any((f.get('raw_bytes') or '') and (f.get('mime_type') or '').startswith('image/') for f in files_data):
        return jsonify({'error': 'An image is required'}), 400

    user_obj = _DesignUser2.query.get(user_id)
    if not user_obj:
        return jsonify({'error': 'Authentication required'}), 401
    can_use, reason = user_obj.can_use_model_with_sublimit('design')
    usage = user_obj.get_current_usage()
    if not can_use:
        if reason == 'model_sublimit':
            return jsonify({'error': 'design_sublimit', 'plan': user_obj.get_plan(), 'usage': usage}), 429
        return jsonify({'error': 'plan_required', 'model': 'design', 'plan': user_obj.get_plan()}), 403
    if usage['exhausted']:
        return jsonify({'error': 'usage_limit', 'usage': usage}), 429

    result = ai_service.generate_design(prompt, preset=preset, files=files_data, language=language, aspect_ratio=aspect_ratio)
    if not result:
        return jsonify({'error': 'image_failed'}), 502

    try:
        user_obj.record_usage(_DesignCost2, 'design')
        db.session.commit()
    except Exception as _de2:
        logger.warning(f'Design usage record failed: {_de2}')
    return jsonify({'data_url': result['data_url'], 'mime': result['mime'], 'text': result.get('text', '')})


@app.route('/api/design/video', methods=['POST'])
@login_required
def design_video():
    """Deiza Design — generate or edit a short video clip (omni model).
    Paid plans only; video consumes a lot of quota, so the frontend warns first."""
    from models import User as _VideoUser
    from models import VIDEO_CLIP_COST as _VideoCost
    user_id = session.get('user_id')
    data = request.json or {}
    prompt = (data.get('prompt') or '').strip()
    language = data.get('language', 'es')
    files_data = data.get('files', []) or []
    if not prompt:
        return jsonify({'error': 'Prompt is required'}), 400

    user_obj = _VideoUser.query.get(user_id)
    if not user_obj:
        return jsonify({'error': 'Authentication required'}), 401
    can_use, reason = user_obj.can_use_model_with_sublimit('design')
    usage = user_obj.get_current_usage()
    if not can_use:
        if reason == 'model_sublimit':
            return jsonify({'error': 'design_sublimit', 'plan': user_obj.get_plan(), 'usage': usage}), 429
        return jsonify({'error': 'plan_required', 'model': 'design', 'plan': user_obj.get_plan()}), 403
    if usage['exhausted']:
        return jsonify({'error': 'usage_limit', 'usage': usage}), 429

    result = ai_service.generate_video(prompt, files=files_data, language=language)
    if not result or result.get('error'):
        return jsonify({'error': 'video_' + (result or {}).get('error', 'failed'), 'detail': (result or {}).get('detail', '')}), 502

    try:
        user_obj.record_usage(_VideoCost, 'design')
        db.session.commit()
    except Exception as _ve:
        logger.warning(f'Design video usage record failed: {_ve}')
    return jsonify({'data_url': result['data_url'], 'mime': result['mime'], 'text': result.get('text', '')})


# ── Design video jobs ────────────────────────────────────────────────────────
# A reel is 2-6 video clips generated one after another (≈1 min each) plus ffmpeg
# assembly, so it runs in a background thread; the client polls the job and the
# finished MP4 is served from instance/uploads like any other persisted file.
_DESIGN_JOB_PREFIX = 'deiza:design:job:'
_DESIGN_JOB_TTL = 6 * 3600
_design_jobs_mem = {}
_design_jobs_lock = threading.Lock()


def _design_job_get(job_id):
    if _redis_client:
        try:
            raw = _redis_client.get(_DESIGN_JOB_PREFIX + job_id)
            return json.loads(raw) if raw else None
        except Exception:
            pass
    with _design_jobs_lock:
        return _design_jobs_mem.get(job_id)


def _design_job_set(job_id, payload):
    payload['ts'] = time.time()
    if _redis_client:
        try:
            _redis_client.setex(_DESIGN_JOB_PREFIX + job_id, _DESIGN_JOB_TTL, json.dumps(payload))
            return
        except Exception:
            pass
    with _design_jobs_lock:
        _design_jobs_mem[job_id] = payload


def _design_job_patch(job_id, **fields):
    cur = _design_job_get(job_id) or {}
    cur.update(fields)
    _design_job_set(job_id, cur)


def _uploads_dir():
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'uploads')
    os.makedirs(d, exist_ok=True)
    return d


def _load_upload_b64(url_or_fid):
    """Read a persisted /api/files/<fid> back as (base64, mime) for the models."""
    import re as _re
    fid = (url_or_fid or '').rsplit('/', 1)[-1]
    if not _re.match(r'^[A-Za-z0-9_.-]+$', fid) or '..' in fid:
        return None, None
    path = os.path.join(_uploads_dir(), fid)
    if not os.path.isfile(path) or os.path.getsize(path) > 12 * 1024 * 1024:
        return None, None
    ext = os.path.splitext(fid)[1].lower()
    mime = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp',
            '.gif': 'image/gif', '.mp4': 'video/mp4'}.get(ext, 'application/octet-stream')
    with open(path, 'rb') as fh:
        return base64.b64encode(fh.read()).decode(), mime


def _resolve_studio_images(items):
    """Normalise the studio's reference images: inline base64 or {url} refs → [{data, mime}]."""
    out = []
    for im in (items or []):
        if not isinstance(im, dict):
            continue
        if im.get('data'):
            mime = im.get('mime') or 'image/png'
            if mime.startswith('image/'):
                out.append({'data': im['data'], 'mime': mime})
        elif im.get('url'):
            data, mime = _load_upload_b64(im['url'])
            if data and mime and mime.startswith('image/'):
                out.append({'data': data, 'mime': mime})
    return out[:4]


def _run_design_video_job(job_id, user_id, spec, language):
    """Background worker: generate the image or clip(s), assemble, persist, charge usage."""
    from models import User as _JobUser, IMAGE_RAW_COST as _ClipCost, VIDEO_CLIP_COST as _VideoClipCost
    scenes = spec.get('scenes') or []
    n = len(scenes)

    def _progress(done, total, stage):
        _design_job_patch(job_id, status='running', stage=stage, scene=min(done + 1, total), total=total)

    with app.app_context():
        if spec.get('mode') == 'image':
            try:
                _design_job_patch(job_id, status='running', stage='generating', scene=1, total=1)
                res = ai_service.generate_design(spec.get('prompt', ''), preset=spec.get('preset') or 'auto',
                                                 files=spec.get('files') or [], language=language,
                                                 aspect_ratio=spec.get('aspect_ratio') or '1:1')
                if not res or not res.get('data_url'):
                    _design_job_patch(job_id, status='error', error='failed', detail=(res or {}).get('text', '')[:200])
                    return
                head, b64 = res['data_url'].split(',', 1)
                mime = res.get('mime') or head.replace('data:', '').split(';')[0] or 'image/png'
                url = _persist_chat_image(b64, mime, job_id + '.png', generated=True)
                if not url:
                    _design_job_patch(job_id, status='error', error='failed', detail='persist')
                    return
                try:
                    u = _JobUser.query.get(user_id)
                    if u:
                        u.record_usage(_ClipCost, 'design')
                        db.session.commit()
                except Exception as _ue:
                    logger.warning(f'Design image usage record failed: {_ue}')
                    db.session.rollback()
                _design_job_patch(job_id, status='done', stage='done', scene=1, total=1,
                                  media_url=url, mime=mime, text=res.get('text', ''))
            except Exception as e:
                logger.error(f'Design image job {job_id} crashed: {e}', exc_info=True)
                _design_job_patch(job_id, status='error', error='failed', detail=str(e)[:200])
            return

        try:
            _progress(0, n, 'generating')
            if spec.get('mode') == 'reel':
                res = ai_service.generate_reel(scenes, subtitles=spec.get('subtitles') or [],
                                               aspect_ratio=spec.get('aspect_ratio') or '9:16',
                                               files=spec.get('files') or [],
                                               consistency=spec.get('consistency') or '',
                                               on_progress=_progress)
            else:
                sc = scenes[0] if scenes else {'prompt': '', 'duration': 8}
                res = ai_service.generate_video(sc.get('prompt', ''), files=spec.get('files') or [],
                                                language=language, aspect_ratio=spec.get('aspect_ratio') or '16:9',
                                                duration=sc.get('duration') or 8)
            if not res or res.get('error'):
                reason = (res or {}).get('error', 'failed')
                _design_job_patch(job_id, status='error', error=reason, detail=(res or {}).get('detail', ''),
                                  scene=(res or {}).get('scene'), total=n)
                return

            raw = res.get('bytes')
            if raw is None:
                raw = base64.b64decode(res['data_url'].split(',', 1)[-1])
            updir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'uploads')
            os.makedirs(updir, exist_ok=True)
            fid = job_id + '.mp4'
            with open(os.path.join(updir, fid), 'wb') as fh:
                fh.write(raw)
            _mark_ai_video(os.path.join(updir, fid))

            done_clips = n if spec.get('mode') == 'reel' else 1
            try:
                u = _JobUser.query.get(user_id)
                if u:
                    u.record_usage(_VideoClipCost * max(1, done_clips), 'design')
                    db.session.commit()
            except Exception as _ue:
                logger.warning(f'Design video usage record failed: {_ue}')
                db.session.rollback()

            _design_job_patch(job_id, status='done', stage='done', scene=n, total=n,
                              video_url='/api/files/' + fid, media_url='/api/files/' + fid, mime='video/mp4',
                              duration=res.get('duration'), text=res.get('text', ''))
        except Exception as e:
            logger.error(f'Design video job {job_id} crashed: {e}', exc_info=True)
            _design_job_patch(job_id, status='error', error='failed', detail=str(e)[:200])


def _start_design_video_job(user_id, spec, language):
    job_id = _secrets.token_hex(16)
    _design_job_set(job_id, {'status': 'queued', 'stage': 'queued', 'scene': 0,
                             'total': len(spec.get('scenes') or []), 'user_id': user_id,
                             'mode': spec.get('mode')})
    t = threading.Thread(target=_run_design_video_job, args=(job_id, user_id, spec, language), daemon=True)
    t.start()
    return job_id


@app.route('/api/design/job/<job_id>', methods=['GET'])
@login_required
def design_job_status(job_id):
    import re as _re
    if not _re.match(r'^[a-f0-9]{32}$', job_id):
        return jsonify({'error': 'invalid job'}), 400
    job = _design_job_get(job_id)
    if not job or job.get('user_id') != session.get('user_id'):
        return jsonify({'error': 'not found'}), 404
    public = {k: job.get(k) for k in ('status', 'stage', 'scene', 'total', 'error', 'detail', 'video_url', 'media_url', 'mime', 'duration', 'text', 'mode')}
    return jsonify(public)


# ── Persisted Design / Search conversations ──────────────────────────────────
_CONVO_KINDS = ('design', 'search')
_CONVO_MAX_BYTES = 400 * 1024


@app.route('/api/convos/<kind>', methods=['GET'])
@login_required
def list_convos(kind):
    if kind not in _CONVO_KINDS:
        return jsonify({'error': 'invalid kind'}), 400
    from models import UserConversation
    rows = (UserConversation.query.filter_by(user_id=session.get('user_id'), kind=kind)
            .order_by(UserConversation.updated_at.desc()).limit(80).all())
    return jsonify({'convos': [r.to_dict() for r in rows]})


@app.route('/api/convos/<kind>/<client_id>', methods=['PUT', 'DELETE'])
@login_required
def upsert_convo(kind, client_id):
    import re as _re
    if kind not in _CONVO_KINDS or not _re.match(r'^[A-Za-z0-9_-]{1,48}$', client_id):
        return jsonify({'error': 'invalid'}), 400
    from models import UserConversation
    user_id = session.get('user_id')
    row = UserConversation.query.filter_by(user_id=user_id, kind=kind, client_id=client_id).first()
    if request.method == 'DELETE':
        if row:
            db.session.delete(row)
            db.session.commit()
        return jsonify({'ok': True})
    body = request.json or {}
    data = body.get('data')
    if not isinstance(data, dict):
        return jsonify({'error': 'data must be an object'}), 400
    raw = json.dumps(data, ensure_ascii=False)
    if len(raw.encode('utf-8')) > _CONVO_MAX_BYTES:
        return jsonify({'error': 'too_large'}), 413
    if not row:
        row = UserConversation(user_id=user_id, kind=kind, client_id=client_id)
        db.session.add(row)
    row.title = str(body.get('title') or '')[:200]
    row.pinned = bool(body.get('pinned'))
    row.data = raw
    db.session.commit()
    return jsonify({'ok': True, 'updated_at': row.updated_at.isoformat() if row.updated_at else None})


@app.route('/api/uploads', methods=['POST'])
@login_required
def upload_media():
    """Persist user photos (base64) so pages can reference them by URL instead of
    carrying megabytes of base64 in every message and in localStorage."""
    data = request.json or {}
    out = []
    for f in (data.get('files') or [])[:6]:
        if not isinstance(f, dict):
            continue
        mime = (f.get('mime_type') or f.get('mime') or '').lower()
        raw = f.get('raw_bytes') or f.get('data') or ''
        if not mime.startswith('image/') or not raw:
            out.append(None)
            continue
        url = _persist_chat_image(raw, mime, f.get('name') or 'photo')
        out.append({'url': url, 'mime': mime, 'name': f.get('name') or 'photo'} if url else None)
    return jsonify({'files': out})


@app.route('/api/design/studio', methods=['POST'])
@login_required
def design_studio():
    """Deiza Design Studio — conversational creative director agent.
    The agent asks questions, builds the brief and generates the image/video.
    Paid plans only."""
    from models import User as _StudioUser
    from models import IMAGE_RAW_COST as _StudioCost
    user_id = session.get('user_id')
    data = request.json or {}
    message = (data.get('message') or '').strip()
    history = data.get('history') or []
    language = data.get('language', 'es')
    last_image = data.get('last_image') or None
    last_image_mime = data.get('last_image_mime') or None
    last_images = data.get('last_images') or None
    if not message:
        return jsonify({'error': 'Message is required'}), 400

    user_obj = _StudioUser.query.get(user_id)
    if not user_obj:
        return jsonify({'error': 'Authentication required'}), 401
    can_use, reason = user_obj.can_use_model_with_sublimit('design')
    usage = user_obj.get_current_usage()
    if not can_use:
        if reason == 'model_sublimit':
            return jsonify({'error': 'design_sublimit', 'plan': user_obj.get_plan(), 'usage': usage}), 429
        return jsonify({'error': 'plan_required', 'model': 'design', 'plan': user_obj.get_plan()}), 403
    if usage['exhausted']:
        return jsonify({'error': 'usage_limit', 'usage': usage}), 429

    # Reference images arrive inline (base64) or as {url} refs to persisted uploads;
    # generated videos are never fed back to the model as an "image".
    last_images = _resolve_studio_images(last_images)
    if last_image_mime and not last_image_mime.startswith('image/'):
        last_image, last_image_mime = None, None

    result = ai_service.studio_chat(message, history=history, language=language,
                                    last_image=last_image, last_image_mime=last_image_mime,
                                    last_images=last_images)
    if not result or result.get('error'):
        return jsonify({'error': 'studio_failed', 'reason': (result or {}).get('error', '')}), 502

    # Every generation runs as a background job (images ≈15 s, reels minutes): the client
    # polls, and a refresh mid-way no longer loses the result.
    spec = result.get('video_spec') or result.get('image_spec')
    if spec:
        job_id = _start_design_video_job(user_id, spec, language)
        return jsonify({'reply': result.get('reply', ''), 'gen': True, 'mode': spec.get('mode', 'image'),
                        'options': [], 'job_id': job_id,
                        'total': len(spec.get('scenes') or []) or 1})

    payload = {'reply': result.get('reply', ''), 'gen': False,
               'mode': result.get('mode', 'image'), 'options': result.get('options', [])}
    return jsonify(payload)


@app.route('/api/img-proxy')
def img_proxy():
    """Fetch a remote image server-side and serve it with a long cache.

    Solves hotlink protection, referrer policies and mixed-content blocks so
    internet photos always render in the chat and in search results."""
    import hashlib
    import re as _re
    import socket as _socket
    import urllib.request as _urlreq
    from urllib.parse import urlparse as _urlparse

    import ipaddress as _ipa

    def _is_public_host(host: str) -> bool:
        """Every resolved address must be public (no loopback, LAN, link-local, metadata)."""
        if not host or host.lower() == 'localhost' or host.endswith('.local') or host.endswith('.internal'):
            return False
        try:
            infos = _socket.getaddrinfo(host, None)
        except Exception:
            return False
        if not infos:
            return False
        for _info in infos:
            try:
                ip = _ipa.ip_address(_info[4][0])
            except ValueError:
                return False
            if not ip.is_global or ip.is_multicast:
                return False
        return True

    _url = (request.args.get('u') or '').strip()
    if not _url.startswith(('http://', 'https://')) or len(_url) > 4096:
        return '', 400
    _orig_url = _url
    try:
        # Commons originals are often 5-20 MB (over the proxy limit): serve the 1280px thumbnail instead
        from deiza_mapper.images import wikimedia_thumb as _wthumb
        _url = _wthumb(_url)
    except Exception:
        pass
    try:
        _parsed = _urlparse(_url)
        if _parsed.username or _parsed.password or _parsed.port not in (None, 80, 443):
            return '', 400
        if not _is_public_host(_parsed.hostname or ''):
            return '', 400
    except Exception:
        return '', 400

    class _NoRedirect(_urlreq.HTTPRedirectHandler):
        # A public host answering with a redirect to an internal one is the classic SSRF hop
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            try:
                _nh = _urlparse(newurl).hostname or ''
                if newurl.startswith(('http://', 'https://')) and _is_public_host(_nh):
                    return _urlreq.HTTPRedirectHandler.redirect_request(self, req, fp, code, msg, headers, newurl)
            except Exception:
                pass
            return None
    _opener = _urlreq.build_opener(_NoRedirect())
    _dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'img_cache')
    _key = hashlib.md5(_url.encode()).hexdigest()
    _bin = os.path.join(_dir, _key + '.bin')
    _meta_f = os.path.join(_dir, _key + '.json')
    try:
        os.makedirs(_dir, exist_ok=True)
        if os.path.exists(_bin) and os.path.exists(_meta_f):
            try:
                with open(_meta_f) as _mf:
                    _meta = json.loads(_mf.read())
                _age = time.time() - _meta.get('ts', 0)
                if 0 < _age < 604800 and _meta.get('url') == _url:
                    with open(_bin, 'rb') as _bf:
                        _body = _bf.read()
                    _resp = make_response(_body)
                    _resp.headers['Content-Type'] = _meta.get('mime', 'application/octet-stream')
                    _resp.headers['Cache-Control'] = 'public, max-age=604800'
                    _resp.headers['Access-Control-Allow-Origin'] = '*'
                    return _resp
            except Exception:
                pass
        _req = _urlreq.Request(_url, headers={
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36',
            'Accept': 'image/avif,image/webp,image/apng,image/png,image/jpeg,image/gif,*/*;q=0.8',
            'Referer': 'https://deiza.org/',
            'Accept-Language': 'es-ES,es;q=0.9,en;q=0.8',
        })
        try:
            with _opener.open(_req, timeout=20) as _r:
                _body = _r.read(10 * 1024 * 1024 + 1)
                _mime = (_r.headers.get('Content-Type', '') or 'application/octet-stream').split(';')[0].strip()
        except Exception as _thumb_err:
            if _url == _orig_url:
                raise
            # Commons refuses a thumbnail wider than the original: retry the original file
            logger.debug(f'img-proxy thumb failed ({_thumb_err}); retrying original')
            _req.full_url = _orig_url
            with _opener.open(_req, timeout=20) as _r:
                _body = _r.read(10 * 1024 * 1024 + 1)
                _mime = (_r.headers.get('Content-Type', '') or 'application/octet-stream').split(';')[0].strip()
        if len(_body) > 10 * 1024 * 1024 or not _mime.lower().startswith('image/'):
            return '', 502
        with open(_bin, 'wb') as _bf:
            _bf.write(_body)
        with open(_meta_f, 'w') as _mf:
            _mf.write(json.dumps({'url': _url, 'mime': _mime, 'ts': time.time()}))
        try:
            _entries = os.listdir(_dir)
            if len(_entries) > 6000:
                import random as _rnd
                for _old in _rnd.sample(_entries, min(100, len(_entries))):
                    try:
                        os.remove(os.path.join(_dir, _old))
                    except Exception:
                        pass
        except Exception:
            pass
        _resp = make_response(_body)
        _resp.headers['Content-Type'] = _mime
        _resp.headers['Content-Disposition'] = 'inline'
        _resp.headers['Cache-Control'] = 'public, max-age=604800'
        _resp.headers['Access-Control-Allow-Origin'] = '*'
        return _resp
    except Exception as _e:
        logger.debug(f'img-proxy failed for {_url[:120]}: {_e}')
        return '', 502


@app.route('/api/profile', methods=['PUT'])
@login_required
def update_profile():
    """Update user name and/or avatar."""
    from models import User as _ProfileUser
    user = _ProfileUser.query.get(session.get("user_id"))
    if not user:
        return jsonify({"error": "User not found"}), 404
    
    # Handle name update
    name = request.form.get('name') or (request.json or {}).get('name') if request.content_type != 'multipart/form-data' else request.form.get('name')
    if name and name.strip():
        user.name = name.strip()[:100]
    
    # Handle avatar upload
    avatar_file = request.files.get('avatar') if request.content_type and 'multipart' in request.content_type else None
    avatar_b64 = None
    if not avatar_file:
        # Try base64 from JSON
        json_data = request.form.get('avatar_base64') or (request.json or {}).get('avatar_base64')
        if json_data:
            avatar_b64 = json_data
    
    if avatar_file or avatar_b64:
        try:
            from PIL import Image
            from io import BytesIO
            import base64
            
            if avatar_file:
                img = Image.open(avatar_file.stream)
            else:
                img_data = base64.b64decode(avatar_b64.split(',')[-1] if ',' in avatar_b64 else avatar_b64)
                img = Image.open(BytesIO(img_data))
            
            # Resize to 256x256, center crop
            img = img.convert('RGB')
            w, h = img.size
            side = min(w, h)
            left = (w - side) // 2
            top = (h - side) // 2
            img = img.crop((left, top, left + side, top + side))
            img = img.resize((256, 256), Image.LANCZOS)
            
            # Save as WebP
            import os
            # instance/ is the persistent volume (deiza-db); uploads/ lived inside the container
            # and was wiped on every redeploy. The version makes every device fetch the new photo.
            import time as _avatar_time
            avatar_dir = os.path.join(os.path.dirname(__file__), 'instance', 'avatars')
            os.makedirs(avatar_dir, exist_ok=True)
            avatar_path = os.path.join(avatar_dir, f'{user.id}.webp')
            img.save(avatar_path, 'WEBP', quality=85)
            
            user.avatar_url = f'/api/files/avatar/{user.id}.webp?v={int(_avatar_time.time())}'
        except Exception as e:
            logger.error(f'Avatar upload error: {e}')
            return jsonify({'error': 'avatar_upload_failed'}), 400
    
    db.session.commit()
    return jsonify({
        'name': user.name,
        'avatar_url': user.public_avatar_url(),
    })


@app.route('/api/files/avatar/<path:filename>')
def serve_avatar(filename):
    """Serve avatar images."""
    import os
    base = os.path.dirname(__file__)
    name = os.path.basename(filename)
    for avatar_dir in (os.path.join(base, 'instance', 'avatars'), os.path.join(base, 'uploads', 'avatars')):
        if os.path.isfile(os.path.join(avatar_dir, name)):
            return send_from_directory(avatar_dir, name, max_age=86400, mimetype='image/webp')
    return '', 404
