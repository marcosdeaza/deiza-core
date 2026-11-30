"""Liquid 6 launch switch and engine (liquid 6 k3 v1: launched 9-nov-2026, ahead of the planned 13-nov).

Lineup once Liquid 6 is live (chat, Work, Deiza Code and the public API):
  Liquid 6   -> the model K3 on API 2 (SOLID5_URL / SOLID5_KEY), the only model on that engine since Solid 5.5
                moved to K3.1. LIQUID6_URL / LIQUID6_KEY / LIQUID6_MODEL override it. The API 3 engine
                planned first (Free Intelligence) no longer answers and is not used.
                Bounded first answer: if it has not started writing within the effort's deadline, the
                Liquid 5.5 engine answers instead, so a slow region never leaves the chat thinking.
  Liquid 5.5 -> the engine Liquid 5.1 used (K2.5, API 1), in More models. Liquid 5.1 is retired and
                its saved selections land on Liquid 5.5.
Before the launch nothing changes (Liquid 5.5 on K3, Liquid 5.1 on K2.5), except for the user ids in
LIQUID6_EARLY_FILE, who get the new lineup already (for checks before launch day).

Engine and provider names are internal details: never shown to users.
"""
import os
import time
from contextvars import ContextVar
from datetime import datetime, timezone

# Brought forward by Marcos on 9-nov-2026 (it was 13-nov 00:00 Madrid): live from this deploy on.
LIQUID6_AT = '2026-11-09T00:00:00+01:00'

_EARLY_FILE = os.getenv('LIQUID6_EARLY_FILE', '/app/instance/liquid6_early_users')
_early_cache = {'at': 0.0, 'mtime': None, 'ids': frozenset()}
_request_early = ContextVar('liquid6_early', default=False)


def liquid6_early_users():
    """User ids (comma or newline separated) with Liquid 6 before the launch. Read every 15 s, no restart."""
    now = time.monotonic()
    if now - _early_cache['at'] < 15:
        return _early_cache['ids']
    _early_cache['at'] = now
    try:
        st = os.stat(_EARLY_FILE)
        if st.st_mtime != _early_cache['mtime']:
            with open(_EARLY_FILE, encoding='utf-8') as fh:
                ids = frozenset(t.strip() for t in fh.read().replace('\n', ',').split(',') if t.strip())
            _early_cache.update(mtime=st.st_mtime, ids=ids)
    except OSError:
        _early_cache.update(mtime=None, ids=frozenset())
    return _early_cache['ids']


def set_request_user(user_id):
    """Once per request (before_request); helper threads of that request copy the context."""
    _request_early.set(user_id is not None and str(user_id) in liquid6_early_users())


def liquid6_at():
    return os.getenv('LIQUID6_AT', LIQUID6_AT)


def liquid6_public(now=None):
    """The launch itself, ignoring early access. LIQUID6=1 / LIQUID6=0 in .env force it on or off."""
    override = os.getenv('LIQUID6')
    if override is not None and override.strip() in ('0', '1'):
        return override.strip() == '1'
    try:
        at = datetime.fromisoformat(liquid6_at())
        if at.tzinfo is None:
            return False
        current = now if now is not None else datetime.now(timezone.utc)
        return current >= at
    except (TypeError, ValueError):
        return False


def liquid6_enabled(now=None):
    """Liquid 6 for this request: launched, or the requesting user has early access."""
    if liquid6_public(now):
        return True
    if os.getenv('LIQUID6', '').strip() == '0':
        return False
    return now is None and _request_early.get()


def liquid_generation(model, variant=None):
    """Public Liquid generation that answers a request ('6', '5.5', '5.1', '4.5'), None if not Liquid."""
    if model not in ('liquid', 'pro'):
        return None
    if variant == 'liquid45':
        return '4.5'
    if variant == 'free51':
        return '5.1'   # plans v4: Free mode
    if liquid6_enabled():
        return '5.5' if variant in ('liquid55', 'liquid51') else '6'
    from liquid55_launch import liquid55_enabled
    if variant == 'liquid51' or not liquid55_enabled():
        return '5.1'
    return '5.5'


# Effort: the automatic choice is the chat's adaptive level. K3 streams its reasoning (shown as progress
# steps) and starts writing in ~2.5 s, so the user's level is passed as is; the deadline only catches an
# engine that stalls or is saturated before its first visible word.
LIQUID6_USER_EFFORT = {'low': 'low', 'high': 'high', 'max': 'high'}
LIQUID6_FIRST_OUTPUT = {'low': 20.0, 'medium': 35.0, 'high': 60.0}       # chat, seconds
LIQUID6_WORK_FIRST_OUTPUT = {'low': 25.0, 'medium': 45.0, 'high': 75.0}  # one Work round, seconds
LIQUID6_SLOW_COOLDOWN = 20.0   # after a missed deadline the next requests go straight to the fallback

LIQUID6_DEFAULT_MODEL = ''


def liquid6_model():
    """Upstream model id of Liquid 6 (internal; never shown)."""
    return os.getenv('LIQUID6_MODEL', '').strip() or LIQUID6_DEFAULT_MODEL


def liquid6_engine(adaptive='medium', fallback=None):
    """The Liquid 6 engine (K3 on API 2), or None when that account is not configured."""
    key = os.getenv('LIQUID6_KEY', '').strip() or os.getenv('SOLID_API_KEY', '').strip()
    if not key:
        return None
    effort = adaptive if adaptive in ('low', 'medium', 'high') else 'medium'
    return {
        'name': 'Liquid 6',
        'url': (os.getenv('LIQUID6_URL', '').strip() or os.getenv('SOLID_API_URL', '').strip()
                or ''),
        'key': key,
        'model': liquid6_model(),
        'effort': effort,
        'effort_map': dict(LIQUID6_USER_EFFORT),
        'first_output_deadline': dict(LIQUID6_FIRST_OUTPUT),
        'work_first_output_deadline': dict(LIQUID6_WORK_FIRST_OUTPUT),
        'slow_cooldown': LIQUID6_SLOW_COOLDOWN,
        'vision': True,
        # Liquid 6 keeps the 256K window it was announced with (K3 itself takes 1,048,576; that stays Solid's).
        'context_window': 256000,
        'max_tokens': 32000,
        'connect_timeout': 6,
        'read_timeout': 180,
        'fallback': fallback,
    }


def first_output_deadline(engine, work=False):
    """Seconds allowed before the first visible output for this engine and its current effort, or None."""
    table = (engine or {}).get('work_first_output_deadline' if work else 'first_output_deadline')
    if not table:
        return None
    return table.get(engine.get('effort') or 'low', table.get('low'))


def cache_key(engine, system_text):
    """Stable prompt-cache key: same system prompt prefix -> same key."""
    prefix = (engine or {}).get('cache_key_prefix')
    if not prefix:
        return None
    import hashlib
    return prefix + hashlib.sha256((system_text or '')[:6000].encode('utf-8', 'ignore')).hexdigest()[:20]


class FirstOutputGuard:
    """Closes a streaming response when no visible output arrived in time.

    A blocking read never sees a deadline while the engine keeps the connection open with keep-alive
    comments, so a timer closes the response from outside; the reader then fails and the caller hands
    the turn to the fallback. `mark()` on the first text or tool call disarms it."""

    def __init__(self, resp, seconds, started=None):
        import threading
        self.fired = False
        self._done = False
        self._resp = resp
        remaining = max(0.5, seconds - (time.monotonic() - started if started else 0.0))
        self._timer = threading.Timer(remaining, self._fire)
        self._timer.daemon = True
        self._timer.start()

    def _fire(self):
        if self._done:
            return
        self.fired = True
        # A plain close() does not always wake a thread blocked in recv(); shutting the socket down does.
        import socket
        raw = getattr(self._resp, 'raw', None)
        for sock in (getattr(getattr(raw, '_connection', None), 'sock', None),
                     getattr(getattr(getattr(getattr(raw, '_fp', None), 'fp', None), 'raw', None), '_sock', None)):
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except Exception:
                    pass
        try:
            self._resp.close()
        except Exception:
            pass

    def mark(self):
        if not self._done:
            self._done = True
            self._timer.cancel()

    cancel = mark
