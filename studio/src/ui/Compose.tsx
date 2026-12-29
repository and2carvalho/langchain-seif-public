import { useEffect, useMemo, useState } from 'react';
import { ApiError, fill } from '../api/client';
import { useCurrent, usePerfis, usePreflight, useWrite } from '../api/hooks';
import { useConnection } from '../api/session';
import type { GraphNode, PreflightResult, ProjectDescriptor } from '../api/types';
import { ACTIONS, gaps, operationAvailability } from '../model/actions';
import type { ActionDef, FieldDef } from '../model/actions';
import { acceptCommand } from '../model/commands';
import { diffPatch } from '../model/diff';
import type { ExplorerIndex } from '../model/explorer';
import { DiffView } from './DiffView';

/** Estado de aceite local: o que a API diz estar pendente, e o comando que o operador roda. O Studio não aceita nada. */
export function AcceptancePanel({ descriptor }: { descriptor: ProjectDescriptor | undefined }) {
  const pendentes = descriptor?.aceites.pendentes ?? [];
  return (
    <section className="acceptance" data-testid="acceptance" aria-label="Estado de aceite local">
      <h4>Aceite local</h4>
      {!descriptor ? <p className="muted small">Sem leitura do descritor.</p> : pendentes.length === 0
        ? <p className="ok small" data-testid="acceptance-ok">Todos os arquivos de segurança estão aceitos.</p>
        : (
          <>
            <p className="warn small">{pendentes.length} arquivo(s) de segurança pendente(s). Revise e rode no terminal do projeto; o Studio não contorna o aceite:</p>
            <ul>{pendentes.map((arquivo) => <li key={arquivo}><code>{arquivo}</code><br /><code className="cmd" data-testid="accept-command">{acceptCommand(arquivo)}</code></li>)}</ul>
          </>
        )}
    </section>
  );
}

function currentKind(action: ActionDef): 'equipe' | 'toolkit' | 'comando' | undefined {
  return action.currentFrom === 'equipe' || action.currentFrom === 'toolkit' || action.currentFrom === 'comando' ? action.currentFrom : undefined;
}

function profileOf(index: ExplorerIndex, node: GraphNode): number | null {
  for (const edge of index.out.get(node.id) ?? []) {
    if (edge.relacao === 'segue_papel') return index.nodes.get(edge.para)?.db_id ?? null;
  }
  return null;
}

function FieldInput({ field, value, disabled, perfis, onChange }: { field: FieldDef; value: string; disabled: boolean; perfis: { id: number; nome: string }[]; onChange: (v: string) => void }) {
  const id = `f-${field.name}`;
  const opcoes = field.optionsFrom === 'perfis' ? [{ value: '', label: '(nenhum)' }, ...perfis.map((p) => ({ value: String(p.id), label: p.nome }))] : field.options ? [{ value: '', label: '(manter)' }, ...field.options] : [];
  return (
    <div className="field">
      <label htmlFor={id}>{field.label}{field.required ? ' *' : ''}</label>
      {field.kind === 'select' ? (
        <select id={id} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>{opcoes.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>
      ) : field.kind === 'textarea' ? (
        <textarea id={id} rows={2} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)} />
      ) : (
        <input id={id} type={field.kind === 'number' ? 'number' : 'text'} value={value} disabled={disabled} autoComplete="off" onChange={(e) => onChange(e.target.value)} />
      )}
      {field.help && <span className="muted small">{field.help}</span>}
    </div>
  );
}

export function ActionForm({ action, node, index, descriptor }: { action: ActionDef; node: GraphNode; index: ExplorerIndex; descriptor: ProjectDescriptor | undefined }) {
  const conn = useConnection();
  const disponibilidade = operationAvailability(descriptor, action.operationId, conn.credentials);
  const kind = currentKind(action);
  const atual = useCurrent(kind, node.db_id);
  const perfis = usePerfis(action.fields.some((f) => f.optionsFrom === 'perfis') && disponibilidade.available);
  const escrita = useWrite();
  const [values, setValues] = useState<Record<string, string>>({});
  const [revisando, setRevisando] = useState(false);

  const current: Record<string, unknown> | null = useMemo(() => {
    if (action.currentFrom === 'perfil-do-objetivo') return { perfil_id: profileOf(index, node) };
    return kind ? (atual.data ?? null) : null;
  }, [action.currentFrom, kind, atual.data, index, node]);

  const initial = useMemo(() => {
    const base: Record<string, string> = {};
    for (const f of action.fields) base[f.name] = action.mode === 'update' && current && current[f.name] != null ? String(current[f.name]) : '';
    if (action.currentFrom === 'perfil-do-objetivo') base.perfil_id = current?.perfil_id != null ? String(current.perfil_id) : '';
    return base;
  }, [action, current]);

  useEffect(() => { setValues(initial); setRevisando(false); escrita.reset(); }, [initial]); // eslint-disable-line react-hooks/exhaustive-deps

  const alterados = Object.fromEntries(action.fields.filter((f) => (values[f.name] ?? '') !== (initial[f.name] ?? '')).map((f) => [f.name, values[f.name] ?? '']));
  const corpo = action.body(action.mode === 'create' ? values : alterados, node);
  const entradas = action.mode === 'create'
    ? Object.entries(corpo).filter(([c]) => c !== 'equipe_id').map(([path, after]) => ({ path, kind: 'added' as const, after }))
    : diffPatch(current, corpo);
  const faltando = action.fields.filter((f) => f.required && !(values[f.name] ?? '').trim());
  const podeRevisar = disponibilidade.available && entradas.length > 0 && faltando.length === 0;

  const aplicar = (): void => escrita.mutate({ method: action.method, path: fill(action.path, action.params(node)), body: corpo });
  const erro = escrita.error instanceof ApiError ? escrita.error : null;

  return (
    <form className="action" data-testid={`action-${action.id}`} onSubmit={(e) => { e.preventDefault(); if (podeRevisar) setRevisando(true); }} aria-label={action.label}>
      <h4>{action.label}</h4>
      {!disponibilidade.available && <p className="unavailable" role="note" data-testid="unavailable">Indisponível: {disponibilidade.reason}</p>}
      {action.fields.map((f) => (
        <FieldInput key={f.name} field={f} value={values[f.name] ?? ''} disabled={!disponibilidade.available || escrita.isPending} perfis={perfis.data ?? []}
                    onChange={(v) => { setValues((antes) => ({ ...antes, [f.name]: v })); setRevisando(false); escrita.reset(); }} />
      ))}
      {!revisando && !escrita.isSuccess && <button type="submit" disabled={!podeRevisar}>Revisar mudanças</button>}
      {revisando && !escrita.isSuccess && (
        <div className="review" data-testid="review">
          <p className="small"><strong>{action.mode === 'create' ? 'Vai criar' : 'Vai mudar'}</strong> ({action.method} <code>{fill(action.path, action.params(node))}</code>):</p>
          <DiffView entries={entradas} />
          <div className="row-actions">
            <button type="button" className="primary" disabled={escrita.isPending} onClick={aplicar}>{escrita.isPending ? 'Aplicando…' : 'Confirmar e aplicar'}</button>
            <button type="button" disabled={escrita.isPending} onClick={() => setRevisando(false)}>Voltar</button>
          </div>
        </div>
      )}
      {escrita.isSuccess && <p className="ok small" role="status" data-testid="applied">Aplicado. O descritor foi relido: confira o estado de aceite abaixo.</p>}
      {erro && (
        <p className="error small" role="alert" data-testid="write-error">{erro.status ? `HTTP ${erro.status}: ` : ''}{erro.message}{erro.status === 409 ? ' (se há arquivo pendente, aceite-o no terminal e tente de novo)' : ''}</p>
      )}
    </form>
  );
}

export function ComposeTab({ node, index, descriptor }: { node: GraphNode; index: ExplorerIndex; descriptor: ProjectDescriptor | undefined }) {
  const acoes = ACTIONS.filter((a) => a.applies(node) && (a.mode === 'create' || node.db_id !== undefined));
  const lacunas = gaps(node);
  return (
    <div className="tabpanel" data-testid="compose">
      {acoes.length === 0 && lacunas.length === 0 && <p className="muted small">A API não oferece edição para este tipo de recurso.</p>}
      {acoes.map((a) => <ActionForm key={`${a.id}:${node.id}`} action={a} node={node} index={index} descriptor={descriptor} />)}
      {lacunas.map((g) => (
        <div key={g.id} className="action gap" data-testid={`gap-${g.id}`}>
          <h4>{g.label}</h4>
          <p className="unavailable" role="note">Indisponível: {g.reason}</p>
          {g.command && <code className="cmd">{g.command}</code>}
        </div>
      ))}
      <AcceptancePanel descriptor={descriptor} />
    </div>
  );
}

export function PreflightTab({ node, onResult }: { node: GraphNode; onResult: (agentDbId: number, result: PreflightResult) => void }) {
  const preflight = usePreflight();
  const resultado = preflight.data;
  return (
    <div className="tabpanel" data-testid="preflight-tab">
      <p className="small muted">Roda o preflight do framework para este agente (nada é gravado).</p>
      <button type="button" disabled={preflight.isPending || node.db_id === undefined}
              onClick={() => preflight.mutate(node.db_id!, { onSuccess: (r) => onResult(node.db_id!, r) })}>
        {preflight.isPending ? 'Rodando…' : 'Rodar preflight'}
      </button>
      {preflight.error && <p className="error small" role="alert">{preflight.error.message}</p>}
      {resultado && (
        <div data-testid="preflight-result">
          <p><span className={`status s-${resultado.status}`}>{resultado.status}</span></p>
          <ul>{resultado.achados.map((a, i) => <li key={i} className="small"><code>{a.codigo ?? a.status}</code> {a.mensagem}</li>)}</ul>
          {resultado.achados.length === 0 && <p className="muted small">Sem achados.</p>}
        </div>
      )}
    </div>
  );
}
