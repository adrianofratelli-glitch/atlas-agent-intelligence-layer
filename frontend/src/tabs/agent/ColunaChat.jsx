import Button from '@leafygreen-ui/button';
import TextInput from '@leafygreen-ui/text-input';
import RichText from '../../components/RichText.jsx';

export function ColunaChat({ s }) {
  const { turns, scenarios, input, setInput, busy, liveStatus, runScenario, send, thought } = s;
  return (
    <div className="agent-col agent-col-chat">
      <div className="col-head"><span className="agent-emoji">🤖</span> Agente</div>
      <div className="thought-box">
        <div className="thought-label mono">💭 Pensamento atual</div>
        <div className="thought-text">{thought ? <RichText text={thought} /> : 'Aguardando entrada do usuário…'}</div>
      </div>
      <div className="agent-chat">
        {turns.length === 0 && <div className="dim">Sem mensagens ainda. Experimente uma sugestão abaixo.</div>}
        {turns.map((t, i) => (
          <div key={i} className={`chat-msg ${t.role === 'user' ? 'user' : 'assistant'}`}>
            {t.role === 'user' ? t.text : <RichText text={t.text} />}
          </div>
        ))}
        {busy && (
          <div className="row"><div className="spinner" /> <span className="dim">{liveStatus ?? 'o agente está trabalhando…'}</span></div>
        )}
      </div>
      <div className="row" style={{ marginTop: 10 }}>
        <div style={{ flex: 1 }}>
          <TextInput
            darkMode
            label="Mensagem para o agente"
            placeholder="Digite uma mensagem ou clique num cenário"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && send()}
          />
        </div>
        <Button darkMode variant="primary" onClick={send} disabled={busy}>
          {busy ? 'Rodando…' : 'Enviar'}
        </Button>
      </div>
      <div className="chip-row">
        {scenarios.map((s) => (
          <button key={s.key} className="agent-chip" onClick={() => runScenario({ message: s.message })} disabled={busy}>
            {s.label}
          </button>
        ))}
        <button
          className="agent-chip memory"
          onClick={() => runScenario({ message: 'Pode consolidar todas as perguntas que eu fiz nesta sessão?' })}
          disabled={busy || turns.length === 0}
          title="Demonstra a persistência: o agente faz um find em agent_sessions"
        >
          🧠 Consolidar minhas perguntas
        </button>
      </div>
    </div>
  );
}
