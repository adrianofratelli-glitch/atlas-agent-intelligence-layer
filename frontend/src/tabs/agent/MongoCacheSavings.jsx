import ExecutionSummary from '../../components/ExecutionSummary.jsx';

// Prova visual do pitch "MongoDB reduz custo de LLM", direto na PoV — sem precisar
// abrir o Langfuse para ver. Duas camadas de cache SÃO dados reais deste turno,
// não estimativa de marketing: cache semântico ($vectorSearch em POC.semantic_cache,
// HIT = zero chamada ao LLM) e prompt cache da Anthropic (cache_control ephemeral no
// system prompt, ancorado no MongoDB via ai_brain.area_profiles/model_config — o que
// muda o texto do system é um documento, então o prefixo cacheável é estável entre
// turnos da mesma área).
export function MongoCacheSavings({ run }) {
  const calls = run.llm_calls || [];
  const cost = run.economics?.estimated_cost_usd;
  const parallel = calls.some((a, i) => calls.slice(i + 1).some(b => a.agent !== b.agent &&
    Math.max(Date.parse(a.started_at), Date.parse(b.started_at)) <
    Math.min(Date.parse(a.started_at) + a.latency_ms, Date.parse(b.started_at) + b.latency_ms)));
  const blocked = run.guardrail?.input?.action === 'block';
  return <ExecutionSummary calls={calls} cost={cost}
    mode={run.cache?.hit ? 'Resposta em cache' : blocked ? 'Bloqueado pela política' : !calls.length ? 'Sem uso de LLM' : parallel ? 'Atendimento + memória em paralelo' : 'Loop de um agente'}
    note={run.cache?.hit ? 'Resposta reaproveitada do cache semântico do MongoDB.' : 'Um agente alterna raciocínio e ferramentas MCP. A extração de memória é uma etapa auxiliar e pode ocorrer em paralelo.'} />;
}
