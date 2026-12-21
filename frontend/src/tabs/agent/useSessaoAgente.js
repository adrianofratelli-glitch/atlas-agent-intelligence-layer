import { useEffect, useRef, useState } from 'react';
import { api } from '../../api.js';
import { describeLiveEvent } from './formato.js';
import { FALLBACK_USER, persistConvMap, readConvMap } from './sessao.js';

// Estado, replay, demo automática e turnos do agente: as seções da tela leem daqui.
export function useSessaoAgente({ state, setState }) {
  const { run, step, iteration, conversationId, turns = [] } = state;
  const [scenarios, setScenarios] = useState([]);
  const [tools, setTools] = useState([]);
  const [users, setUsers] = useState([]);
  const [user, setUser] = useState(FALLBACK_USER);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [liveStatus, setLiveStatus] = useState(null); // streaming: passo em andamento, em vez de loading genérico
  // Eventos do SSE na ordem em que chegam: as colunas mostram o turno ENQUANTO ele roda
  // (antes a coluna ficava vazia ~15 s e o trace inteiro aparecia de uma vez no fim).
  const [liveTrace, setLiveTrace] = useState([]);
  const opsColRef = useRef(null);
  const reasonColRef = useRef(null);
  const [error, setError] = useState(null);
  const [playing, setPlaying] = useState(false);
  const [walk, setWalk] = useState(false);
  const [showInspector, setShowInspector] = useState(false);
  const [playlist, setPlaylist] = useState([]);
  const [demo, setDemo] = useState({ active: false, idx: -1, paused: false });
  const [tokensSaved, setTokensSaved] = useState(0);
  // histórico da demo: um snapshot {run, user, conversationId, turns} por script já
  // executado — permite VOLTAR aos scripts anteriores (pausado) sem nova chamada.
  const [demoHist, setDemoHist] = useState([]);
  const timerRef = useRef(null);
  const demoTimerRef = useRef(null); // separado do replay: não é limpo pelo cleanup do replay
  // conversa corrente de cada usuário: trocar de identidade e voltar retoma a
  // MESMA sessão daquele usuário (a memória curta continua de onde parou).
  // Persistido em sessionStorage: um F5 no meio da demo não pode inventar uma
  // sessão nova e fazer a memória curta parecer perdida (ela vive no Atlas, com
  // TTL de 24h — o que se perdia era só o ponteiro no browser).
  const convMapRef = useRef(readConvMap());
  // refs read inside the replay-end effect (avoid stale closures on chaining)
  const demoRef = useRef(demo);
  const playlistRef = useRef(playlist);
  const usersRef = useRef(users);
  const demoHistRef = useRef(demoHist);
  useEffect(() => { demoRef.current = demo; }, [demo]);
  useEffect(() => { playlistRef.current = playlist; }, [playlist]);
  useEffect(() => { usersRef.current = users; }, [users]);
  useEffect(() => { demoHistRef.current = demoHist; }, [demoHist]);

  useEffect(() => {
    api.agentPlaylist().then((d) => setPlaylist(d.playlist)).catch(() => {});
    api.agentTools().then((d) => setTools(d.tools)).catch(() => {});
    api.users()
      .then((d) => {
        if (d.users?.length) {
          setUsers(d.users);
          setUser(d.users.find((u) => u.user_key === FALLBACK_USER.user_key) ?? d.users[0]);
        }
      })
      .catch(() => {});
  }, []);

  // Contador acumulado de tokens economizados (cache hits evitando o LLM) —
  // vem de /api/metrics.counters.tokens_economizados, atualiza a cada turno.
  useEffect(() => {
    api.metrics().then((d) => setTokensSaved(d?.counters?.tokens_economizados ?? 0)).catch(() => {});
  }, [run]);

  // "Login" da demo: trocar de identidade no switcher emite um JWT novo; toda
  // request seguinte vai com Bearer e o backend resolve a identidade do token.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (!user?.user_key) return;
      try {
        await api.login(user.user_key);
      } catch {
        return; // sem token não adianta pedir a sessão: o backend nega
      }
      if (cancelled) return;
      // Reidrata a memória curta a partir do MongoDB. Sem isso, voltar para um
      // usuário mostrava o transcript vazio mesmo com a sessão viva no Atlas —
      // parecia perda de contexto e era só a tela.
      const convId = convMapRef.current[user.user_key];
      if (!convId) return;
      try {
        const doc = await api.memoryShort(convId, user.user_key);
        if (cancelled) return;
        const restored = (doc?.turns ?? []).map((t) => ({
          role: t.role === 'assistant' ? 'agent' : 'user',
          text: t.content,
        }));
        if (!restored.length) return;
        // só preenche se a tela ainda está vazia — nunca sobrescreve um turno
        // que acabou de ser executado
        setState((s) => (s.turns?.length ? s : { ...s, conversationId: convId, turns: restored }));
      } catch {
        /* sessão expirada pelo TTL ou indisponível: segue com transcript vazio */
      }
    })();
    // chips de sugestão são POR ÁREA: trocar de identidade recarrega os cenários
    // do departamento do usuário atual.
    api.agentScenarios(user?.user_key).then((d) => setScenarios(d.scenarios)).catch(() => {});
    return () => { cancelled = true; };
  }, [user?.user_key, setState]);

  const live = busy && liveTrace.length > 0;
  const events = live ? liveTrace : (run?.trace ?? []);
  const lastStep = events.length - 1;
  const visible = live ? liveTrace : (step >= 0 ? events.slice(0, step + 1) : []);
  const current = live ? liveTrace[liveTrace.length - 1] : (step >= 0 ? events[step] : null);
  const activePhase = current?.phase;

  // segue o último evento dentro da coluna (a página não rola; as colunas sim)
  useEffect(() => {
    for (const el of [opsColRef.current, reasonColRef.current]) {
      if (el) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    }
  }, [visible.length]);

  // auto-avanço do replay (Pausar/Continuar e Tour guiado)
  useEffect(() => {
    clearTimeout(timerRef.current);
    if (playing && step < lastStep) {
      timerRef.current = setTimeout(
        () => setState((s) => ({ ...s, step: s.step + 1 })),
        walk ? 1700 : 850,
      );
    } else if (playing && step >= lastStep) {
      setPlaying(false);
      setWalk(false);
      // demo automática: ao terminar o replay de um script, toca o próximo —
      // exceto se estiver pausada (aí o usuário explora e retoma quando quiser).
      // Usa demoTimerRef (não timerRef) para o cleanup deste efeito não cancelá-lo.
      if (demoRef.current.active && !demoRef.current.paused) {
        clearTimeout(demoTimerRef.current);
        demoTimerRef.current = setTimeout(advanceDemo, 1500);
      }
    }
    return () => clearTimeout(timerRef.current);
  }, [playing, step, lastStep, walk]);

  // O usuário que um script da playlist declara (troca de identidade ao vivo).
  const resolveUser = (item) =>
    item?.user_key ? usersRef.current.find((u) => u.user_key === item.user_key) ?? null : null;

  // Restaura o snapshot do script `i` do histórico da demo — replay puro, sem
  // chamada de API. pos: 'start' (passo 0) ou 'end' (último passo do trace).
  const jumpDemo = (i, pos = 'start') => {
    const snap = demoHistRef.current[i];
    if (!snap) return;
    clearTimeout(timerRef.current);
    clearTimeout(demoTimerRef.current);
    setPlaying(false);
    setWalk(false);
    setUser(snap.user);
    setDemo({ active: true, idx: i, paused: true });
    setState((s) => ({
      ...s,
      run: snap.run,
      conversationId: snap.conversationId,
      turns: snap.turns,
      step: pos === 'end' ? Math.max(0, (snap.run.trace?.length ?? 1) - 1) : 0,
    }));
  };

  const advanceDemo = () => {
    if (!demoRef.current.active) return;
    const next = demoRef.current.idx + 1;
    if (next < demoHistRef.current.length) {
      // já executado (o usuário voltou no histórico): replay do snapshot
      jumpDemo(next, 'start');
      setDemo({ active: true, idx: next, paused: false });
      setPlaying(true);
    } else if (next < playlistRef.current.length) {
      const item = playlistRef.current[next];
      setDemo({ active: true, idx: next, paused: false });
      runScenario({ message: item.message }, resolveUser(item));
    } else {
      setDemo({ active: false, idx: -1, paused: false });
    }
  };

  const startDemo = () => {
    if (busy || !playlist.length) return;
    setDemoHist([]);
    setDemo({ active: true, idx: 0, paused: false });
    runScenario({ message: playlist[0].message }, resolveUser(playlist[0]));
  };

  // Pausar: congela a demo onde está — o replay para, o avanço é cancelado, e o
  // usuário pode explorar tudo (trace, ops, painéis) manualmente.
  const pauseDemo = () => {
    clearTimeout(demoTimerRef.current);
    setPlaying(false);
    setDemo((d) => ({ ...d, paused: true }));
  };

  // Continuar: retoma de onde parou. Se o replay do script atual não acabou,
  // segue reproduzindo; se já acabou, avança para o próximo script.
  const resumeDemo = () => {
    setDemo((d) => ({ ...d, paused: false }));
    if (step >= lastStep) advanceDemo();
    else setPlaying(true);
  };

  // Encerrar de vez (usado no reset/erro/nova conversa e no botão ⏹).
  const stopDemo = () => {
    clearTimeout(timerRef.current);
    clearTimeout(demoTimerRef.current);
    setDemo({ active: false, idx: -1, paused: false });
    setPlaying(false);
  };

  // asUser (opcional): a demo automática troca de identidade por script. Trocar de
  // usuário retoma a conversa dele (convMapRef) — memória curta continua de onde parou.
  const runScenario = async (payload, asUser = null) => {
    if (busy) return;
    const target = asUser ?? user;
    const switched = target.user_key !== user.user_key;
    if (switched) setUser(target);
    setBusy(true);
    setError(null);
    setPlaying(false);
    setWalk(false);
    setLiveStatus('iniciando...');
    setLiveTrace([]);
    const convId =
      (switched ? convMapRef.current[target.user_key]
                : conversationId ?? convMapRef.current[target.user_key]) ?? null;
    try {
      // o login da troca roda num useEffect, DEPOIS do render; o turno sairia antes dele
      if (switched) await api.login(target.user_key);
      const result = await api.agentRunStream(
        { ...payload, conversation_id: convId, user_key: target.user_key },
        (event) => {
          setLiveStatus(describeLiveEvent(event));
          setLiveTrace((t) => [...t, event]);
        },
      );
      const finalConvId = result.conversation_id ?? convId;
      convMapRef.current[target.user_key] = finalConvId;
      persistConvMap(convMapRef.current);
      const newTurns = [
        ...(switched ? [] : turns ?? []),
        { role: 'user', text: result.user_message },
        { role: 'agent', text: result.answer },
      ];
      setState((s) => ({
        ...s,
        conversationId: finalConvId,
        run: result,
        // o turno já apareceu ao vivo: abre no estado final (o passo a passo fica no Tour guiado)
        step: Math.max(0, (result.trace?.length ?? 1) - 1),
        iteration: (s.iteration ?? 0) + 1,
        turns: newTurns,
      }));
      // demo: guarda o snapshot deste script para o "voltar" navegar sem re-executar
      if (demoRef.current.active && demoRef.current.idx >= 0) {
        const idx = demoRef.current.idx;
        setDemoHist((h) => [
          ...h.slice(0, idx),
          { run: result, user: target, conversationId: finalConvId, turns: newTurns },
        ]);
      }
      // na demo automática, "playing" no último passo é o que dispara o próximo script
      if (demoRef.current.active) setPlaying(true);
    } catch (e) {
      setError(e.message);
      setDemo({ active: false, idx: -1, paused: false }); // interrompe a demo se um script falhar
    } finally {
      setBusy(false);
      setLiveStatus(null);
    }
  };

  const send = () => {
    if (!input.trim()) return;
    runScenario({ message: input.trim() });
    setInput('');
  };

  // Reset: limpa só o replay atual; a conversa (memória) permanece
  const reset = () => {
    clearTimeout(timerRef.current);
    clearTimeout(demoTimerRef.current);
    setPlaying(false);
    setWalk(false);
    setDemo({ active: false, idx: -1, paused: false });
    setState((s) => ({ ...s, run: null, step: -1 }));
  };

  // Nova conversa: sessão nova — zera memória curta e replay (memória longa fica)
  const newConversation = () => {
    clearTimeout(timerRef.current);
    clearTimeout(demoTimerRef.current);
    setPlaying(false);
    setWalk(false);
    setDemo({ active: false, idx: -1, paused: false });
    delete convMapRef.current[user.user_key];
    persistConvMap(convMapRef.current);
    setState({ run: null, step: -1, iteration: 0, conversationId: null, turns: [] });
  };

  // Trocar de usuário = trocar de identidade: memória longa, guardrails e cache
  // passam a ser os da NOVA área; se esse usuário já conversou, retoma a sessão dele.
  const switchUser = (u) => {
    if (busy || u.user_key === user.user_key) return;
    stopDemo();
    setUser(u);
    // turns: [] é provisório — o efeito de login reidrata o transcript desse
    // usuário a partir de POC.agent_sessions (a sessão dele continua viva).
    setState({
      run: null, step: -1, iteration: 0,
      conversationId: convMapRef.current[u.user_key] ?? null, turns: [],
    });
  };

  // Navegação passo a passo. Com a demo pausada, passar do primeiro/último passo
  // salta para o script ANTERIOR/SEGUINTE do histórico da demo (replay, sem API).
  const go = (n) => {
    if (demo.active && demo.paused) {
      if (n < 0 && demo.idx > 0) return jumpDemo(demo.idx - 1, 'end');
      if (n > lastStep && demo.idx + 1 < demoHist.length) return jumpDemo(demo.idx + 1, 'start');
    }
    setPlaying(false);
    setWalk(false);
    setState((s) => ({ ...s, step: Math.max(0, Math.min(lastStep, n)) }));
  };

  // habilita Anterior/Próximo também na fronteira entre scripts da demo pausada
  const demoNav = demo.active && demo.paused;
  const canBack = run && (step > 0 || (demoNav && demo.idx > 0));
  const canForward = run && (step < lastStep || (demoNav && demo.idx + 1 < demoHist.length));

  // métricas acumuladas até o passo atual (sensação "ao vivo")
  const calls = visible.filter((e) => e.kind === 'tool_call');
  const metrics = {
    reads: calls.filter((e) => e.phase === 'retrieve').length,
    writes: calls.filter((e) => e.phase === 'act' || e.phase === 'store').length,
    tools: calls.length,
    latency: visible.reduce((a, e) => a + (e.latency_ms || 0), 0),
  };

  const ops = visible.filter((e) => e.kind === 'tool_call');
  const reasonings = visible.filter((e) => e.kind === 'reasoning');
  const usedTools = new Set(ops.map((e) => e.tool));
  const thought = [...reasonings].reverse()[0]?.text;

  return {
    run,
    step,
    iteration,
    conversationId,
    turns,
    scenarios,
    tools,
    users,
    user,
    input,
    setInput,
    busy,
    liveStatus,
    opsColRef,
    reasonColRef,
    error,
    playing,
    setPlaying,
    walk,
    setWalk,
    showInspector,
    setShowInspector,
    playlist,
    demo,
    tokensSaved,
    lastStep,
    visible,
    current,
    activePhase,
    startDemo,
    pauseDemo,
    resumeDemo,
    stopDemo,
    runScenario,
    send,
    reset,
    newConversation,
    switchUser,
    go,
    canBack,
    canForward,
    metrics,
    ops,
    reasonings,
    usedTools,
    thought,
    setState,
  };
}
