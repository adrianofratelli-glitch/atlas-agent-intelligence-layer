import Badge from '@leafygreen-ui/badge';
import QueryDetails from '../../components/QueryDetails.jsx';
import MemoryWhy from '../../components/MemoryWhy.jsx';
import { short, opTarget, opLabel, opDetail } from './formato.js';

export function ColunaMongo({ s }) {
  const { busy, liveStatus, opsColRef, current, ops } = s;
  return (
    <div className="agent-col agent-col-scroll" ref={opsColRef}>
      <div className="col-head"><span className="leaf">🍃</span> MongoDB</div>
      {ops.length === 0 && !busy && <div className="dim">Envie uma mensagem ou escolha um cenário: cada operação no Atlas aparece aqui assim que acontece.</div>}
      {ops.map((e, i) => (
        <div key={i} className={`op-item ${e.phase === 'act' || e.phase === 'store' ? 'write' : 'read'} ${current === e ? 'pulse' : ''}`}>
          <div className="op-head">
            <Badge variant={e.phase === 'act' || e.phase === 'store' ? 'yellow' : 'green'}>{opLabel(e)}</Badge>
            <span className="mono dim">{opTarget(e.args)}</span>
            {e.latency_ms != null && <span className="mono dim">{e.latency_ms} ms</span>}
          </div>
          {opDetail(e.args) && <div className="op-detail mono">{opDetail(e.args)}</div>}
          <div className="op-result mono">{short(e.result, 180)}</div>
          <QueryDetails
            operation={opLabel(e)}
            namespace={opTarget(e.args)}
            query={e.args}
            explain={e.explain}
            label={e.args?.provider ? 'Ver chamada / consulta executada' : 'Ver chamada MCP / query executada'}
          />
          {e.memory_retrieval && <MemoryWhy block={e.memory_retrieval} />}
        </div>
      ))}
      {busy && (
        <div className="op-item pending" aria-live="polite">
          <span className="pending-dot" /> <span className="mono dim">{liveStatus ?? 'aguardando o Atlas…'}</span>
        </div>
      )}
    </div>
  );
}
