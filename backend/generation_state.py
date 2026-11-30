"""A finishing/cancelled worker must never overwrite the next turn's live state."""
import json


def save_current(redis, key, started, ttl, payload):
    value = json.dumps(payload)
    if hasattr(redis, 'eval'):
        return redis.eval('''
            local raw = redis.call('GET', KEYS[1])
            if raw then
                local current = cjson.decode(raw)
                if tonumber(current.started_at or 0) > tonumber(ARGV[1]) then return 0 end
            end
            redis.call('SETEX', KEYS[1], ARGV[2], ARGV[3]); return 1
        ''', 1, key, started, ttl, value)
    current = json.loads(redis.get(key) or '{}')
    if float(current.get('started_at', 0)) <= started:
        redis.setex(key, ttl, value)
        return True
    return False


def clear_current(redis, key, started):
    if hasattr(redis, 'eval'):
        return redis.eval('''
            local raw = redis.call('GET', KEYS[1])
            if not raw then return 0 end
            if tonumber(cjson.decode(raw).started_at or 0) > tonumber(ARGV[1]) then return 0 end
            return redis.call('DEL', KEYS[1])
        ''', 1, key, started)
    current = json.loads(redis.get(key) or '{}')
    if float(current.get('started_at', 0)) <= started:
        redis.delete(key)
