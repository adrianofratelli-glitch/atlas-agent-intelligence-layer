import Button from '@leafygreen-ui/button';

// cabeçalho + controles
export function Cabecalho({ s }) {
  const { run, step, iteration, playing, setPlaying, setWalk, showInspector, setShowInspector, tokensSaved, lastStep, reset, go, canBack, canForward, setState } = s;
  return (
    <div className="agent-head">
      <div className="agent-title">
        <span className="agent-emoji">🤖</span>
        <div>
          <div className="card-title">Agente de Suporte</div>
          <div className="dim mono" style={{ fontSize: 11 }}>Powered by MongoDB MCP Server</div>
        </div>
      </div>
      <div className="agent-controls">
        <span className="dim mono" style={{ fontSize: 12 }}>
          Iteração <span className="accent-num">{iteration ?? 0}</span>
        </span>
        <span
          className="dim mono"
          style={{ fontSize: 12 }}
          title="Total acumulado de tokens estimados evitados por respostas servidas do cache semântico, sem chamar o LLM"
        >
          ⚡ <span className="accent-num">{tokensSaved.toLocaleString('pt-BR')}</span> tokens economizados
        </span>
        <Button size="xsmall" darkMode onClick={reset} disabled={!run}>Reset</Button>
        <Button size="xsmall" darkMode onClick={() => go(step - 1)} disabled={!canBack}>◀ Anterior</Button>
        <Button size="xsmall" darkMode onClick={() => go(step + 1)} disabled={!canForward}>Próximo ▶</Button>
        <Button
          size="xsmall"
          darkMode
          onClick={() => { setWalk(false); setPlaying((p) => !p); }}
          disabled={!run || step >= lastStep}
        >
          {playing ? '⏸ Pausar' : '▶ Continuar'}
        </Button>
        <Button
          size="xsmall"
          darkMode
          variant="primary"
          onClick={() => { setState((s) => ({ ...s, step: 0 })); setWalk(true); setPlaying(true); }}
          disabled={!run}
        >
          📖 Tour guiado
        </Button>
        <Button size="xsmall" darkMode onClick={() => setShowInspector((v) => !v)}>
          {showInspector ? '🔎 Ocultar dados' : '🔎 Inspecionar MongoDB'}
        </Button>
      </div>
    </div>
  );
}
