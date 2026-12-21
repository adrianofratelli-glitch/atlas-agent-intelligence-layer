// Fases do loop e rótulos das operações: só texto, sem estado.
// As 6 fases do loop agêntico (mesma narrativa do Perceive→Reason→Act→Store).
export const PHASES = [
  { key: 'perceive', icon: '👁️', label: 'Perceber', sub: 'Usuário → Agente' },
  { key: 'retrieve', icon: '🔍', label: 'Recuperar', sub: 'Agente ↔ MongoDB' },
  { key: 'reason', icon: '🧠', label: 'Raciocinar', sub: 'Agente → LLM' },
  { key: 'act', icon: '⚡', label: 'Agir', sub: 'Agente → MongoDB' },
  { key: 'store', icon: '💾', label: 'Salvar', sub: 'Agente → MongoDB' },
  { key: 'loop', icon: '🔁', label: 'Repetir', sub: 'Próximo turno' },
];

export const PHASE_CAPTION = {
  perceive: 'O agente recebe a mensagem do cliente — início do turno.',
  retrieve: 'O agente consulta o MongoDB pelo MCP Server (find / $vectorSearch).',
  reason: 'O modelo raciocina sobre qual será a próxima ação.',
  act: 'O agente grava a decisão no MongoDB (update do pedido).',
  store: 'O turno é salvo em agent_sessions — memória persistida da conversa.',
  loop: 'Turno concluído. O agente está pronto para continuar a conversa.',
};

export const short = (obj, n = 160) => {
  if (obj == null) return '';
  const s = typeof obj === 'string' ? obj : JSON.stringify(obj);
  if (s == null) return '';
  return s.length > n ? s.slice(0, n) + '…' : s;
};

// Busca web não é collection: o alvo é o provedor externo (fora do MCP).
export const opTarget = (args = {}) => (args.provider === 'local'
  ? 'cálculo local'
  : args.provider
  ? `web · ${args.provider}${args.cache_hit ? ' (cache Atlas)' : ''}`
  : `${args.database ?? '?'}.${args.collection ?? '?'}`);
// O nome da ferramenta MCP ("aggregate") cobre tanto a busca vetorial do catálogo quanto a
// travessia da cadeia de trocas. O estágio real vem do pipeline que o servidor montou, então
// o rótulo é derivado do que foi de fato enviado — não de um palpite pelo nome da collection.
export const STAGE_LABELS = { $vectorSearch: '$vectorSearch', $graphLookup: '$graphLookup' };
export const opLabel = (event = {}) => {
  const stages = event.args?.pipeline;
  if (Array.isArray(stages)) {
    for (const stage of stages) {
      for (const key of Object.keys(stage || {})) {
        if (STAGE_LABELS[key]) return STAGE_LABELS[key];
      }
    }
  }
  return event.tool;
};
export const opDetail = (args = {}) => {
  if (args.pipeline) return short(args.pipeline, 200);
  if (args.filter) return 'filter: ' + short(args.filter, 140);
  if (args.update) return 'update: ' + short(args.update, 140);
  if (args.provider) return 'query: ' + short(args.query, 120)
    + (args.sources?.length ? ' · fontes: ' + args.sources.join(', ') : '');
  if (args.query) return 'query: ' + short(args.query, 140);
  return '';
};

// Rótulo curto pro indicador de progresso ao vivo (SSE) — traduz phase/kind
// em algo que um cliente na demo entende, sem esperar o turno inteiro (até 120s).
export function describeLiveEvent(event) {
  if (event.kind === 'tool_call') return `chamando ferramenta ${event.tool ?? '?'}...`;
  if (event.kind === 'guardrail') return `verificando guardrails (${event.stage ?? '?'})...`;
  if (event.kind === 'reasoning') return 'processando resposta...';
  const byPhase = {
    perceive: 'lendo a mensagem...',
    retrieve: 'consultando o MongoDB...',
    reason: 'raciocinando...',
    act: 'preparando a resposta...',
    store: 'salvando na memória...',
    loop: 'concluindo o turno...',
  };
  return byPhase[event.phase] ?? 'processando...';
}
