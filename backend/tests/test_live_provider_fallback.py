"""LIVE=1: real Atlas/MCP/GPT turns with failures injected only into Claude."""
import os
import unittest

if os.getenv('LIVE') == '1':
    from scripts.isolation import use_test_databases
    use_test_databases(what='live provider fallback')
    os.environ['LANGFUSE_PUBLIC_KEY'] = os.environ['LANGFUSE_SECRET_KEY'] = ''


@unittest.skipUnless(os.getenv('LIVE') == '1', 'requires LIVE=1 and Atlas/Grove')
class LiveProviderFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_primary_and_injected_failures_execute_real_order_tools(self):
        import uuid
        from unittest.mock import AsyncMock, patch
        import httpx
        from anthropic import APIStatusError, APITimeoutError
        import agent
        import db
        import eval_agent

        self.assertTrue(db.DB_MAIN.endswith('_test') and db.DB_BRAIN.endswith('_test'))
        collection = db.ai_brain()['model_config']
        cfg = await collection.find_one({'active': True, '$or': [
            {'area': 'default'}, {'area': {'$exists': False}}]})
        self.assertIsNotNone(cfg, 'provision test databases before running')
        cases = [c for c in eval_agent.load_dataset(eval_agent.DATASET)['cases']
                 if c['id'] == 'single-001']
        original_primary, original_fallback = cfg['primary'], cfg['fallback']
        try:
            await collection.update_one({'_id': cfg['_id']}, {'$set': {
                'primary.model': 'claude-sonnet-5-5', 'fallback.model': 'gpt-6.2-sol'}})
            for failure in ('none', '404', '500', 'timeout'):
                eval_agent.RUN_ID = 'provider_' + failure + '_' + uuid.uuid4().hex[:8]
                request = httpx.Request('POST', 'https://example.invalid')
                error = APITimeoutError(request=request) if failure == 'timeout' else APIStatusError(
                    'injected provider failure', response=httpx.Response(
                        int(failure) if failure != 'none' else 404, request=request), body=None)
                if failure == 'none':
                    rows = await eval_agent.run_live(cases)
                else:
                    with patch.object(agent.anthropic_client.native.messages, 'create',
                                      AsyncMock(side_effect=error)), \
                         patch.object(agent.modelo, 'LLM_BACKOFF_SECONDS', 0):
                        rows = await eval_agent.run_live(cases)
                row = rows[0]
                self.assertTrue(row['passed'], f'{failure}: {row["failures"]}')
                self.assertGreaterEqual(row['tool_calls'], 1)
                success = [c for c in row['llm_calls'] if c['status'] == 'ok']
                expected = 'claude-sonnet-5-5' if failure == 'none' else 'gpt-6.2-sol'
                self.assertTrue(success and all(c['model'] == expected for c in success))
                if failure != 'none':
                    self.assertTrue(all(c['fallback'] and c['protocol'] == 'responses' for c in success))
                print(f'{failure}: {expected}, {row["tool_calls"]} tools, passed', flush=True)
        finally:
            await collection.update_one({'_id': cfg['_id']}, {'$set': {
                'primary': original_primary, 'fallback': original_fallback}})
            await db.get_client().close()
            import agent_graph
            if agent_graph._CHECKPOINT_CLIENT is not None:
                agent_graph._CHECKPOINT_CLIENT.close()
