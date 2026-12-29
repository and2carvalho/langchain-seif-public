import { useEffect, useMemo, useRef, useState } from 'react';
import { useConnection, store as defaultStore } from '../api/session';
import type { ConnectionStore } from '../api/session';
import { createSandboxSession, sandboxOrigin, sandboxWebSocketUrl } from '../api/sandbox';
import type { SandboxSession } from '../api/sandbox';
import { Link } from './RouteLink';
import { ConnectionPanel } from './ConnectionPanel';
import { ViewChatPanel } from './ViewChatPanel';

type Node = { name: string; description: string; children?: Node[] };
const hierarchy: Node[] = [
  { name: 'CLI Cobra', description: 'Comandos SEIF para workspace e governança.', children: [
    { name: 'Identidade e workspace', description: 'Inicialização e leitura do estado do workspace.', children: [{ name: 'seif init', description: 'Cria ou registra um workspace SEIF.' }, { name: 'seif status', description: 'Consulta o estado do runtime.' }, { name: 'workspace.list', description: 'Lista os workspaces disponíveis.' }, { name: 'workspace.current', description: 'Mostra o workspace atual.' }] },
    { name: 'Assinatura e proveniência', description: 'Assinatura, publicação e verificação de artefatos.' },
    { name: 'Governança', description: 'Ciclos, decisões, memória e orquestração.' },
  ] },
  { name: 'MCP Server', description: 'Ferramentas MCP locais e protegidas por engine.', children: [
    { name: 'Runtime, identidade e autoridade', description: 'Operações locais do runtime SEIF.' },
    { name: 'Proveniência e artefatos', description: 'Fontes, evidências e artefatos.' },
    { name: 'Conhecimento, contexto e memória', description: 'Busca e gestão de contexto.' },
    { name: 'Sincronização e relay', description: 'Sincronização de estado e handoff entre agentes.' },
  ] },
];
const commands = ['init', 'status', 'workspace.list', 'workspace.current'] as const;
type Command = typeof commands[number];
type Line = { kind: string; text: string };

export function GraphPage({ store = defaultStore }: { store?: ConnectionStore }) {
  const conn = useConnection(store);
  const [expanded, setExpanded] = useState('');
  const [selected, setSelected] = useState<Node | null>(null);
  const [terminalOpen, setTerminalOpen] = useState(false);
  const [status, setStatus] = useState('Desconectado');
  const [error, setError] = useState('');
  const [lines, setLines] = useState<Line[]>([{ kind: 'system', text: 'Sandbox restrito: init, status, workspace.list, workspace.current. Digite help para consultar a lista.' }]);
  const [busy, setBusy] = useState(false);
  const socket = useRef<WebSocket | null>(null);
  const session = useRef<SandboxSession | null>(null);
  const pending = useRef<Map<string, (frame: Record<string, unknown>) => void>>(new Map());
  const origin = useMemo(() => { try { return sandboxOrigin(conn.apiBase); } catch { return ''; } }, [conn.apiBase]);
  const say = (kind: string, text: string) => setLines((old) => [...old, { kind, text }]);

  const disconnect = () => {
    if (socket.current) { socket.current.onclose = null; socket.current.close(); }
    socket.current = null;
    session.current = null;
    pending.current.clear();
    setStatus('Desconectado');
    setBusy(false);
  };
  useEffect(() => () => { if (socket.current) { socket.current.onclose = null; socket.current.close(); } }, []);

  const connect = async () => {
    setError(''); setStatus('Solicitando sessão…'); setBusy(true);
    try {
      const next = await createSandboxSession(origin);
      session.current = next;
      setStatus('Conectando…');
      const ws = new WebSocket(sandboxWebSocketUrl(origin));
      socket.current = ws;
      ws.onopen = () => { ws.send(JSON.stringify({ type: 'auth', sessionId: next.sessionId, token: next.token })); };
      ws.onmessage = (event) => {
        let frame: Record<string, unknown>;
        try { frame = JSON.parse(String(event.data)) as Record<string, unknown>; } catch { setError('Resposta inválida do sandbox.'); disconnect(); return; }
        if (frame.type === 'ready') { setStatus('Conectado'); setError(''); setBusy(false); say('success', 'Sessão sandbox autenticada.'); return; }
        if (frame.type === 'stdout' || frame.type === 'stderr') { say(frame.type, String(frame.data ?? '')); return; }
        if (frame.type === 'error') { const message = String(frame.message ?? 'Comando recusado pelo sandbox.'); setError(message); say('error', message); return; }
        if (frame.type === 'exit') {
          const done = pending.current.get(String(frame.id));
          if (done) { done(frame); pending.current.delete(String(frame.id)); }
        }
      };
      ws.onerror = () => { setError('Não foi possível conectar ao endpoint sandbox.'); setBusy(false); setStatus('Erro'); };
      ws.onclose = (event) => { session.current = null; setStatus(`Desconectado (${event.code})`); setBusy(false); if (event.code === 4401) setError('Sessão inválida ou expirada. Conecte-se novamente.'); };
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : 'Não foi possível iniciar a sessão sandbox.';
      setError(message); setStatus('Erro'); setBusy(false);
    }
  };

  const run = (verb: Command) => {
    const ws = socket.current;
    if (!ws || ws.readyState !== WebSocket.OPEN || status !== 'Conectado') { setError('Conecte o sandbox antes de executar um comando.'); return; }
    const id = `cmd-${Date.now().toString(36)}`;
    say('prompt', `$ seif ${verb.replace('.', ' ')}`);
    pending.current.set(id, (frame) => say(Number(frame.code) === 0 ? 'success' : 'error', `[exit ${String(frame.code)}]`));
    ws.send(JSON.stringify({ type: 'cmd', id, verb, args: [] }));
  };

  const submit = (input: string) => {
    const text = input.trim();
    if (!text) return;
    if (text === 'help' || text === 'ajuda') { say('info', 'Comandos permitidos: seif init, seif status, seif workspace list, seif workspace current.'); return; }
    const normalized = text.replace(/^seif\s+/, '').replace(/\s+/g, '.');
    if ((commands as readonly string[]).includes(normalized)) run(normalized as Command);
    else { const msg = 'Comando não permitido. O servidor aceita apenas init, status, workspace.list e workspace.current sem argumentos.'; say('error', msg); setError(msg); }
  };

  const renderNode = (node: Node, depth = 0) => <div className="graph-node-wrap" key={node.name}>
    <button className={`graph-node depth-${Math.min(depth, 3)} ${selected?.name === node.name ? 'selected' : ''}`} onClick={() => { setSelected(node); if (node.children) setExpanded(expanded === node.name ? '' : node.name); }} aria-expanded={node.children ? expanded === node.name : undefined}>
      <span className="node-dot" /><span><strong>{node.name}</strong><small>{node.description}</small></span><span className="node-chevron">{node.children ? expanded === node.name ? '−' : '+' : '·'}</span>
    </button>
    {node.children && expanded === node.name && <div className="graph-children">{node.children.map((child) => renderNode(child, depth + 1))}</div>}
  </div>;

  return <main className="graph-page">
    <header className="graph-toolbar"><div><Link to="/" className="back-home">← SEIF Runtime</Link><p className="eyebrow">EXPLORADOR DE CAPACIDADES</p><h1>SEIF CLI — Grafo Hierárquico</h1></div><div className="graph-toolbar-right"><ConnectionPanel store={store} /><div className="graph-actions"><button onClick={() => { setExpanded(''); setSelected(null); }}>Raiz</button><button className={terminalOpen ? 'active' : ''} onClick={() => setTerminalOpen(!terminalOpen)}>⌁ Sandbox</button><Link to="/open" className="workstation-open">Abrir Workstation ↗</Link></div></div></header>
    <div className="graph-breadcrumb"><span>Raiz</span><span>›</span><span>Todos os super-grupos</span><span className="graph-count">2 super-grupos · CLI e MCP</span></div>
    <div className="graph-layout"><aside className="graph-sidebar"><div className="graph-sidebar-heading"><div><p className="eyebrow">ESTRUTURA</p><h2>Hierarquia SEIF</h2></div><span className="graph-count">2 raízes</span></div><div className="graph-tree">{hierarchy.map((node) => renderNode(node))}</div>
      {selected && <section className="node-details"><p className="eyebrow">DETALHES DO NÓ</p><h3>{selected.name}</h3><p>{selected.description}</p>{selected.children && <span>{selected.children.length} itens no próximo nível</span>}</section>}
      <section className="graph-legend"><h3>Legenda de granularidade</h3><p><i className="legend-root" /> Super-grupo</p><p><i className="legend-category" /> Categoria</p><p><i className="legend-command" /> Comando / Tool</p></section></aside>
      <section className="graph-canvas" aria-label="Grafo de capacidades"><div className="canvas-grid" aria-hidden="true" /><div className="canvas-caption"><span className="live-dot" /> Visualização hierárquica <span>•</span> clique para expandir</div><div className="canvas-roots">{hierarchy.map((node) => <button className="canvas-root" key={node.name} onClick={() => { setExpanded(expanded === node.name ? '' : node.name); setSelected(node); }}><span className="root-orb">{node.name === 'CLI Cobra' ? 'C' : 'M'}</span><strong>{node.name}</strong><small>{node.children?.length} categorias</small><span className="canvas-branches">{node.children?.map((child) => <i key={child.name} title={child.name} />)}</span></button>)}</div><div className="canvas-footer"><span>Arraste nós na árvore para explorar</span><span>SEIF GRAPH / 02 NODES</span></div></section>
    </div>
    {terminalOpen && <section className="sandbox-panel"><header><div><p className="eyebrow">EXECUÇÃO RESTRITA</p><h2>Sandbox terminal <span className="sandbox-state">{status}</span></h2></div><div className="sandbox-buttons"><button onClick={connect} disabled={busy || !conn.connected}>Conectar</button><button onClick={disconnect} disabled={!session.current}>Desconectar</button><span className="sandbox-endpoint">{origin || 'Conecte o Studio primeiro'}/sandbox</span></div></header>{error && <p className="error" role="alert">{error}</p>}
      <div className="command-palette"><span>Executar comando</span>{commands.map((verb) => <button key={verb} onClick={() => run(verb)} disabled={status !== 'Conectado'}>seif {verb.replace('.', ' ')}</button>)}</div>
      <div className="terminal-output" role="log" aria-label="Saída do sandbox">{lines.map((line, index) => <p className={`term-${line.kind}`} key={`${index}-${line.text}`}>{line.text}</p>)}</div>
      <form className="terminal-input" onSubmit={(event) => { event.preventDefault(); const form = event.currentTarget; const value = new FormData(form).get('command'); submit(String(value ?? '')); form.reset(); }}><label htmlFor="sandbox-command">$</label><input id="sandbox-command" name="command" placeholder="help ou seif status" autoComplete="off" /><button type="submit">Enviar</button></form>
      <p className="sandbox-note">Sessão efêmera. O token permanece somente em memória e é enviado apenas no frame de autenticação inicial.</p></section>}
    <ViewChatPanel viewId="/seif-graph" store={store} />
  </main>;
}
