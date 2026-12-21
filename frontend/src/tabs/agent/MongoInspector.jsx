import { useEffect, useState } from 'react';
import { api } from '../../api.js';
import { short } from './formato.js';

// ---- Inspetor: lê as collections reais do MongoDB para mostrar ao cliente ----
const INSP_TABS = [
  { key: 'cache', label: 'POC.semantic_cache' },
  { key: 'short', label: 'Memória curta · agent_sessions' },
  { key: 'memory', label: 'Memória longa · agent_memory' },
  { key: 'rules', label: 'Guardrails · regras' },
  { key: 'events', label: 'Guardrails · log' },
];

export function MongoInspector({ userKey, area, conversationId, run }) {
  const [tab, setTab] = useState('cache');
  const [data, setData] = useState({});
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState(null);

  const load = async () => {
    setLoading(true);
    setErr(null);
    try {
      if (tab === 'cache') setData({ cache: await api.cacheInspect() });
      else if (tab === 'short')
        setData({ short: conversationId ? await api.memoryShort(conversationId, userKey) : { turns: [] } });
      else if (tab === 'memory') setData({ memory: await api.memoryInspect(userKey) });
      else if (tab === 'rules') setData({ rules: await api.guardrailsRules(area) });
      else setData({ events: await api.guardrailsEvents(userKey) });
    } catch (e) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  };

  // recarrega ao trocar de aba, de usuário/área ou após cada turno do agente
  useEffect(() => { load(); /* eslint-disable-next-line */ }, [tab, run, userKey, area]);

  const clearCache = async () => { await api.cacheClear(); load(); };
  const clearMemory = async () => { await api.memoryClear(userKey); load(); };

  const policy = data.rules?.policy ?? {};

  return (
    <div className="inspector">
      <div className="inspector-tabs">
        {INSP_TABS.map((t) => (
          <button
            key={t.key}
            className={`insp-tab ${tab === t.key ? 'active' : ''}`}
            onClick={() => setTab(t.key)}
          >
            {t.label}
          </button>
        ))}
        <span className="insp-spacer" />
        <button className="insp-mini" onClick={load} disabled={loading}>↻ Atualizar</button>
        {tab === 'cache' && <button className="insp-mini danger" onClick={clearCache}>Limpar cache</button>}
        {tab === 'memory' && <button className="insp-mini danger" onClick={clearMemory}>Esquecer cliente</button>}
      </div>

      {err && <div className="dim" style={{ padding: 8 }}>⚠ {err}</div>}
      {loading && <div className="dim" style={{ padding: 8 }}>carregando…</div>}

      {!loading && tab === 'cache' && (
        <div className="insp-body">
          <div className="dim mono insp-head">
            Índice {data.cache?.index} · HIT quando score ≥ {data.cache?.threshold}
          </div>
          {(data.cache?.entries ?? []).length === 0 && <div className="dim">Cache vazio.</div>}
          {(data.cache?.entries ?? []).map((e) => (
            <div key={e._id} className="insp-row">
              <div className="insp-q mono">Q: {e.question}</div>
              <div className="insp-a">A: {short(e.answer, 160)}</div>
              <div className="insp-meta mono dim">
                hits: {e.hits} · {e.model} · área: {e.area ?? 'global'} ·{' '}
                {e.expires_at ? `expira ${short(e.expires_at, 19)} (TTL)` : 'FAQ — sem expiração'}
              </div>
            </div>
          ))}
        </div>
      )}

      {!loading && tab === 'short' && (
        <div className="insp-body">
          <div className="dim mono insp-head">
            session_id: {data.short?.session_id ?? conversationId ?? '—'} · turnos desta conversa
            {data.short?.ttl_expires_at && ` · expira ${short(data.short.ttl_expires_at, 19)} sem novo turno (TTL ${Math.round((data.short.ttl_idle_seconds ?? 0) / 60)} min)`}
          </div>
          {(data.short?.turns ?? []).length === 0 && (
            <div className="dim">Sem turnos ainda nesta conversa. "Nova conversa" zera esta memória.</div>
          )}
          {(data.short?.turns ?? []).map((t, i) => (
            <div key={i} className={`insp-row short-${t.role}`}>
              <div className="insp-q">{t.role === 'user' ? '👤' : '🤖'} {short(t.content, 200)}</div>
              <div className="insp-meta mono dim">{t.role} · {t.at}</div>
            </div>
          ))}
        </div>
      )}

      {!loading && tab === 'memory' && (
        <div className="insp-body">
          <div className="dim mono insp-head">
            user_key: {data.memory?.user_key} · fatos consolidados entre sessões (persistem em "Nova conversa")
          </div>
          {(data.memory?.facts ?? []).length === 0 && (
            <div className="dim">Nada memorizado ainda. Diga seu nome ou uma preferência ao agente.</div>
          )}
          {(data.memory?.facts ?? []).map((f, i) => (
            <div key={i} className="insp-row">
              <div className="insp-q">🔖 {f.fact}</div>
              <div className="insp-meta mono dim">{f.category} · {f.at}</div>
            </div>
          ))}
          {(data.memory?.history ?? []).length > 0 && (
            <div className="dim mono insp-head" style={{ marginTop: 8 }}>
              Fatos supersedidos (active: false — trilha de auditoria, nada é apagado)
            </div>
          )}
          {(data.memory?.history ?? []).map((f, i) => (
            <div key={`h${i}`} className="insp-row fact-old">
              <div className="insp-q"><s>{f.fact}</s></div>
              <div className="insp-meta mono dim">{f.category} · substituído · superseded_by: {f.superseded_by ?? '—'}</div>
            </div>
          ))}
        </div>
      )}

      {!loading && tab === 'rules' && (
        <div className="insp-body">
          <div className="dim mono insp-head">
            Guardrails da área "{data.rules?.area ?? 'default'}" · política em {data.rules?.policy_collection}, denylist em {data.rules?.denylist_collection}
          </div>
          <div className="insp-row">
            <div className="insp-q">🚫 Denylist semântica (bloqueio por intenção via $vectorSearch)</div>
            {(data.rules?.denylist ?? []).map((d) => (
              <div key={d._id} className="insp-meta mono dim">
                • "{d.phrase}" — {d.category}{d.area ? ` · só área ${d.area}` : ' · global'}
              </div>
            ))}
          </div>
          <div className="insp-row">
            <div className="insp-q">🔒 PII mascarada na saída</div>
            {(policy.pii_patterns ?? []).map((p, i) => (
              <div key={i} className="insp-meta mono dim">• {p.name} → {p.mask}</div>
            ))}
          </div>
          <div className="insp-row">
            <div className="insp-q">⛔ Termos banidos</div>
            {(policy.banned_terms ?? []).map((p, i) => (
              <div key={i} className="insp-meta mono dim">• {p.name}: {p.pattern}</div>
            ))}
            {(policy.banned_terms ?? []).length === 0 && <div className="insp-meta mono dim">—</div>}
          </div>
          <div className="insp-meta mono dim" style={{ padding: '4px 10px' }}>
            Limiar da denylist: {policy.denylist_threshold} · bloqueio → "{short(policy.block_message, 80)}"
          </div>
        </div>
      )}

      {!loading && tab === 'events' && (
        <div className="insp-body">
          <div className="dim mono insp-head">Log de auditoria dos guardrails (mais recentes primeiro)</div>
          {(data.events?.events ?? []).length === 0 && <div className="dim">Nenhum evento registrado.</div>}
          {(data.events?.events ?? []).map((e) => (
            <div key={e._id} className={`insp-row evt-${e.action}`}>
              <div className="insp-q mono">
                [{e.stage}] {e.action.toUpperCase()} — {short(e.text_sample, 90)}
              </div>
              {(e.violations ?? []).length > 0 && (
                <div className="insp-meta mono dim">
                  {e.violations.map((v) => `${v.rule}(${v.kind})`).join(', ')}
                </div>
              )}
              <div className="insp-meta mono dim">{e.at}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
