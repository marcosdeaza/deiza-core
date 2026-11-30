"""Private, bounded replay state for a completed GAS 5.5 assistant tool turn.

Provider reasoning stays out of the public OpenAI message contract. Callers must
only store a native assistant message after its response has completed normally.
The restore function discards client-supplied private fields before consulting
trusted server state. Nothing in this module logs prompts, signatures or keys.
"""
import base64
import binascii
from collections import OrderedDict
import hashlib
import json
import math
import threading
import time


_TTL_SECONDS = 6 * 60 * 60
_MAX_ENTRIES = 128
_MAX_BYTES = 16 * 1024 * 1024
_BINARY_KEY = '__deiza_bytes_b64__'
_PRIVATE_FIELDS = ('_deiza_native_content', '_deiza_thinking_budget')
_MEMORY = OrderedDict()
_MEMORY_BYTES = 0
_LOCK = threading.Lock()


def _json_copy(value):
    """Copy only JSON values; reject non-finite numbers and arbitrary objects."""
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _native_content(content, packing):
    if not isinstance(content, list):
        raise ValueError('Native content must be a list')
    out = []
    for block in content:
        if not isinstance(block, dict) or len(block) != 1:
            raise ValueError('Native content blocks must have one member')
        if 'text' in block:
            if not isinstance(block['text'], str):
                raise ValueError('Native text must be a string')
            out.append({'text': block['text']})
        elif 'toolUse' in block:
            tool = block['toolUse']
            if (not isinstance(tool, dict)
                    or not {'toolUseId', 'name', 'input'}.issubset(tool)
                    or set(tool) - {'toolUseId', 'name', 'input', 'type'}
                    or not isinstance(tool['toolUseId'], str) or not tool['toolUseId']
                    or not isinstance(tool['name'], str) or not tool['name']
                    or not isinstance(tool['input'], dict)):
                raise ValueError('Invalid native tool-use block')
            if 'type' in tool and tool['type'] is not None and (not isinstance(tool['type'], str) or not tool['type']):
                raise ValueError('Invalid native tool-use type')
            out.append({'toolUse': _json_copy(tool)})
        elif 'reasoningContent' in block:
            reasoning = block['reasoningContent']
            if not isinstance(reasoning, dict) or len(reasoning) != 1:
                raise ValueError('Reasoning content must have one member')
            if 'reasoningText' in reasoning:
                signed = reasoning['reasoningText']
                if (not isinstance(signed, dict) or set(signed) != {'text', 'signature'}
                        or not isinstance(signed['text'], str)
                        or not isinstance(signed['signature'], str) or not signed['signature']):
                    raise ValueError('Invalid signed reasoning block')
                out.append({'reasoningContent': {'reasoningText': dict(signed)}})
            elif 'redactedContent' in reasoning:
                raw = reasoning['redactedContent']
                if packing:
                    if not isinstance(raw, (bytes, bytearray)):
                        raise ValueError('Redacted native content must be bytes')
                    value = {_BINARY_KEY: base64.b64encode(bytes(raw)).decode('ascii')}
                else:
                    if (not isinstance(raw, dict) or set(raw) != {_BINARY_KEY}
                            or not isinstance(raw[_BINARY_KEY], str)):
                        raise ValueError('Invalid redacted content encoding')
                    try:
                        value = base64.b64decode(raw[_BINARY_KEY], validate=True)
                    except (ValueError, binascii.Error) as exc:
                        raise ValueError('Invalid redacted content encoding') from exc
                out.append({'reasoningContent': {'redactedContent': value}})
            else:
                raise ValueError('Unsupported reasoning content')
        else:
            raise ValueError('Unsupported native assistant content')
    return out


def pack_native_content(content):
    """Return an independent JSON-safe copy of native assistant blocks."""
    return _native_content(content, packing=True)


def unpack_native_content(content):
    """Validate packed blocks and return an independent native copy with bytes."""
    return _native_content(content, packing=False)


def _key(user_id, model, assistant):
    if user_id is None or not isinstance(model, str) or not model:
        raise ValueError('Continuation requires a user and model')
    if not isinstance(assistant, dict) or assistant.get('role') != 'assistant':
        raise ValueError('Continuation requires an assistant message')
    identity = {'content': assistant.get('content'),
                'tool_calls': assistant.get('tool_calls') or []}
    serialized = json.dumps(identity, sort_keys=True, separators=(',', ':'),
                            ensure_ascii=False, allow_nan=False)
    principal = hashlib.sha256(str(user_id).encode('utf-8')).hexdigest()
    model_hash = hashlib.sha256(model.encode('utf-8')).hexdigest()
    digest = hashlib.sha256(serialized.encode('utf-8')).hexdigest()
    return 'deiza:gas55:continuation:v1:' + principal + ':' + model_hash + ':' + digest


def _drop(key):
    global _MEMORY_BYTES
    removed = _MEMORY.pop(key, None)
    if removed is not None:
        _MEMORY_BYTES -= removed[2]


def _prune(now):
    for key, entry in list(_MEMORY.items()):
        if entry[0] <= now:
            _drop(key)


def _memory_put(key, serialized):
    global _MEMORY_BYTES
    size = len(key.encode('utf-8')) + len(serialized.encode('utf-8'))
    with _LOCK:
        now = time.monotonic()
        _prune(now)
        _drop(key)
        if size > _MAX_BYTES or _MAX_ENTRIES < 1:
            return False
        while _MEMORY and (len(_MEMORY) >= _MAX_ENTRIES
                           or _MEMORY_BYTES + size > _MAX_BYTES):
            _drop(next(iter(_MEMORY)))
        _MEMORY[key] = (now + _TTL_SECONDS, serialized, size)
        _MEMORY_BYTES += size
    return True


def _memory_get(key):
    with _LOCK:
        _prune(time.monotonic())
        entry = _MEMORY.get(key)
        if entry is None:
            return None
        _MEMORY.move_to_end(key)
        return entry[1]


def _decode_record(serialized):
    if isinstance(serialized, bytes):
        serialized = serialized.decode('utf-8')
    if not isinstance(serialized, str) or len(serialized.encode('utf-8')) > _MAX_BYTES:
        raise ValueError('Invalid continuation record')
    record = json.loads(serialized)
    if not isinstance(record, dict) or record.get('version') != 1:
        raise ValueError('Invalid continuation version')
    expiry = record.get('expires_at')
    budget = record.get('thinking_budget')
    if (isinstance(expiry, bool) or not isinstance(expiry, (int, float))
            or not math.isfinite(expiry) or expiry <= time.time()
            or isinstance(budget, bool) or not isinstance(budget, int) or budget < 0):
        raise ValueError('Invalid or expired continuation record')
    # This validates the full native shape, not just its JSON envelope. Repack
    # ensures no shared mutable data escapes and no raw bytes reach OpenAI JSON.
    packed = pack_native_content(unpack_native_content(record['native_content']))
    return packed, budget


def store_continuation(user_id, model, assistant, native_content, thinking_budget,
                       redis_client=None):
    """Best-effort store of caller-confirmed complete native assistant content.

    Return whether at least one trusted server cache accepted the record. Redis
    failures never prevent the bounded per-process fallback from working.
    """
    try:
        if (isinstance(thinking_budget, bool) or not isinstance(thinking_budget, int)
                or thinking_budget < 0):
            return False
        key = _key(user_id, model, assistant)
        record = {'version': 1, 'expires_at': time.time() + _TTL_SECONDS,
                  'native_content': pack_native_content(native_content),
                  'thinking_budget': thinking_budget}
        serialized = json.dumps(record, ensure_ascii=False, separators=(',', ':'),
                                allow_nan=False)
        if len(serialized.encode('utf-8')) + len(key.encode('utf-8')) > _MAX_BYTES:
            return False
    except (ValueError, TypeError, KeyError, OverflowError):
        return False
    saved = _memory_put(key, serialized)
    if redis_client is not None:
        try:
            redis_client.setex(key, _TTL_SECONDS, serialized)
            saved = True
        except Exception:
            pass
    return saved


def restore_continuations(messages, user_id, model, redis_client=None):
    """Attach trusted replay state in place only within the current tool turn.

    A real user message starts a new turn; role='tool' messages do not. All
    incoming private fields are stripped before lookup, including on messages
    that are not candidates. Missing state stays missing for transport to reject.
    """
    if not isinstance(messages, list):
        return 0
    last_user = None
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        for field in _PRIVATE_FIELDS:
            message.pop(field, None)
        if message.get('role') == 'user':
            last_user = index
    if last_user is None:
        return 0
    restored = 0
    for assistant in messages[last_user + 1:]:
        if (not isinstance(assistant, dict) or assistant.get('role') != 'assistant'
                or not isinstance(assistant.get('tool_calls'), list)
                or not assistant['tool_calls']):
            continue
        try:
            key = _key(user_id, model, assistant)
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
        sources = []
        if redis_client is not None:
            try:
                sources.append(redis_client.get(key))
            except Exception:
                pass
        sources.append(_memory_get(key))
        for serialized in sources:
            if serialized is None:
                continue
            try:
                packed, budget = _decode_record(serialized)
            except (ValueError, TypeError, KeyError, OverflowError, UnicodeError):
                continue
            assistant['_deiza_native_content'] = packed
            assistant['_deiza_thinking_budget'] = budget
            restored += 1
            break
    return restored
