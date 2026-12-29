import { useMemo, useState } from 'react';
import { ApiError } from '../api/client';
import { useSaveView } from '../api/hooks';
import type { DescriptorView, ProjectDescriptor, ViewManifest } from '../api/types';
import { acceptCommand } from '../model/commands';
import { diffJson } from '../model/diff';
import { VIEW_ID, newViewTemplate, pendingView } from '../model/views';
import type { EmbedMode, FromFrame } from '../embed/protocol';
import { DiffView } from './DiffView';
import { EmbedFrame } from './EmbedFrame';

export interface ViewsTabProps { descriptor: ProjectDescriptor | undefined; workstationOrigin: string; canWrite: boolean }

export function ViewsTab({ descriptor, workstationOrigin, canWrite }: ViewsTabProps) {
  const [selected, setSelected] = useState<string | null>(null);
  const [fresh, setFresh] = useState<ViewManifest | null>(null);
  const [mode, setMode] = useState<EmbedMode>('design');
  const [embedOn, setEmbedOn] = useState(false);
  const [exported, setExported] = useState<{ manifest: ViewManifest; digest?: string } | null>(null);
  const [validation, setValidation] = useState<{ valid: boolean; codes: string[] } | null>(null);
  const [newId, setNewId] = useState('');
  const [newTitle, setNewTitle] = useState('');
  const save = useSaveView();

  const views = descriptor?.views ?? [];
  const saved: DescriptorView | undefined = views.find((v) => v.arquivo === selected);
  const base: ViewManifest | null = fresh ?? saved?.manifesto ?? null;

  const choose = (arquivo: string | null): void => { setSelected(arquivo); setFresh(null); setExported(null); setValidation(null); save.reset(); };
  const onMessage = (m: Exclude<FromFrame, { type: 'ready' }>): void => {
    if (m.type === 'validation') setValidation({ valid: m.valid, codes: m.codes });
    else if (m.type === 'exported') setExported({ manifest: m.manifest, digest: m.digest });
  };
  const idOk = VIEW_ID.test(newId) && !views.some((v) => v.id === newId);
  const entradas = useMemo(() => (exported ? diffJson(saved?.manifesto ?? {}, exported.manifest) : []), [exported, saved]);
  const erro = save.error instanceof ApiError ? save.error : null;

  if (!descriptor) return <p className="empty">Conecte-se à API para ver as views do projeto.</p>;
  return (
    <div className="viewstab" data-testid="views-tab">
      <section className="viewlist">
        <h3>Views do projeto</h3>
        {views.length === 0 && <p className="muted small">O projeto ainda não tem arquivos em <code>views/</code>.</p>}
        <ul>
          {views.map((v) => (
            <li key={v.arquivo} className={v.arquivo === selected ? 'selected' : undefined}>
              <button type="button" className="link" onClick={() => choose(v.arquivo)} aria-pressed={v.arquivo === selected}>{v.titulo ?? v.arquivo}</button>
              <span className="muted small"> {v.id ?? '—'} v{v.versao ?? '?'}</span>
              {!v.valida && <span className="badge bad" title={v.codigos.join(', ')}>inválida {v.codigos.join(' ')}</span>}
              {v.aceite_local && <span className="badge warn" title="Declara exposição de evidências: é arquivo de segurança">exige aceite</span>}
              {pendingView(v, descriptor) && <span className="badge bad" data-testid="view-pending">pendente de aceite</span>}
              {v.digest && <div className="muted small"><code title="H(J(valor))">{v.digest.slice(0, 19)}…</code></div>}
            </li>
          ))}
        </ul>
        <form className="newview" onSubmit={(e) => { e.preventDefault(); if (idOk && newTitle.trim()) { setSelected(null); setFresh(newViewTemplate(descriptor, newId, newTitle.trim())); setExported(null); setValidation(null); save.reset(); } }}>
          <h4>Nova view</h4>
          <label>Id<input value={newId} onChange={(e) => setNewId(e.target.value)} placeholder="visao-geral" autoComplete="off" aria-invalid={newId !== '' && !idOk} /></label>
          <label>Título<input value={newTitle} onChange={(e) => setNewTitle(e.target.value)} autoComplete="off" /></label>
          <button type="submit" disabled={!idOk || !newTitle.trim()}>Começar</button>
        </form>
      </section>

      <section className="designer">
        {!base ? <p className="empty">Escolha uma view ou comece uma nova.</p> : (
          <>
            <div className="designer-bar">
              <strong>{base.title}</strong> <span className="muted small">{base.id} · versão {base.version}</span>
              <label className="inline">Modo
                <select value={mode} onChange={(e) => setMode(e.target.value as EmbedMode)}><option value="design">Designer</option><option value="preview">Visualizar</option></select>
              </label>
              {!embedOn
                ? <button type="button" onClick={() => setEmbedOn(true)}>Abrir o designer do Workstation</button>
                : <button type="button" onClick={() => setEmbedOn(false)}>Fechar o designer</button>}
            </div>
            <p className="muted small">O designer é o do Workstation (<code>{workstationOrigin}</code>), embutido. O Workstation precisa listar a origem deste Studio e permitir o iframe: veja o README.</p>
            {embedOn && <EmbedFrame origin={workstationOrigin} mode={mode} manifest={base} onMessage={onMessage} />}
            {validation && <p className={validation.valid ? 'ok small' : 'warn small'} data-testid="embed-validation">{validation.valid ? 'O designer diz: válida.' : `O designer diz: inválida (${validation.codes.join(', ')}).`}</p>}
          </>
        )}
        {exported && (
          <div className="savebox" data-testid="savebox">
            <h4>Exportado pelo designer: versão {exported.manifest.version}</h4>
            {exported.digest && <p className="muted small">digest informado pelo designer: <code>{exported.digest}</code></p>}
            <DiffView entries={entradas} empty="O designer devolveu o mesmo manifesto." />
            <button type="button" className="primary" disabled={!canWrite || save.isPending || (saved !== undefined && exported.manifest.id !== saved.id)}
                    title={canWrite ? undefined : 'Precisa do token de operador'}
                    onClick={() => save.mutate({ manifesto: exported.manifest, digestEsperado: saved?.digest ?? null })}>
              {save.isPending ? 'Salvando…' : 'Salvar no projeto'}
            </button>
            {!canWrite && <p className="unavailable small" role="note">Indisponível: precisa do token de operador (PUT /api/projeto/views/{'{id}'}).</p>}
            {save.data && (
              <div role="status" data-testid="save-result">
                <p className="ok small">Gravado em <code>{save.data.arquivo}</code> (versão {save.data.versao}).</p>
                {save.data.aceite_pendente && save.data.comando_de_aceite
                  ? <><p className="warn small">Esta view declara exposição de evidências e ficou pendente de aceite local. Revise e rode no terminal:</p><code className="cmd" data-testid="save-accept-command">{acceptCommand(save.data.arquivo)}</code></>
                  : <p className="muted small">Não declara exposição de evidências: não precisa de aceite.</p>}
              </div>
            )}
            {erro && <div role="alert" className="error small" data-testid="save-error">{erro.status ? `HTTP ${erro.status}: ` : ''}{erro.message}
              {erro.violations.length > 0 && <ul>{erro.violations.map((v, i) => <li key={i}><code>{v.codigo}</code> {v.caminho}: {v.mensagem}</li>)}</ul>}</div>}
          </div>
        )}
      </section>
    </div>
  );
}
