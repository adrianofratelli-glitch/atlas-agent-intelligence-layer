// demo automática: 10 scripts variados tocados em sequência
export function BarraDemo({ s }) {
  const { users, busy, playlist, demo, startDemo, pauseDemo, resumeDemo, stopDemo } = s;
  return (
    <div className="demo-bar">
      {!demo.active ? (
        <button className="demo-btn" onClick={startDemo} disabled={busy || !playlist.length}>
          ▶ Demo automática · {playlist.length} scripts
        </button>
      ) : demo.paused ? (
        <>
          <button className="demo-btn" onClick={resumeDemo} disabled={busy}>▶ Continuar demo</button>
          <button className="demo-btn stop" onClick={stopDemo}>⏹ Encerrar demo</button>
        </>
      ) : (
        <button className="demo-btn pause" onClick={pauseDemo}>⏸ Pausar demo</button>
      )}
      {demo.active && (
        <span className="demo-now mono">
          {demo.idx + 1}/{playlist.length} · {playlist[demo.idx]?.label ?? ''}
          {playlist[demo.idx]?.user_key && (
            <span className="demo-user"> · 👤 {users.find((u) => u.user_key === playlist[demo.idx].user_key)?.name ?? playlist[demo.idx].user_key}</span>
          )}
          {demo.paused && <span className="demo-paused"> · pausado — ◀/▶ revisitam os scripts anteriores</span>}
        </span>
      )}
      <div className="demo-track">
        {playlist.map((it, i) => (
          <span
            key={it.key}
            className={`demo-dot badge-${it.badge} ${demo.active && i < demo.idx ? 'done' : ''} ${demo.active && i === demo.idx ? 'now' : ''}`}
            title={`${i + 1}. ${it.label}`}
          />
        ))}
      </div>
    </div>
  );
}
