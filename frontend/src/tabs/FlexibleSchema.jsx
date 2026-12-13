import { useEffect, useState } from 'react';
import Badge from '@leafygreen-ui/badge';
import Banner from '@leafygreen-ui/banner';
import Button from '@leafygreen-ui/button';
import JsonViewer from '../components/JsonViewer.jsx';
import { api } from '../api.js';

const TEMPLATE_ID = 'tmpl_product_assistant_v2';
const NEW_MODEL = 'gemini-3-pro';

export default function FlexibleSchema({ state, setState }) {
  const { doc, flash } = state;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const load = async (withFlash = false) => {
    try {
      const d = await api.getTemplate(TEMPLATE_ID);
      setState((s) => ({ doc: d, flash: withFlash ? s.flash + 1 : s.flash }));
      setError(null);
    } catch (e) {
      setError(e.message);
    }
  };

  useEffect(() => {
    if (!doc) load();
  }, []);

  const hasNewVariant = !!doc?.variants?.[NEW_MODEL];

  const toggleVariant = async () => {
    setBusy(true);
    setError(null);
    try {
      const d = hasNewVariant
        ? await api.removeVariant(TEMPLATE_ID, NEW_MODEL)
        : await api.addVariant(TEMPLATE_ID, NEW_MODEL);
      setState((s) => ({ doc: d, flash: s.flash + 1 }));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack">
      {error && (
        <Banner variant="warning" darkMode>
          {error}
        </Banner>
      )}

      <div className="card schema-stage">
          <div className="card-header">
            <span className="card-title">Documento ao vivo no Atlas</span>
            <span style={{ whiteSpace: 'nowrap' }}><Badge variant="green">1 update, zero migration</Badge></span>
          </div>
          <div className="row" style={{ marginBottom: 12 }}>
            <Button
              darkMode
              variant="primary"
              onClick={toggleVariant}
              disabled={busy || !doc}
            >
              {busy
                ? 'Aplicando $set…'
                : hasNewVariant
                  ? `Remover variante ${NEW_MODEL} ($unset)`
                  : `Adicionar variante de modelo (${NEW_MODEL})`}
            </Button>
          </div>
          {doc ? (
            <JsonViewer doc={doc} flashKey={flash} />
          ) : (
            <div className="dim">carregando documento…</div>
          )}
      </div>

      <details className="card secondary-comparison">
        <summary>Contraste relacional</summary>
        <p className="dim">No modelo relacional, uma variante estrutural nova exige migration e coordenação de deploy. Aqui, a mudança é o próprio <code>$set</code> demonstrado acima.</p>
      </details>
    </div>
  );
}
