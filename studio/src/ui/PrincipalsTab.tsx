import { useMemo, useState } from 'react';
import { usePrincipalEscopo, usePrincipais, useWrite } from '../api/hooks';
import type { Schemas } from '../api/hooks';
import { ENDPOINTS } from '../api/hooks';

function grants(texto: string): { id: string; efeitos: string[] }[] {
  return texto.split('\n').map((linha) => linha.trim()).filter(Boolean).map((linha) => {
    const [id, efeitos = 'leitura'] = linha.split('|', 2);
    return { id: id.trim(), efeitos: efeitos.split(',').map((efeito) => efeito.trim()).filter(Boolean) };
  });
}

/** Configuração declarativa do principal. Tokens nunca entram neste formulário ou no artefato. */
export function PrincipalsTab() {
  const principais = usePrincipais();
  const [selecionado, setSelecionado] = useState<string>();
  const escopo = usePrincipalEscopo(selecionado);
  const escrever = useWrite();
  const [nome, setNome] = useState('');
  const [modelo, setModelo] = useState('');
  const [objetivo, setObjetivo] = useState('');
  const [perfil, setPerfil] = useState('');
  const [skills, setSkills] = useState('');
  const [equipes, setEquipes] = useState('');
  const [agentes, setAgentes] = useState('');

  const itens = useMemo(() => principais.data ?? [], [principais.data]);
  const criar = () => {
    escrever.mutate({
      method: 'POST', path: ENDPOINTS.principais, body: {
        nome, modelo, objetivo,
        perfil_papel_id: perfil.trim() ? Number(perfil) : null,
        skills: skills.split(',').map((item) => item.trim()).filter(Boolean),
        equipes: grants(equipes), agentes: grants(agentes),
      },
    }, { onSuccess: (item) => {
      const principal = item as Schemas['PrincipalRead'];
      setSelecionado(principal.id);
      setNome(''); setModelo(''); setObjetivo(''); setPerfil(''); setSkills(''); setEquipes(''); setAgentes('');
    } });
  };

  return <section aria-label="Principais coordenadores" data-testid="principals-tab">
    <h2>Principal coordenador</h2>
    <p className="muted">O principal não pertence a uma equipe. Grants explícitos controlam leitura e delegação.</p>
    <div className="panel-grid">
      <form onSubmit={(event) => { event.preventDefault(); criar(); }}>
        <label>Nome<input value={nome} onChange={(event) => setNome(event.target.value)} required /></label>
        <label>Modelo<input value={modelo} onChange={(event) => setModelo(event.target.value)} required /></label>
        <label>Objetivo<textarea value={objetivo} onChange={(event) => setObjetivo(event.target.value)} /></label>
        <label>Perfil de papel (id)<input inputMode="numeric" value={perfil} onChange={(event) => setPerfil(event.target.value)} /></label>
        <label>Skills, separadas por vírgula<input value={skills} onChange={(event) => setSkills(event.target.value)} /></label>
        <label>Equipes, uma por linha: <code>lcs:...|leitura,delegacao</code><textarea value={equipes} onChange={(event) => setEquipes(event.target.value)} /></label>
        <label>Agentes, uma por linha: <code>lcs:...|leitura,delegacao</code><textarea value={agentes} onChange={(event) => setAgentes(event.target.value)} /></label>
        <button type="submit" disabled={escrever.isPending || !nome.trim() || !modelo.trim()}>Salvar principal</button>
        {escrever.error && <p className="error" role="alert">{escrever.error.message}</p>}
      </form>
      <div>
        <h3>Configurados</h3>
        {principais.isPending && <p className="muted">Lendo principais…</p>}
        {itens.map((principal) => <button className="list-item" type="button" key={principal.id} onClick={() => setSelecionado(principal.id)}>
          <strong>{principal.nome}</strong><span className="muted">{principal.id}</span>
          {principal.aceite_pendente && <span className="warn">Aceite local pendente</span>}
        </button>)}
        {selecionado && escopo.data && <div className="scope-card">
          <h3>Solicitado × autorizado</h3>
          <p><strong>Solicitado:</strong> {escopo.data.solicitado.length}</p>
          <p><strong>Autorizado:</strong> {escopo.data.autorizado.length}</p>
          <p><strong>Indisponível:</strong> {escopo.data.indisponivel.length}</p>
          {(escopo.data.negado ?? []).length > 0 && <p><strong>Negado:</strong> {(escopo.data.negado ?? []).length}</p>}
          {escopo.data.aceite_pendente && <p className="warn">Aceite local pendente. Rode <code>{escopo.data.comando_de_aceite}</code></p>}
          <ul>{(escopo.data.decisoes ?? []).map((item) => <li key={item.id}><code>{item.id}</code>: {item.status} ({item.origem})</li>)}</ul>
        </div>}
      </div>
    </div>
  </section>;
}
