// ---- Flags das features: o que cada camada de MongoDB fez neste turno ----
export function FeatureFlags({ run }) {
  const cache = run.cache ?? {};
  const gIn = run.guardrail?.input ?? {};
  const gOut = run.guardrail?.output ?? {};
  const mem = run.memory ?? {};
  const prof = run.profile ?? {};

  // Guardrail
  const blocked = gIn.allowed === false;
  const masked = gOut?.masked;
  let guardClass = 'ok';
  let guardTitle = '🛡️ Guardrails · aprovado';
  let guardDetail = `Entrada e saída dentro das políticas da área ${run.profile?.label ?? 'padrão'} (ai_brain.guardrail_policies).`;
  if (blocked) {
    guardClass = 'block';
    guardTitle = '🛡️ Guardrails · BLOQUEADO';
    const v = gIn.violations?.[0];
    guardDetail = v ? `${v.rule}: ${v.detail}` : 'Pedido barrado pela política.';
  } else if (masked) {
    guardClass = 'warn';
    guardTitle = '🛡️ Guardrails · PII mascarada';
    guardDetail = 'Dado sensível removido da resposta antes de enviar ao cliente.';
  } else if (gOut?.answer_rewrites?.length) {
    // Promessa sem escrita reescrita como oferta (backend/answer_checks.py, ADR-014).
    guardClass = 'warn';
    const r = gOut.answer_rewrites[0];
    guardTitle = r.rule === 'pedido_sem_fonte'
      ? '🛡️ Guardrails · pedido inventado removido'
      : '🛡️ Guardrails · promessa virou oferta';
    guardDetail = r.rule === 'pedido_sem_fonte'
      ? `Pedido(s) citado(s) sem fonte no turno (${r.before}) saíram da resposta; o cliente recebe o pedido do número (original auditado em guardrail_events).`
      : `O modelo escreveu "${r.before}" sem escrita no pedido neste turno; o cliente recebeu "${r.after}" (original auditado em guardrail_events).`;
  } else if (gOut?.answer_checks?.length) {
    // Fidelidade da resposta (backend/answer_checks.py): não bloqueia, avisa.
    guardClass = 'warn';
    guardTitle = '🛡️ Guardrails · resposta sem respaldo';
    const f = gOut.answer_checks[0];
    guardDetail = `${f.rule}: "${f.detail}" — ação ou prazo citado sem escrita/fonte neste turno (auditado em guardrail_events).`;
  } else if (gIn.violations?.length) {
    guardClass = 'warn';
    guardTitle = '🛡️ Guardrails · alerta';
    guardDetail = `${gIn.violations.length} ocorrência(s) registrada(s) em guardrail_events.`;
  }

  // Cache
  let cacheClass = 'miss';
  let cacheTitle = cache.mode === 'bypass' ? '⚡ Cache semântico · IGNORADO' : '⚡ Cache semântico · MISS';
  let cacheDetail = cache.blocked
    ? 'Não consultado (pedido bloqueado).'
    : cache.mode === 'bypass'
    ? 'Ignorado: turno pessoal (depende da memória do usuário) — nunca usa nem grava o cache compartilhado.'
    : cache.mode === 'unavailable'
    ? 'Índice vetorial do cache não consultável (ausente ou em construção): só o match exato foi tentado.'
    : `Melhor score ${cache.score ?? 0} < ${cache.threshold ?? 0.92}. ${cache.stored ? 'Resposta gravada no cache.' : ''}`;
  if (cache.hit) {
    cacheClass = 'hit';
    cacheTitle = '⚡ Cache semântico · HIT';
    cacheDetail = `Servido do MongoDB sem LLM · score ${cache.score} ≥ ${cache.threshold} · ${cache.latency_ms} ms · entrada ${cache.matched_area ? `da área ${cache.matched_area}` : 'global (FAQ)'} · ~${cache.tokens_economizados ?? 0} tokens economizados`;
  }

  // Memória
  const stFacts = mem.longterm?.facts?.length ?? 0;
  const newFacts = mem.new_facts?.length ?? 0;
  const superseded = mem.superseded?.length ?? 0;
  const memTitle = '🧠 Memória · curto + longo prazo';
  const m = run.metrics ?? {};
  const cacheTokens = m.cache_read_input_tokens ?? 0;
  const extractor = m.memory_extraction_skipped
    ? ' · extração LP evitada'
    : ` · extrator ${m.memory_extractor_input_tokens ?? 0}→${m.memory_extractor_output_tokens ?? 0}`;
  const memDetail = `Curto: agent_sessions (${run.turn_count} msgs). Longo: agent_memory (${stFacts} fatos${newFacts ? `, +${newFacts} novo(s)` : ''}${superseded ? `, ${superseded} substituído(s)${mem.transaction ? ' em transação ACID' : ''}` : ''}). LLM: ${m.input_tokens ?? 0}→${m.output_tokens ?? 0} tokens${extractor}${cacheTokens ? ` · ${cacheTokens} reutilizados do prompt cache` : ''}.`;

  return (
    <div className="feat-flags">
      <div className="feat-card identity">
        <div className="feat-title">👥 Identidade & Área · {prof.label ?? 'padrão'}</div>
        <div className="feat-detail mono">
          {`${prof.user_name ?? prof.user_key ?? '—'} (user_key: ${prof.user_key ?? '—'}) · persona, guardrails e cache desta área · memória isolada por usuário`}
        </div>
      </div>
      <div className={`feat-card cache-${cacheClass}`}>
        <div className="feat-title">{cacheTitle}</div>
        <div className="feat-detail mono" title={cacheDetail}>{cacheDetail}</div>
      </div>
      <div className={`feat-card guard-${guardClass}`}>
        <div className="feat-title">{guardTitle}</div>
        <div className="feat-detail mono">{guardDetail}</div>
      </div>
      <div className="feat-card mem">
        <div className="feat-title">{memTitle}</div>
        <div className="feat-detail mono">{memDetail}</div>
      </div>
    </div>
  );
}
