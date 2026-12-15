"""Resumo dos turnos antigos: o teto de tokens não pode cortar um resumo que cabe no teto de caracteres.

Com max_tokens=250 a resposta batia em `max_tokens`; o gateway trata isso como incompleto
(`IncompleteModelResponse`) e a conversa longa ficava sem resumo, em silêncio para o usuário."""
import asyncio
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-for-import-only")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent  # noqa: E402


class HistorySummaryTests(unittest.TestCase):
    def test_token_ceiling_leaves_room_above_the_char_ceiling(self):
        # português fica perto de 2,3 caracteres por token; exige 50% de folga sobre o corte em caracteres
        self.assertGreaterEqual(agent.turno.SUMMARY_MAX_TOKENS, agent.modelo.MAX_SUMMARY_CHARS / 2.3 * 1.5)

    def test_summary_call_uses_the_ceiling_and_clips_by_chars(self):
        seen = {}

        async def fake_create(**kwargs):
            seen.update(kwargs)
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="x" * 2000)])

        client = SimpleNamespace(messages=SimpleNamespace(create=fake_create))
        turns = [{"role": "user", "content": "pedido PED-1001"}, {"role": "assistant", "content": "em trânsito"}]
        with mock.patch.object(agent.modelo, "anthropic_client", client):
            text = asyncio.run(agent.turno._summarize_older_turns("conv-1", turns))
        self.assertEqual(seen["max_tokens"], agent.turno.SUMMARY_MAX_TOKENS)
        self.assertEqual(len(text), agent.modelo.MAX_SUMMARY_CHARS)

    def test_gateway_failure_never_breaks_the_turn(self):
        async def boom(**kwargs):
            raise agent.modelo.IncompleteModelResponse("incompleta")

        client = SimpleNamespace(messages=SimpleNamespace(create=boom))
        with mock.patch.object(agent.modelo, "anthropic_client", client), \
                self.assertLogs("poc.agent", level="ERROR"):
            self.assertIsNone(asyncio.run(agent.turno._summarize_older_turns(
                "conv-1", [{"role": "user", "content": "oi"}])))


if __name__ == "__main__":
    unittest.main()
