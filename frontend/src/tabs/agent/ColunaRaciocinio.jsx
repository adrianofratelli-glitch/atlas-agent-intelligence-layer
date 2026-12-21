import Badge from '@leafygreen-ui/badge';
import RichText from '../../components/RichText.jsx';
import { MongoCacheSavings } from './MongoCacheSavings.jsx';

export function ColunaRaciocinio({ s }) {
  const { run, busy, reasonColRef, current, reasonings } = s;
  return (
    <div className="agent-col agent-col-scroll" ref={reasonColRef}>
      <div className="col-head"><span className="brain">🧠</span> Raciocínio do LLM
        {run && <Badge variant="blue" className="ml">{run.model}</Badge>}
        {run?.langfuse_trace_url && (
          <a href={run.langfuse_trace_url} target="_blank" rel="noreferrer"
             className="ml langfuse-link" title="Abrir trace completo (tokens, custo, latência por passo) no Langfuse">
            🔭 Ver trace no Langfuse ↗
          </a>
        )}
      </div>
      {run && <MongoCacheSavings run={run} />}
      {reasonings.length === 0 && !busy && <div className="dim">O raciocínio do modelo aparece aqui, chamada a chamada.</div>}
      {reasonings.length === 0 && busy && <div className="reason-item pending"><span className="pending-dot" /> <span className="dim">o modelo ainda não respondeu…</span></div>}
      {reasonings.map((e, i) => (
        <div key={i} className={`reason-item ${current === e ? 'pulse' : ''}`}>
          <div className="reason-text"><RichText text={e.text} /></div>
          <div className="reason-meta mono dim">{e.tokens} tokens · {e.latency_ms} ms</div>
        </div>
      ))}
    </div>
  );
}
