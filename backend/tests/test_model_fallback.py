import unittest
from unittest.mock import AsyncMock, patch

import httpx
from anthropic import APIStatusError
from anthropic import APITimeoutError

import agent
import gateway
from openai_protocol import request_body, normalize_response, anthropic_message, endpoint_for_model


class ModelFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_and_provider_errors_retry_then_switch_model(self):
        for status in (429, 500, None):
            request = httpx.Request('POST', 'https://example.invalid')
            error = APITimeoutError(request=request) if status is None else APIStatusError(
                'unavailable', response=httpx.Response(status, request=request), body=None)
            client = gateway.GatewayClient()
            client.messages.create = AsyncMock(side_effect=[error, error, error, 'ok'])
            with patch.object(agent.asyncio, 'sleep', AsyncMock()):
                result = await agent._create_with_retry(client, model='claude-sonnet-5-5',
                                                       fallback_model='gpt-6.2-sol', messages=[])
            self.assertEqual(result, 'ok')
            self.assertEqual([c.kwargs['model'] for c in client.messages.create.call_args_list],
                             ['claude-sonnet-5-5'] * 3 + ['gpt-6.2-sol'])
    async def test_missing_model_skips_retry_and_reaches_other_provider(self):
        error = APIStatusError('model unavailable', response=httpx.Response(
            404, request=httpx.Request('POST', 'https://example.invalid')), body=None)
        create = AsyncMock(side_effect=[error, 'fallback answer'])
        client = type('Client', (), {'messages': type('Messages', (), {'create': create})()})()
        result = await agent._create_with_retry(client, model='claude-unavailable',
                                                 fallback_model='gpt-6.2-sol', messages=[])
        self.assertEqual(result, 'fallback answer')
        self.assertEqual([c.kwargs['model'] for c in create.call_args_list],
                         ['claude-unavailable', 'gpt-6.2-sol'])

    async def test_auth_failure_never_tries_another_model(self):
        for status in (400, 401, 403):
            error = APIStatusError('rejected', response=httpx.Response(
                status, request=httpx.Request('POST', 'https://example.invalid')), body=None)
            client = gateway.GatewayClient()
            client.messages.create = AsyncMock(side_effect=error)
            with self.assertRaises(APIStatusError):
                await agent._create_with_retry(client, model='claude-sonnet-5-5',
                                                fallback_model='gpt-6.2-sol', messages=[])
            self.assertEqual(client.messages.create.await_count, 1)

    async def test_incomplete_primary_uses_fallback_without_retrying_partial_tools(self):
        client = gateway.GatewayClient()
        client.messages.create = AsyncMock(side_effect=[gateway.IncompleteModelResponse(), 'ok'])
        self.assertEqual(await agent._create_with_retry(
            client, model='claude-sonnet-5-5', fallback_model='gpt-6.2-sol', messages=[]), 'ok')


class ResponsesProtocolTests(unittest.TestCase):
    def test_tool_history_survives_provider_switch_and_is_not_stored(self):
        body = request_body('gpt-6.2-sol', {'system': 'policy', 'messages': [
            {'role': 'user', 'content': 'lookup'},
            {'role': 'assistant', 'content': [{'type': 'tool_use', 'id': 't', 'name': 'find', 'input': {'id': 1}}]},
            {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 't', 'content': 'found'}]}]})
        self.assertFalse(body['store'])
        self.assertEqual(body['instructions'], 'policy')
        self.assertEqual(body['input'][-2]['type'], 'function_call')
        self.assertEqual(body['input'][-1], {'type': 'function_call_output', 'call_id': 't', 'output': 'found'})
        self.assertNotIn('previous_response_id', body)

    def test_completed_tool_call_and_cached_usage_are_normalized(self):
        data = normalize_response({'id': 'r', 'status': 'completed', 'output': [
            {'type': 'function_call', 'call_id': 't', 'name': 'find', 'arguments': '{"id":1}'}],
            'usage': {'input_tokens': 100, 'output_tokens': 10, 'input_tokens_details': {'cached_tokens': 80}}})
        response = anthropic_message(data)
        self.assertEqual(response.stop_reason, 'tool_use')
        self.assertEqual(response.content[0].input, {'id': 1})
        self.assertEqual(response.usage.input_tokens, 20)
        self.assertEqual(response.usage.cache_read_input_tokens, 80)

    def test_partial_or_refused_output_cannot_execute_tools(self):
        partial = normalize_response({'status': 'incomplete', 'output': [
            {'type': 'function_call', 'call_id': 't', 'name': 'find', 'arguments': '{'}]})
        self.assertEqual(anthropic_message(partial).stop_reason, 'max_tokens')
        self.assertFalse(anthropic_message(partial).content)
        refused = normalize_response({'status': 'completed', 'output': [
            {'type': 'message', 'content': [{'type': 'refusal', 'refusal': 'no'}]}]})
        self.assertEqual(anthropic_message(refused).stop_reason, 'max_tokens')

    def test_malformed_arguments_are_not_executable(self):
        for arguments in ('{', '[]', 'null'):
            with self.assertRaises((ValueError, TypeError)):
                normalize_response({'status': 'completed', 'output': [
                    {'type': 'function_call', 'call_id': 't', 'name': 'find', 'arguments': arguments}]})

    def test_response_endpoint_is_derived_only_from_trusted_clean_url(self):
        self.assertEqual(endpoint_for_model('https://gateway.example.mongodb.com/v1/chat/completions',
                                            'gpt-6.2-sol'), 'https://gateway.example.mongodb.com/v1/responses')
        for url in ('https://evil.invalid/v1/chat/completions',
                    'https://user@gateway.example.mongodb.com/v1/chat/completions',
                    'https://gateway.example.mongodb.com/v1/chat/completions?key=x'):
            with self.assertRaises(ValueError):
                endpoint_for_model(url, 'gpt-6.2-sol')
