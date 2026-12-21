import Button from '@leafygreen-ui/button';

// identidade: quem está falando decide memória (user_key) e área (persona,
// guardrails, cache). Em produção isso viria do login, não de um seletor.
export function Contexto({ s }) {
  const { turns, tools, users, user, busy, demo, newConversation, switchUser, usedTools } = s;
  return (
    <div className="agent-context">
    <div className="agent-users">
      <span className="dim mono">Usuário:</span>
      {(users.length ? users : [user]).map((u) => (
        <button
          key={u.user_key}
          className={`user-pill ${u.user_key === user.user_key ? 'active' : ''} ${demo.active ? 'demo-live' : ''}`}
          onClick={() => switchUser(u)}
          disabled={busy}
          title={`user_key: ${u.user_key} · área: ${u.area_label ?? u.area}`}
        >
          👤 {u.name}
          <span className="user-area">{u.area_label ?? u.area}</span>
        </button>
      ))}
      <span className="dim mono" style={{ fontSize: 11 }}>
        memória por usuário · guardrails e persona por área
      </span>
    </div>

    {/* ferramentas MCP disponíveis + memória da sessão */}
    <div className="agent-meta">
      <div className="tools-row">
        <span className="dim mono">Ferramentas:</span>
        {tools.map((t) => (
          <span
            key={t.name}
            className={`tool-pill ${t.kind} ${usedTools.has(t.name) ? 'used' : ''}`}
            title={usedTools.has(t.name) ? 'usada neste turno' : 'disponível'}
          >
            {t.name}
          </span>
        ))}
      </div>
      <div className="memory-pill" title="POC.agent_sessions">
        🧠 <span className="accent-num">{turns.length}</span> mensagens na memória
        <Button size="xsmall" darkMode onClick={newConversation} disabled={busy}>Nova conversa</Button>
      </div>
    </div>
    </div>
  );
}
