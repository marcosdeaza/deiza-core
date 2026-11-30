"""Converse transport with the small requests.Response subset Deiza consumes.

Only this opt-in transport changes. Existing OpenAI engines retain their own
HTTP clients, message history, tool executor and metering.
"""
import base64
import hashlib
import json
from io import BytesIO
import threading
import time
import uuid
from gas55 import product_system
from gas55 import normalize_gas55_effort, GAS55_THINKING_BUDGETS
from gas55_continuity import pack_native_content, unpack_native_content

_CLIENTS = {}
_LOCK = threading.Lock()
_FINISH = {'end_turn': 'stop', 'tool_use': 'tool_calls', 'max_tokens': 'length',
           'stop_sequence': 'stop', 'guardrail_intervened': 'content_filter',
           'content_filtered': 'content_filter'}


def _client(engine):
    # Each cached client owns its bearer hook; no global cloud env changes and no
    # accidental use of another account's default credential chain.
    token = engine['key']
    cache_key = (engine['region'], hashlib.sha256(token.encode()).digest(), engine.get('read_timeout', 90))
    with _LOCK:
        if cache_key not in _CLIENTS:
            import boto3
            from botocore import UNSIGNED
            from botocore.config import Config
            client = boto3.Session().client(
                engine['service'], region_name=engine['region'],
                config=Config(signature_version=UNSIGNED, connect_timeout=10,
                              read_timeout=engine.get('read_timeout', 90),
                              retries={'total_max_attempts': 2, 'mode': 'adaptive'}))

            def bearer(request, **_):
                request.headers['Authorization'] = 'Bearer ' + token

            client.meta.events.register(f"before-send.{engine['service']}.*", bearer)
            _CLIENTS[cache_key] = client
        return _CLIENTS[cache_key]


def _blocks(content, role):
    if content is None:
        return []
    if isinstance(content, str):
        return [{'text': content}] if content.strip() else []
    if not isinstance(content, list):
        raise ValueError('Unsupported message content')
    out = []
    for part in content:
        if part.get('type') == 'text':
            if part.get('text', '').strip():
                out.append({'text': part['text']})
        elif part.get('type') == 'image_url':
            if role != 'user':
                raise ValueError('Images must belong to user messages')
            image = part.get('image_url') or {}
            url = image.get('url') if isinstance(image, dict) else image
            if not isinstance(url, str) or not url.startswith('data:image/'):
                raise ValueError('GAS 5.5 images must be validated inline data URLs')
            try:
                header, data = url.split(',', 1)
                fmt = header.split(';', 1)[0].split('/', 1)[1]
                fmt = 'jpeg' if fmt == 'jpg' else fmt
                raw = base64.b64decode(data, validate=True)
            except (ValueError, TypeError) as exc:
                raise ValueError('Invalid image data URL') from exc
            if fmt not in ('png', 'jpeg', 'gif', 'webp') or ';base64' not in header:
                raise ValueError('Unsupported image format')
            fmt, raw = _validated_image(fmt, raw)
            out.append({'image': {'format': fmt, 'source': {'bytes': raw}}})
        else:
            raise ValueError('Unsupported content block')
    return out


def _validated_image(fmt, raw):
    """Preserve ordinary uploads; bound and downscale oversized native inputs.

    Only already supplied bytes are decoded. No network, no files, no global
    Pillow changes. A 40 MP decode ceiling bounds memory before pixel loading.
    """
    if not raw or len(raw) > 10 * 1024 * 1024:
        raise ValueError('Image is empty or exceeds the upload limit')
    from PIL import Image, UnidentifiedImageError
    try:
        with Image.open(BytesIO(raw)) as image:
            width, height = image.size
            if width < 1 or height < 1 or width * height > 40000000:
                raise ValueError('Image dimensions exceed the safe decode limit')
            actual = (image.format or '').lower()
            if actual != fmt:
                raise ValueError('Image format does not match its media type')
            image.load()
            if len(raw) <= 3750000 and width <= 8000 and height <= 8000:
                return fmt, raw
            # Keep legible screenshots, avoid upscaling, and reserve headroom
            # below the endpoint's 3.75 MB per-image limit.
            image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            if image.mode in ('RGBA', 'LA') or 'transparency' in image.info:
                alpha = image.convert('RGBA')
                normalized = Image.new('RGB', image.size, 'white')
                normalized.paste(alpha, mask=alpha.getchannel('A'))
            else:
                normalized = image.convert('RGB')
            for quality in (85, 70, 55):
                buffer = BytesIO()
                normalized.save(buffer, format='JPEG', quality=quality, optimize=True)
                encoded = buffer.getvalue()
                if len(encoded) <= 3750000:
                    return 'jpeg', encoded
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError('Invalid or unsafe image') from exc
    raise ValueError('Image cannot fit the native image limit')


def thinking_plan(payload, engine):
    """Keep the current tool turn's thinking stable and reserve answer tokens."""
    level = normalize_gas55_effort(payload.get('reasoning_effort') or engine.get('effort'))
    maximum = min(max(1, int(payload.get('max_tokens') or engine.get('max_tokens', 4096))),
                  engine.get('max_tokens', 4096))
    target = GAS55_THINKING_BUDGETS[level]
    source = payload.get('messages') or []
    last_user = max((i for i, m in enumerate(source) if m.get('role') == 'user'), default=-1)
    current_tools = [m for m in source[last_user + 1:] if m.get('role') == 'assistant' and m.get('tool_calls')]
    saved = {m['_deiza_thinking_budget'] for m in current_tools if '_deiza_thinking_budget' in m}
    if len(saved) > 1:
        raise ValueError('Inconsistent reasoning settings in the current tool continuation')
    if current_tools and saved:
        if any('_deiza_native_content' not in m for m in current_tools):
            raise ValueError('Reasoning continuation unavailable; start a new user turn')
        target = saved.pop()  # Effort changes apply after this tool turn ends.
        if not isinstance(target, int) or target not in range(0, 8193):
            raise ValueError('Invalid saved reasoning budget')
        # A newly selected low setting cannot lower the active turn's budget.
        # Respect an explicit caller maximum; otherwise preserve answer room.
        cap = max(engine.get('max_tokens', 4096), target + 4096 if target else 4096)
        maximum = min(max(1, int(payload.get('max_tokens') or cap)), cap)
    elif current_tools and target:
        raise ValueError('Reasoning continuation unavailable; start a new user turn')
    if target:
        choice = payload.get('tool_choice', 'auto')
        if payload.get('tools') and choice not in ('auto', 'none'):
            raise ValueError("Extended reasoning supports tool_choice='auto' or 'none'; remove forced tool choice")
        if maximum < 1536:
            raise ValueError('Extended reasoning requires max_tokens >= 1536, including answer capacity')
        if saved or current_tools:
            if target > maximum - 512:
                raise ValueError('max_tokens is too small for this saved reasoning continuation')
        target = min(target, maximum - 512)
        if target < 1024:
            raise ValueError('Extended reasoning requires at least 1024 thinking tokens')
    return maximum, target


def build_request(payload, engine):
    """OpenAI messages/tool schemas -> Converse; no caller-owned data mutation."""
    systems, messages = [], []
    for message in payload.get('messages', []):
        role = message.get('role')
        if role in ('system', 'developer'):
            systems.extend(b['text'] for b in _blocks(message.get('content'), 'system'))
            continue
        if role == 'tool':
            call_id = message.get('tool_call_id')
            if not call_id:
                raise ValueError('Tool result requires tool_call_id')
            content = message.get('content')
            if not isinstance(content, str):
                content = json.dumps(content, ensure_ascii=False)
            blocks = [{'toolResult': {'toolUseId': call_id,
                       'content': [{'text': content or '(empty tool result)'}]}}]
            role = 'user'
        elif role in ('user', 'assistant'):
            if role == 'assistant' and message.get('_deiza_native_content'):
                native = unpack_native_content(message['_deiza_native_content'])
                for block in native:
                    tool = block.get('toolUse')
                    if tool and 'type' in tool and tool['type'] is None:
                        # Optional null output fields must be omitted from SDK
                        # input parameters; signed reasoning remains untouched.
                        tool.pop('type')
                messages.append({'role': 'assistant', 'content': native})
                continue
            blocks = _blocks(message.get('content'), role)
            for call in message.get('tool_calls') or []:
                if role != 'assistant':
                    raise ValueError('Only assistants can request tools')
                fn = call['function']
                args = json.loads(fn.get('arguments') or '{}')
                if not isinstance(args, dict):
                    raise ValueError('Tool arguments must be a JSON object')
                blocks.append({'toolUse': {'toolUseId': call['id'],
                               'name': fn['name'], 'input': args}})
        else:
            raise ValueError('Unsupported message role')
        if blocks:
            if messages and messages[-1]['role'] == role:
                messages[-1]['content'].extend(blocks)
            else:
                messages.append({'role': role, 'content': blocks})
    if not messages or messages[0]['role'] != 'user':
        raise ValueError('Conversation must start with a user message')
    max_tokens, thinking_budget = thinking_plan(payload, engine)
    request = {'modelId': engine['model'], 'system': [{'text': product_system(systems)}],
               'messages': messages, 'inferenceConfig': {'maxTokens': max_tokens}}
    if thinking_budget:
        request['inferenceConfig']['temperature'] = 1
        request['additionalModelRequestFields'] = {'thinking': {'type': 'enabled', 'budget_tokens': thinking_budget}}
    elif payload.get('temperature') is not None:
        request['inferenceConfig']['temperature'] = max(0., min(float(payload['temperature']), 1.))
    stop = payload.get('stop')
    if stop:
        request['inferenceConfig']['stopSequences'] = [stop] if isinstance(stop, str) else stop
    choice = payload.get('tool_choice', 'auto')
    has_tool_history = any(m.get('tool_calls') or m.get('role') == 'tool' for m in payload.get('messages', []))
    if payload.get('tools') and (choice != 'none' or has_tool_history):
        specs = []
        for tool in payload['tools']:
            if tool.get('type') != 'function':
                raise ValueError('Only function tools are supported')
            fn = tool['function']
            spec = {'name': fn['name'], 'inputSchema': {'json': fn.get('parameters') or {'type': 'object', 'properties': {}}}}
            if fn.get('description'):
                spec['description'] = fn['description']
            specs.append({'toolSpec': spec})
        request['toolConfig'] = {'tools': specs}
        if choice in ('auto', 'required'):
            request['toolConfig']['toolChoice'] = {'auto' if choice == 'auto' else 'any': {}}
        elif isinstance(choice, dict) and choice.get('type') == 'function':
            request['toolConfig']['toolChoice'] = {'tool': {'name': choice['function']['name']}}
        elif choice == 'none':
            request.setdefault('additionalModelRequestFields', {})['tool_choice'] = {'type': 'none'}
        else:
            raise ValueError('Unsupported tool choice')
        if payload.get('parallel_tool_calls') is False and choice != 'none':
            # Converse has no native disable-parallel field. Its provider
            # extension accepts the full tool_choice object. Include
            # the type; only disable_parallel_tool_use is invalid on some models.
            native_choice = {'disable_parallel_tool_use': True}
            if isinstance(choice, dict):
                native_choice.update(type='tool', name=choice['function']['name'])
            else:
                native_choice['type'] = 'any' if choice == 'required' else 'auto'
            request['toolConfig'].pop('toolChoice', None)
            request.setdefault('additionalModelRequestFields', {})['tool_choice'] = native_choice
    return request


def _usage(usage):
    cached = usage.get('cacheReadInputTokens', 0)
    written = usage.get('cacheWriteInputTokens', 0)
    prompt = usage.get('inputTokens', 0) + cached + written
    output = usage.get('outputTokens', 0)
    return {'prompt_tokens': prompt, 'completion_tokens': output,
            'total_tokens': prompt + output,
            'prompt_tokens_details': {'cached_tokens': cached,
                                     'cache_creation_tokens': written}}


class OpenAIResponse:
    """Only methods consumed by ai_service/app/work_agent, backed by Converse."""
    status_code = 200
    text = ''
    encoding = 'utf-8'

    def __init__(self, response, model, streaming, thinking_budget=0):
        self.response, self.model, self.streaming = response, model, streaming
        self.id = 'chatcmpl-' + uuid.uuid4().hex
        self.created = int(time.time())
        self.thinking_budget = thinking_budget
        self.native_content = None
        self._native_blocks = {}
        self._native_args = {}
        self._thinking_progress_at = -1.0
        self.reported_usage = {}
        self.non_retryable = False
        self.error_code = None
        self.upstream_status = 200
        if not streaming and response.get('stopReason') in ('end_turn', 'tool_use'):
            self.native_content = unpack_native_content(pack_native_content(response['output']['message']['content']))

    def close(self):
        stream = self.response.get('stream')
        if hasattr(stream, 'close'):
            stream.close()

    def _chunk(self, delta=None, finish=None, usage=None):
        result = {'id': self.id, 'object': 'chat.completion.chunk',
                  'created': self.created, 'model': self.model,
                  'choices': [{'index': 0, 'delta': delta or {}, 'finish_reason': finish}]}
        if usage is not None:
            result['usage'] = _usage(usage)
        return result

    def iter_lines(self, chunk_size=1, decode_unicode=False):
        terminal = False
        indices = {}
        for event in self.response['stream']:
            chunk = None
            if any(key.endswith('Exception') for key in event):
                raise RuntimeError('GAS 5.5 upstream stream interrupted')
            if 'messageStart' in event:
                chunk = self._chunk({'role': 'assistant'})
            elif 'contentBlockStart' in event:
                start = event['contentBlockStart']
                tool = start.get('start', {}).get('toolUse')
                if tool:
                    index = indices.setdefault(start['contentBlockIndex'], len(indices))
                    chunk = self._chunk({'tool_calls': [{'index': index,
                        'id': tool['toolUseId'], 'type': 'function',
                        'function': {'name': tool['name'], 'arguments': ''}}]})
                    self._native_blocks[start['contentBlockIndex']] = {'toolUse': dict(tool)}
                    self._native_args[start['contentBlockIndex']] = ''
            elif 'contentBlockDelta' in event:
                block = event['contentBlockDelta']
                delta = block['delta']
                if 'text' in delta:
                    chunk = self._chunk({'content': delta['text']})
                    native = self._native_blocks.setdefault(block['contentBlockIndex'], {'text': ''})
                    native['text'] += delta['text']
                elif 'toolUse' in delta:
                    if block['contentBlockIndex'] not in indices:
                        raise RuntimeError('Tool delta arrived without tool start')
                    chunk = self._chunk({'tool_calls': [{'index': indices[block['contentBlockIndex']],
                           'function': {'arguments': delta['toolUse'].get('input', '')}}]})
                    self._native_args[block['contentBlockIndex']] += delta['toolUse'].get('input', '')
                    if 'type' in delta['toolUse']:
                        self._native_blocks[block['contentBlockIndex']]['toolUse']['type'] = delta['toolUse']['type']
                elif 'reasoningContent' in delta:
                    reasoning = delta['reasoningContent']
                    native = self._native_blocks.setdefault(block['contentBlockIndex'], {'reasoningContent': {}})['reasoningContent']
                    if 'redactedContent' in reasoning:
                        native['redactedContent'] = native.get('redactedContent', b'') + reasoning['redactedContent']
                    else:
                        signed = native.setdefault('reasoningText', {'text': '', 'signature': ''})
                        signed['text'] += reasoning.get('text', '')
                        signed['signature'] += reasoning.get('signature', '')
                    if time.monotonic() - self._thinking_progress_at >= 5:
                        self._thinking_progress_at = time.monotonic()
                        chunk = self._chunk({'_deiza_thinking': True})
            elif 'messageStop' in event:
                reason = event['messageStop']['stopReason']
                if reason not in _FINISH:
                    raise RuntimeError('Unsupported GAS 5.5 stop reason')
                terminal = True
                if reason in ('end_turn', 'tool_use'):
                    try:
                        for index, raw in self._native_args.items():
                            self._native_blocks[index]['toolUse']['input'] = json.loads(raw or '{}')
                        self.native_content = unpack_native_content(pack_native_content([self._native_blocks[i] for i in sorted(self._native_blocks)]))
                    except (ValueError, TypeError, KeyError):
                        self.non_retryable = True
                        self.error_code = 'upstream_protocol_error'
                if not self.non_retryable:
                    chunk = self._chunk(finish=_FINISH[reason])
            elif 'metadata' in event:
                self.reported_usage = _usage(event['metadata'].get('usage', {}))
                chunk = self._chunk(usage=event['metadata'].get('usage', {}))
                if self.non_retryable:
                    chunk['error'] = {'message': 'The response could not be completed',
                                      'type': self.error_code, 'non_retryable': True}
            if chunk is not None:
                line = 'data: ' + json.dumps(chunk, ensure_ascii=False)
                yield line if decode_unicode else line.encode('utf-8')
        if not terminal:
            raise RuntimeError('GAS 5.5 stream ended without a terminal event')
        if self.non_retryable and not self.reported_usage:
            chunk = self._chunk()
            chunk['error'] = {'message': 'The response could not be completed',
                              'type': self.error_code, 'non_retryable': True}
            line = 'data: ' + json.dumps(chunk)
            yield line if decode_unicode else line.encode('utf-8')
        yield 'data: [DONE]' if decode_unicode else b'data: [DONE]'

    def json(self):
        if self.streaming:
            raise ValueError('Cannot aggregate a streaming response with json()')
        text, calls = [], []
        for block in self.response['output']['message']['content']:
            if 'text' in block:
                text.append(block['text'])
            elif 'toolUse' in block:
                tool = block['toolUse']
                calls.append({'id': tool['toolUseId'], 'type': 'function',
                              'function': {'name': tool['name'], 'arguments': json.dumps(tool['input'])}})
        message = {'role': 'assistant', 'content': ''.join(text) or None}
        if calls:
            message['tool_calls'] = calls
        finish = _FINISH.get(self.response.get('stopReason'))
        if finish is None:
            raise RuntimeError('Unsupported GAS 5.5 stop reason')
        return {'id': self.id, 'created': self.created, 'object': 'chat.completion',
                'model': self.model, 'usage': _usage(self.response.get('usage', {})),
                'choices': [{'index': 0, 'message': message, 'finish_reason': finish}]}


class ErrorResponse:
    encoding = 'utf-8'

    def __init__(self, status, error_code=None, usage=None, non_retryable=False, upstream_status=None):
        self.status_code = status
        self.text = 'GAS 5.5 upstream request rejected'
        self.error_code = error_code
        self.reported_usage = usage or {}
        self.non_retryable = non_retryable
        self.upstream_status = upstream_status

    def close(self):
        pass


def open_response(payload, engine, client=None):
    """Real calls only occur when explicitly used by an enabled application."""
    try:
        request = build_request(payload, engine)
        _, thinking_budget = thinking_plan(payload, engine)
    except (ValueError, TypeError, KeyError):
        return ErrorResponse(400, error_code='invalid_request')
    if client is None:
        client = _client(engine)
    from botocore.exceptions import ClientError
    try:
        streaming = bool(payload.get('stream'))
        response = client.converse_stream(**request) if streaming else client.converse(**request)
    except ClientError as exc:
        # Preserve status for existing retry/cooldown policy; never log secrets
        # or raw provider messages through the user-facing proxy.
        status = exc.response.get('ResponseMetadata', {}).get('HTTPStatusCode', 503)
        return ErrorResponse(status, error_code=exc.response.get('Error', {}).get('Code'), upstream_status=status)
    try:
        return OpenAIResponse(response, engine['model'], streaming, thinking_budget)
    except (ValueError, TypeError, KeyError):
        # Generation already happened. Preserve its reported cost and prevent
        # a local shape error from triggering another paid generation.
        return ErrorResponse(502, error_code='upstream_protocol_error',
                             usage=_usage(response.get('usage', {})),
                             non_retryable=True, upstream_status=200)
