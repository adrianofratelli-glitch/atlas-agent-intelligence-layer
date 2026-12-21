import { PHASES, PHASE_CAPTION } from './formato.js';

// strip das 6 fases
export function Fases({ s }) {
  const { walk, visible, current, activePhase } = s;
  return (
    <>
      <div className="phase-strip">
        {PHASES.map((p, i) => (
          <div key={p.key} className="phase-wrap">
            <div className={`phase-card ${activePhase === p.key ? 'active' : ''} ${visible.some((e) => e.phase === p.key) ? 'done' : ''}`}>
              <div className="phase-icon">{p.icon}</div>
              <div className="phase-label">{p.label}</div>
              <div className="phase-sub">{p.sub}</div>
            </div>
            {i < PHASES.length - 1 && (
              <span className="phase-arrow">{i === PHASES.length - 2 ? '↩' : '→'}</span>
            )}
          </div>
        ))}
      </div>

      {walk && current && (
        <div className="walk-caption">
          <span className="mono">{PHASE_CAPTION[activePhase]}</span>
        </div>
      )}
    </>
  );
}
