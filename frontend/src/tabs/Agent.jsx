import Banner from '@leafygreen-ui/banner';
import ReplacementChain from '../components/ReplacementChain.jsx';
import { BarraDemo } from './agent/BarraDemo.jsx';
import { Cabecalho } from './agent/Cabecalho.jsx';
import { ColunaChat } from './agent/ColunaChat.jsx';
import { ColunaMongo } from './agent/ColunaMongo.jsx';
import { ColunaRaciocinio } from './agent/ColunaRaciocinio.jsx';
import { Contexto } from './agent/Contexto.jsx';
import { Fases } from './agent/Fases.jsx';
import { FeatureFlags } from './agent/FeatureFlags.jsx';
import { Metricas } from './agent/Metricas.jsx';
import { MongoInspector } from './agent/MongoInspector.jsx';
import { useSessaoAgente } from './agent/useSessaoAgente.js';

export default function Agent({ state, setState }) {
  const s = useSessaoAgente({ state, setState });
  const { error, run, visible, showInspector, user, conversationId } = s;

  return (
    <div className="stack">
      {error && (
        <Banner variant="warning" darkMode>
          {error}
        </Banner>
      )}

      <div className="card neutral agent-shell">
        <Cabecalho s={s} />
        <Contexto s={s} />
        <Fases s={s} />
        <BarraDemo s={s} />

        {/* flags das features de inteligência (cache / guardrails / memória) */}
        {run && <FeatureFlags run={run} />}

        {/* cadeia de trocas: só aparece quando a travessia de grafo rodou neste turno */}
        <ReplacementChain events={visible} />

        {/* inspetor das collections do MongoDB */}
        {showInspector && <MongoInspector userKey={user.user_key} area={user.area} conversationId={conversationId} run={run} />}

        {/* 3 colunas */}
        <div className="agent-grid">
          <ColunaMongo s={s} />
          <ColunaRaciocinio s={s} />
          <ColunaChat s={s} />
        </div>

        <Metricas s={s} />
      </div>
    </div>
  );
}
