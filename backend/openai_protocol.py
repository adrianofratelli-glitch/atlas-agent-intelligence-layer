"""Stateless OpenAI protocol bridge for the agent's text and function tools."""

import json
from urllib.parse import urlsplit, urlunsplit


def uses_responses(model):
    return model.startswith(('gpt-5.5', 'gpt-5.6-', 'gpt-6'))


def endpoint_for_model(chat_url, model):
    parsed = urlsplit(chat_url)
    if (parsed.scheme != 'https' or not (parsed.hostname or '').endswith('.mongodb.com')
            or parsed.port not in (None, 443) or parsed.username or parsed.password
            or parsed.query or parsed.fragment or any(ord(c) <= 32 for c in chat_url)):
        raise ValueError('Grove requires a trusted HTTPS endpoint')
    if not uses_responses(model):
        return chat_url
    if not parsed.path.endswith('/chat/completions'):
        raise ValueError('Grove Chat Completions URL must end in /chat/completions')
    return urlunsplit(parsed._replace(path=parsed.path[:-len('/chat/completions')] + '/responses'))


def text_content(content):
    if isinstance(content, str):
        return content
    blocks = [b if isinstance(b, dict) else b.model_dump() for b in content]
    return '\n'.join(b['text'] for b in blocks if b.get('type') == 'text')


def chat_messages(system, messages):
    rows = [{'role': 'system', 'content': text_content(system)}] if system else []
    for message in messages:
        content = message['content']
        if isinstance(content, str):
            rows.append({'role': message['role'], 'content': content})
            continue
        blocks = [b if isinstance(b, dict) else b.model_dump() for b in content]
        if any(b['type'] not in ('text', 'tool_use', 'tool_result') for b in blocks):
            raise ValueError('Unsupported agent message content')
        uses = [b for b in blocks if b['type'] == 'tool_use']
        texts = [b for b in blocks if b['type'] == 'text']
        if texts or uses:
            row = {'role': message['role'], 'content': text_content(texts) or None}
            if uses:
                row['tool_calls'] = [
                    {'id': b['id'], 'type': 'function', 'function': {
                        'name': b['name'], 'arguments': json.dumps(b['input'])}}
                    for b in uses]
            rows.append(row)
        for b in blocks:
            if b['type'] == 'tool_result':
                rows.append({'role': 'tool', 'tool_call_id': b['tool_use_id'],
                             'content': text_content(b['content'])})
    return rows


def request_body(model, params):
    rows = chat_messages(params.get('system'), params['messages'])
    tools = [{'type': 'function', 'function': {
        'name': t['name'], 'description': t.get('description', ''),
        'parameters': t['input_schema']}} for t in params.get('tools', [])]
    choice = params.get('tool_choice') or {}
    if uses_responses(model):
        inputs = []
        for row in rows:
            if row['role'] == 'system':
                continue
            if row['role'] == 'tool':
                inputs.append({'type': 'function_call_output', 'call_id': row['tool_call_id'],
                               'output': row['content']})
            else:
                if row.get('content'):
                    inputs.append({'role': row['role'], 'content': row['content']})
                for call in row.get('tool_calls', []):
                    inputs.append({'type': 'function_call', 'call_id': call['id'],
                                   'name': call['function']['name'],
                                   'arguments': call['function']['arguments']})
        body = {'model': model, 'input': inputs, 'store': False,
                'max_output_tokens': params.get('max_tokens', 1024),
                'reasoning': {'effort': 'low'}}
        if params.get('system'):
            body['instructions'] = text_content(params['system'])
        if tools:
            body['tools'] = [{'type': 'function', **t['function'], 'strict': False} for t in tools]
            if choice.get('type') == 'tool':
                body['tool_choice'] = {'type': 'function', 'name': choice['name']}
            elif choice.get('type') in ('auto', 'any'):
                body['tool_choice'] = 'required' if choice['type'] == 'any' else 'auto'
        return body
    body = {'model': model, 'messages': rows,
            'max_completion_tokens': params.get('max_tokens', 1024)}
    if tools:
        body['tools'] = tools
        if choice.get('type') == 'tool':
            body['tool_choice'] = {'type': 'function', 'function': {'name': choice['name']}}
        elif choice.get('type') in ('auto', 'any'):
            body['tool_choice'] = 'required' if choice['type'] == 'any' else 'auto'
    return body


def normalize_response(body):
    """Normalize Responses to Chat Completions; incomplete output never becomes a tool."""
    if 'choices' in body:
        return body
    usage = body.get('usage') or {}
    normalized_usage = None
    if 'input_tokens' in usage and 'output_tokens' in usage:
        normalized_usage = {'prompt_tokens': usage['input_tokens'],
                            'completion_tokens': usage['output_tokens'],
                            'prompt_tokens_details': {
                                'cached_tokens': (usage.get('input_tokens_details') or {}).get('cached_tokens', 0)}}
    message, calls, texts, refused = {}, [], [], False
    completed = body.get('status') == 'completed'
    for item in body.get('output', []):
        if item.get('type') == 'function_call' and completed:
            if item.get('status', 'completed') != 'completed':
                raise ValueError('Incomplete function call')
            arguments = json.loads(item['arguments'])
            if not isinstance(arguments, dict):
                raise ValueError('Function arguments must be an object')
            calls.append({'id': item['call_id'], 'type': 'function', 'function': {
                'name': item['name'], 'arguments': item['arguments']}})
        elif item.get('type') == 'message':
            for block in item.get('content', []):
                if block.get('type') == 'output_text':
                    texts.append(block['text'])
                elif block.get('type') == 'refusal':
                    refused = True
    message['content'] = '\n'.join(texts) or None
    if calls and not refused:
        message['tool_calls'] = calls
    finish = ('tool_calls' if calls else 'stop') if completed and not refused else 'length'
    return {'id': body.get('id', 'grove'), 'model': body.get('model'),
            'choices': [{'finish_reason': finish, 'message': message}],
            'usage': normalized_usage, '_protocol': 'responses'}


def anthropic_message(data):
    from anthropic.types import Message
    choice = data['choices'][0]
    message, content = choice['message'], []
    if message.get('content'):
        content.append({'type': 'text', 'text': message['content']})
    for call in message.get('tool_calls') or []:
        arguments = json.loads(call['function']['arguments'])
        if not isinstance(arguments, dict):
            raise ValueError('Function arguments must be an object')
        content.append({'type': 'tool_use', 'id': call['id'], 'name': call['function']['name'],
                        'input': arguments})
    usage = data.get('usage') or {}
    cached = (usage.get('prompt_tokens_details') or {}).get('cached_tokens', 0) or 0
    return Message(id=data.get('id', 'grove'), type='message', role='assistant',
                   model=data.get('model') or 'grove', content=content,
                   stop_reason={'stop': 'end_turn', 'tool_calls': 'tool_use'}.get(
                       choice.get('finish_reason'), 'max_tokens'),
                   usage={'input_tokens': max(0, usage.get('prompt_tokens', 0) - cached),
                          'output_tokens': usage.get('completion_tokens', 0),
                          'cache_read_input_tokens': cached})
