"""Plasma 1.0 launch switch and engine (plasma 1.0 v1, 2-dic-2026).

Plasma 1.0 sits between Liquid and Solid: extreme efficiency, a 1M-token window, tools, careful
work on real human productions (writing, design, code). It is offered in chat, Work, Deiza Code
and the public API on every plan, as `model_variant=plasma` on the Liquid tier in chat and as
`deiza-plasma-1.0` (aliases deiza-plasma, plasma) in Code and the API.

Engine (internal, never shown): API 2 (SOLID5_URL / SOLID5_KEY), the global inference profile set in
PLASMA_MODEL. The engine takes no images: a turn with an image is answered by the K3.1 twin under
the Plasma name. If the engine is slow to start writing or fails, the Liquid 6 engine answers as
Plasma, then K2.5.

PLASMA=1 / PLASMA=0 in .env force the launch on or off; otherwise it is live from PLASMA_AT.
"""
import os
from datetime import datetime, timezone

PLASMA_AT = '2026-12-02T00:00:00+01:00'
PLASMA_NAME = 'Plasma 1.0'
PLASMA_PUBLIC = 'Deiza Plasma 1.0'
PLASMA_DEFAULT_MODEL = ''
PLASMA_CONTEXT = 1048576
PLASMA_MAX_TOKENS = 32000

# Code and API ids (lowercase); the first one is the canonical id.
PLASMA_IDS = ('deiza-plasma-1.0', 'deiza-plasma-1', 'deiza-plasma', 'plasma-1.0', 'plasma-1', 'plasma')

# The engine reasons before writing and releases its answer in a few blocks: deadlines for the
# first visible output are longer than Liquid 6's.
PLASMA_USER_EFFORT = {'low': 'low', 'medium': 'medium', 'high': 'high', 'max': 'high'}
PLASMA_FIRST_OUTPUT = {'low': 12.0, 'medium': 20.0, 'high': 35.0}
PLASMA_WORK_FIRST_OUTPUT = {'low': 18.0, 'medium': 28.0, 'high': 45.0}
PLASMA_SLOW_COOLDOWN = 45.0
# plasma speed v1: Code/API rounds wait this long for the first word before the fast engine answers as Plasma
PLASMA_CODE_FIRST_OUTPUT = {'low': 20.0, 'medium': 28.0, 'high': 40.0}
PLASMA_CODE_COOLDOWN = 45.0
# Code/API effort names -> the engine's (it accepts low | medium | high)
PLASMA_CODE_EFFORT = {'low': 'low', 'medium': 'medium', 'high': 'high', 'ultra': 'high', 'max': 'high'}


def plasma_at():
    return os.getenv('PLASMA_AT', PLASMA_AT)


def plasma_enabled(now=None):
    override = os.getenv('PLASMA')
    if override is not None and override.strip() in ('0', '1'):
        return override.strip() == '1'
    if not os.getenv('SOLID_API_KEY', '').strip():
        return False
    try:
        at = datetime.fromisoformat(plasma_at())
        if at.tzinfo is None:
            return False
        current = now if now is not None else datetime.now(timezone.utc)
        return current >= at
    except (TypeError, ValueError):
        return False


def plasma_model():
    """Upstream model id of Plasma (internal; never shown)."""
    return os.getenv('PLASMA_MODEL', '').strip() or PLASMA_DEFAULT_MODEL


def is_plasma_variant(variant):
    return (variant or '') == 'plasma'


def is_plasma_id(model_id):
    return (model_id or '').strip().lower() in PLASMA_IDS


def plasma_url_key():
    url = (os.getenv('PLASMA_URL', '').strip() or os.getenv('SOLID_API_URL', '').strip()
           or '')
    key = os.getenv('PLASMA_KEY', '').strip() or os.getenv('SOLID_API_KEY', '').strip()
    return url, key


def plasma_engine(adaptive='medium', fallback=None):
    """The Plasma 1.0 engine for chat and Work, or None when the account is not configured."""
    url, key = plasma_url_key()
    if not key:
        return None
    effort = adaptive if adaptive in ('low', 'medium', 'high') else 'medium'
    return {
        'name': PLASMA_NAME,
        'url': url,
        'key': key,
        'model': plasma_model(),
        'effort': effort,
        'effort_map': dict(PLASMA_USER_EFFORT),
        'first_output_deadline': dict(PLASMA_FIRST_OUTPUT),
        'work_first_output_deadline': dict(PLASMA_WORK_FIRST_OUTPUT),
        'slow_cooldown': PLASMA_SLOW_COOLDOWN,
        # plasma speed v1: reasoning_effort=low makes this engine reason far longer; its own field is respected
        'effort_param': 'reasoning_config',
        'vision': False,
        'context_window': PLASMA_CONTEXT,
        'max_tokens': PLASMA_MAX_TOKENS,
        'connect_timeout': 6,
        'read_timeout': 240,
        'fallback': fallback,
    }


def native_effort(body):
    """plasma speed v1: move reasoning_effort into the Plasma engine's own field (in place)."""
    if isinstance(body, dict) and 'reasoning_effort' in body:
        value = body.pop('reasoning_effort')
        body['reasoning_config'] = value if value in ('low', 'medium', 'high') else 'medium'
    return body


def messages_have_image(messages):
    """True when an OpenAI-style message list carries an image (Code / API requests)."""
    for m in messages or []:
        content = m.get('content') if isinstance(m, dict) else None
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get('type') in ('image_url', 'input_image', 'image'):
                    return True
    return False
