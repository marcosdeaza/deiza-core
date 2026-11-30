"""Identity guard (identity guard v1, 9-nov-2026): the last line of defence for "never name the provider".

Some engines introduce themselves with their vendor identity even under an explicit
identity prompt. The prompt stays the first line of defence; this rewrites, in the streamed text, the
model's self-introductions as another assistant or vendor into the Deiza identity before anything
reaches the user. Only self-references are touched ("I'm <model>", "based on <model>", "trained by <vendor>"), plus the vendor's names, so ordinary text and code pass through unchanged.

Streaming: `IdentityGuard.feed()` releases text at once, except from a word that can start one of the
phrases below (held back at most HOLD characters, so a phrase split across chunks is still caught);
`flush()` releases the rest. Rewriting is idempotent: the replacement never matches again.
"""
import os
import re

HOLD = 96          # longer than any pattern below can match
CREATOR = 'DeizaLab'

_S = r'[ \t ]'
_SP = _S + r'{1,3}'
# The vendor and model names to rewrite come from the environment (regular expressions), so no
# provider is named here. Unset, they never match and the guard lets text through unchanged.
_NEVER = r'(?!x)x'
_VENDOR = '(?:' + (os.getenv('IDENTITY_GUARD_VENDOR_RE', '').strip() or _NEVER) + ')'
_MODEL_NAME = '(?:' + (os.getenv('IDENTITY_GUARD_MODEL_RE', '').strip() or _NEVER) + ')'
# Every alternative starts with a word listed in _LEADS (that is what lets the stream release text early).
_SELF = (r"(?:soy|I'm|I’m|I am|llamo|name is|nombre es|basad[oa] en|based on|built on|powered by|"
         r"construid[oa] sobre|modelo (?:base|subyacente) es|(?:base|underlying) (?:model|LLM|language model) is|"
         r"uso el modelo|use the model|funciono con|run on)")
_MADE = (r'(?:creado|creada|desarrollado|desarrollada|entrenado|entrenada|hecho|hecha|'
         r'created|developed|trained|made|built|designed)'
         r'(?:' + _S + r'+(?:y|and)' + _S + r'+(?:creado|desarrollado|entrenado|created|developed|trained))?'
         + _S + r'+(?:por|by)')

_RULES = [
    # "soy the model", "I'm the model K3", "based on the model" -> the Deiza model
    (re.compile(r'(\b' + _SELF + r')' + _SP + r'(?:el modelo |the model |un modelo |a model )?' + _MODEL_NAME + r'\b', re.I),
     lambda m, name: m.group(1) + ' ' + name),
    # "I'm an AI assistant called the model"
    (re.compile(r"(\b(?:soy|I'm|I’m|I am)" + _SP + r'(?:un |una |an? )?(?:[\w-]+ ){0,3}?(?:asistente|assistant|modelo|model)[^.\n]{0,40}?\b'
                r'(?:llamado|called|named)' + _SP + r')' + _MODEL_NAME + r'\b', re.I),
     lambda m, name: m.group(1) + name),
    # "trained by the model AI" -> "trained by DeizaLab"
    (re.compile(r'(\b' + _MADE + r')' + _SP + r'(?:la empresa |the company )?' + _VENDOR, re.I),
     lambda m, name: m.group(1) + ' ' + CREATOR),
    # the vendor's own names, anywhere ("un modelo de the model AI" -> "un modelo de DeizaLab")
    (re.compile(_VENDOR), lambda m, name: CREATOR),
    (re.compile(r'DeizaLab' + _S + r'?AI\b'), lambda m, name: CREATOR),
]

_LEADS = ("soy", "i'm", "i’m", "i", "am", "llamo", "name", "nombre", "basado", "basada", "based", "built", "powered",
          "construido", "construida", "modelo", "model", "base", "underlying", "uso", "use", "funciono", "run",
          "creado", "creada", "desarrollado", "desarrollada", "entrenado", "entrenada", "hecho", "hecha",
          "created", "developed", "trained", "made", "designed", "deizalab")
_WORD = re.compile(r"[\w'’]+")


def rewrite(text, name='Deiza'):
    """The full-text rewrite (non-streamed answers, saved answers)."""
    if not text:
        return text
    for rx, fn in _RULES:
        text = rx.sub(lambda m: fn(m, name), text)
    return text


def _is_lead(word, at_end):
    w = word.lower()
    if w.startswith('月'):
        return True
    if w in _LEADS:
        return True
    return at_end and any(t.startswith(w) for t in _LEADS)   # a word still being written


class IdentityGuard:
    """Streaming version of `rewrite`: feed() pieces, flush() at the end of the answer or before a tool call."""

    def __init__(self, name='Deiza'):
        self.name = name or 'Deiza'
        self._pending = ''
        self.changed = False

    def _emit(self, raw):
        out = rewrite(raw, self.name)
        if out != raw:
            self.changed = True
        return out

    def feed(self, piece):
        if not piece:
            return ''
        raw = self._pending + piece
        tail = max(0, len(raw) - HOLD)
        hold = len(raw)
        for m in _WORD.finditer(raw, tail):
            if m.start() == tail and tail and raw[tail - 1].isalnum():
                continue   # the window starts mid-word: that word began earlier
            if _is_lead(m.group(), m.end() == len(raw)):
                hold = m.start()
                break
        if raw and raw[-1] in "'’" and hold == len(raw):
            hold = len(raw) - 1
        # never cut through a complete match
        for rx, _ in _RULES:
            for m in rx.finditer(raw, max(0, hold - HOLD)):
                if m.start() < hold < m.end():
                    hold = m.start()
        self._pending = raw[hold:]
        return self._emit(raw[:hold]) if hold > 0 else ''

    def flush(self):
        raw, self._pending = self._pending, ''
        return self._emit(raw)

    @property
    def pending(self):
        return bool(self._pending)


def public_name(engine_name):
    """'Solid 5.5' -> 'Deiza Solid 5.5'; already prefixed names are kept."""
    name = (engine_name or '').strip()
    if not name:
        return 'Deiza'
    return name if name.startswith('Deiza') else 'Deiza ' + name
