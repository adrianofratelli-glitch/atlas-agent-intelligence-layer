// Identidade: cada usuário (POC.app_users) tem seu user_key e pertence a uma ÁREA.
// user_key isola a memória (curta e longa); a área decide persona, guardrails e
// escopo do cache. Fallback quando o seed ainda não criou app_users.
export const FALLBACK_USER = {
  user_key: 'cliente-demo',
  name: 'Adriano',
  area: 'default',
  area_label: 'Suporte E-commerce',
};

// Ponteiro user_key → session_id ativo, persistido na aba. Só o ponteiro: os
// turnos em si continuam sendo lidos do MongoDB (POC.agent_sessions).
export const CONV_MAP_KEY = 'poc.agent.convMap';

export function readConvMap() {
  try {
    return JSON.parse(sessionStorage.getItem(CONV_MAP_KEY) ?? '{}') ?? {};
  } catch {
    return {};
  }
}

export function persistConvMap(map) {
  try {
    sessionStorage.setItem(CONV_MAP_KEY, JSON.stringify(map));
  } catch {
    /* modo privado / storage cheio: a demo segue, só não sobrevive ao F5 */
  }
}
