import { useState } from 'react';
import { ApiError } from '../api/client';
import { useExportPackage } from '../api/hooks';
import type { ViewPackage } from '../api/types';
import { exportViewsCommand } from '../model/commands';
import { writePackage } from '../model/views';
import type { DirHandle } from '../model/views';

interface Index {
  id: string;
  version: number;
  project: { ref: string };
  views: { path: string; digest: string }[];
  source_types: { id: string; version: string; digest: string; proposal?: string }[];
}

const parseIndex = (pacote: ViewPackage): Index | null => {
  const arquivo = pacote.arquivos.find((a) => a.caminho === 'seif-app.json');
  try { return arquivo ? (JSON.parse(arquivo.conteudo) as Index) : null; } catch { return null; }
};

function download(nome: string, texto: string): void {
  const url = URL.createObjectURL(new Blob([texto], { type: 'application/json' }));
  const a = document.createElement('a');
  a.href = url; a.download = nome; a.rel = 'noopener';
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
}

type Picker = () => Promise<DirHandle>;

export function ExportTab({ picker = (window as unknown as { showDirectoryPicker?: Picker }).showDirectoryPicker?.bind(window) }: { picker?: Picker }) {
  const [versao, setVersao] = useState(1);
  const [gravado, setGravado] = useState<string | null>(null);
  const [erroDeGravacao, setErroDeGravacao] = useState<string | null>(null);
  const exportar = useExportPackage();
  const pacote = exportar.data;
  const indice = pacote ? parseIndex(pacote) : null;
  const erro = exportar.error instanceof ApiError ? exportar.error : null;

  const gravar = async (): Promise<void> => {
    if (!pacote || !picker) return;
    setErroDeGravacao(null); setGravado(null);
    try { await writePackage(pacote.arquivos, await picker()); setGravado('Pacote gravado na pasta escolhida.'); }
    catch (e) { setErroDeGravacao(e instanceof Error ? e.message : String(e)); }
  };

  return (
    <div className="exporttab" data-testid="export-tab">
      <h3>Exportar <code>seif.view-app.v1</code></h3>
      <p className="muted small">As views do projeto e os source types que elas exigem, por id, versão e digest. Sem credencial, sem caminho absoluto, sem personalização local. O Workstation importa o pacote com prévia e aceite; importar nunca instala source type.</p>
      <div className="row-actions">
        <label className="inline">Versão do pacote<input type="number" min={1} max={1000000} value={versao} onChange={(e) => setVersao(Math.max(1, Math.trunc(Number(e.target.value)) || 1))} /></label>
        <button type="button" className="primary" disabled={exportar.isPending} onClick={() => { setGravado(null); exportar.mutate(versao); }}>{exportar.isPending ? 'Montando…' : 'Montar pacote'}</button>
      </div>
      {erro && <p className="error small" role="alert" data-testid="export-error">{erro.status ? `HTTP ${erro.status}: ` : ''}{erro.message}</p>}
      {pacote && (
        <div data-testid="export-result">
          <p>Pacote <strong>{indice?.id}</strong> versão {indice?.version}, projeto <code>{indice?.project.ref}</code></p>
          <p className="small">Digest do pacote: <code data-testid="package-digest">{pacote.digest}</code></p>
          <h4>Views</h4>
          <ul>{indice?.views.map((v) => <li key={v.path}><code>{v.path}</code> <span className="muted small">{v.digest.slice(0, 19)}…</span></li>)}</ul>
          <h4>Source types exigidos</h4>
          <ul>{indice?.source_types.map((s) => <li key={s.id}><code>{s.id}</code> {s.version} <span className="muted small">{s.digest.slice(0, 19)}…</span></li>)}</ul>
          <p className="muted small">A definição que vai junto é só proposta: quem importa confia no registro do operador, nunca nela.</p>
          <div className="row-actions">
            <button type="button" onClick={() => download('seif-app.json', pacote.arquivos.find((a) => a.caminho === 'seif-app.json')?.conteudo ?? '')}>Baixar seif-app.json</button>
            <button type="button" disabled={!picker} title={picker ? undefined : 'Este navegador não deixa gravar numa pasta'} onClick={() => void gravar()}>Gravar o pacote numa pasta…</button>
          </div>
          {gravado && <p className="ok small" role="status">{gravado}</p>}
          {erroDeGravacao && <p className="error small" role="alert">{erroDeGravacao}</p>}
        </div>
      )}
      <h4>Pelo terminal</h4>
      <code className="cmd" data-testid="export-command">{exportViewsCommand(versao)}</code>
    </div>
  );
}
