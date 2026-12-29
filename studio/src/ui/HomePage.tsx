import { store as defaultStore } from '../api/session';
import type { ConnectionStore } from '../api/session';
import { ConnectionPanel } from './ConnectionPanel';
import { Link } from './RouteLink';
import { ViewChatPanel } from './ViewChatPanel';

const services = [
  { name: 'Workstation', description: 'Interface visual para composição de agentes, views, fluxos e contexto.', href: '/open', action: 'Abrir Workstation', tone: 'green' },
  { name: 'LangChain SEIF Studio', description: 'Inspeção de projetos, composição de views e gerenciamento de aprovações.', href: '/', action: 'Abrir Studio', tone: 'cyan' },
  { name: 'SEIF Graph Explorer', description: 'Visualizador hierárquico da CLI, ferramentas MCP e sandbox autenticado.', href: '/seif-graph', action: 'Abrir Graph Explorer', tone: 'purple' },
];

export function HomePage({ store = defaultStore }: { store?: ConnectionStore } = {}) {
  return <main className="home-page">
    <header className="home-header"><div className="home-brand"><span className="home-mark">SEIF</span><div><h1>SEIF Runtime</h1><p>Painel de Controle Unificado</p></div></div><ConnectionPanel store={store} /><span className="home-pill"><i /> Studio ativo</span></header>
    <section className="home-intro"><p className="eyebrow">AMBIENTE DE DESENVOLVIMENTO</p><h2>Bem-vindo ao SEIF Runtime</h2><p>Acesse suas ferramentas de desenvolvimento e explore o runtime.</p></section>
    <section className="home-services" aria-labelledby="services-title"><div className="section-heading"><div><p className="eyebrow">PLATAFORMA</p><h2 id="services-title">Ambientes de Desenvolvimento</h2></div><Link className="home-text-link" to="/seif-graph">Ver grafo SEIF <span aria-hidden="true">↗</span></Link></div>
      <div className="service-grid">{services.map((service) => <article className={`service-card ${service.tone}`} key={service.name}>
        <div className="service-icon" aria-hidden="true">{service.tone === 'green' ? '⌘' : service.tone === 'cyan' ? '◇' : '◎'}</div><p className="service-kicker">{service.tone === 'green' ? 'WORKSPACE' : service.tone === 'cyan' ? 'INSPEÇÃO' : 'VISUALIZAÇÃO'}</p><h3>{service.name}</h3><p className="service-description">{service.description}</p><Link to={service.href} className="service-action">{service.action}<span aria-hidden="true">→</span></Link>
      </article>)}</div>
    </section>
    <footer className="home-footer"><span>LangChain SEIF Studio</span><span>Credenciais de API são configuradas na conexão do Studio e permanecem em memória.</span></footer>
    <ViewChatPanel viewId="/home" store={store} />
  </main>;
}
