/**
 * Screenshots headless do Studio contra a API real, sobre o projeto de exemplo do repositório.
 *
 *   STUDIO_PYTHON=<python com as dependências do langchain-seif> npm run screenshots
 *
 * Sobe (1) a API com `scripts/servir_exemplo_studio.py` (porta 8000, projeto numa pasta temporária, tokens descartáveis),
 * (2) o build do Studio com `vite preview` (127.0.0.1:5180) e (3) um Workstation falso em 127.0.0.1:5173 que só fala o
 * protocolo `seif.view-embed.v1`. Tudo em loopback; tudo é encerrado no fim. Chromium: STUDIO_CHROMIUM
 * (padrão /Applications/Chromium.app/Contents/MacOS/Chromium).
 */
import { spawn, execFileSync } from 'node:child_process';
import { createServer } from 'node:http';
import { mkdirSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';

const aqui = dirname(fileURLToPath(import.meta.url));
const studio = resolve(aqui, '..');
const repo = resolve(studio, '..');
const saida = resolve(studio, 'docs/screenshots');
const python = process.env.STUDIO_PYTHON || 'python3';
const chromium = process.env.STUDIO_CHROMIUM || '/Applications/Chromium.app/Contents/MacOS/Chromium';
const STUDIO = 'http://127.0.0.1:5180';
const API = 'http://127.0.0.1:8000';
mkdirSync(saida, { recursive: true });

const filhos = [];
const parar = () => { for (const f of filhos) { try { f.kill('SIGTERM'); } catch { /* já saiu */ } } };
process.on('exit', parar);
process.on('SIGINT', () => { parar(); process.exit(130); });

function iniciarApi() {
  return new Promise((ok, falha) => {
    const proc = spawn(python, ['scripts/servir_exemplo_studio.py', '--porta', '8000', '--studio-origem', STUDIO], {
      cwd: repo, env: { ...process.env, PYTHONPATH: resolve(repo, 'src') }, stdio: ['ignore', 'pipe', 'inherit'],
    });
    filhos.push(proc);
    let acumulado = '';
    proc.stdout.on('data', (d) => {
      acumulado += d;
      const linha = acumulado.split('\n')[0];
      if (acumulado.includes('\n')) { try { ok({ ...JSON.parse(linha), proc }); } catch (e) { falha(e); } }
    });
    proc.on('exit', (c) => falha(new Error(`a API saiu com código ${c}`)));
  });
}

async function esperar(url, tentativas = 60) {
  for (let i = 0; i < tentativas; i += 1) {
    try { const r = await fetch(url); if (r.status < 500) return; } catch { /* ainda não */ }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`sem resposta de ${url}`);
}

function iniciarWorkstationFalso() {
  const html = readFileSync(resolve(aqui, 'fake-workstation.html'));
  const servidor = createServer((_req, res) => { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); res.end(html); });
  return new Promise((ok) => servidor.listen(5173, '127.0.0.1', () => ok(servidor)));
}

const clicar = (page, texto, seletor = 'button') => page.locator(`${seletor}::-p-text(${texto})`).click();
const pausa = (ms) => new Promise((r) => setTimeout(r, ms));

const { tokens, projeto } = await iniciarApi();
await esperar(`${API}/api/projeto`);
const preview = spawn('npx', ['vite', 'preview', '--host', '127.0.0.1', '--port', '5180', '--strictPort'], { cwd: studio, stdio: 'ignore' });
filhos.push(preview);
await esperar(STUDIO);
const falso = await iniciarWorkstationFalso();

const browser = await puppeteer.launch({ executablePath: chromium, headless: true, args: ['--no-first-run', '--no-default-browser-check', '--use-mock-keychain', '--password-store=basic'] });
try {
  const page = await browser.newPage();
  await page.setViewport({ width: 1672, height: 941 });
  page.on('pageerror', (e) => console.error('erro na página:', e.message));
  const foto = async (nome) => { await pausa(250); await page.screenshot({ path: resolve(saida, `${nome}.png`) }); console.log('ok', nome); };

  await page.goto(STUDIO, { waitUntil: 'networkidle0' });
  const campos = await page.$$('input[type=password]');
  await campos[0].type(tokens.operator);
  await campos[1].type(tokens.observer);
  await clicar(page, 'Conectar');
  await page.waitForSelector('[data-testid=tree]');
  await page.waitForSelector('[data-testid=cards]');

  // 1. Explorar: composição até o objetivo, com o inspector no objetivo.
  for (const nome of ['atendimento', 'atendente', 'responder']) { await clicar(page, nome, '[data-testid=cards] button'); await pausa(150); }
  await foto('01-explorar-composicao');

  // 2. Ferramentas: o mesmo recurso sob dois pais (equipe e fonte), com o contrato.
  await page.select('select', 'ferramentas');
  for (let i = 0; i < 8; i += 1) {
    const botoes = await page.$$('[data-testid=tree] button.twisty:not([disabled])[aria-label=Expandir]');
    if (!botoes.length) break;
    await botoes[0].click(); await pausa(60);
  }
  await page.evaluate(() => { document.querySelector('[data-testid=tree] li[data-repeated] .rowlabel')?.click(); });
  await foto('02-ferramentas-recurso-compartilhado');

  // 3. Compor: liberação da tool, com o diff antes de aplicar.
  await page.evaluate(() => { [...document.querySelectorAll('[data-testid=tree] li')].find((l) => l.getAttribute('data-resource') === 'lcs:exemplo/tool/registrar_nota')?.querySelector('.rowlabel')?.click(); });
  await clicar(page, 'Compor', '[role=tab]');
  await page.waitForSelector('[data-testid="action-comando.classificar"] select');
  await pausa(300);
  await page.select('[data-testid="action-comando.classificar"] select', 'quarentena');
  await clicar(page, 'Revisar mudanças');
  await page.waitForSelector('[data-testid=review] [data-testid=diff]');
  await foto('03-compor-diff-antes-de-aplicar');

  // 4. Aplicar: a API recusa enquanto houver arquivo de segurança pendente; o Studio mostra o aceite e o comando.
  await clicar(page, 'Confirmar e aplicar');
  await page.waitForSelector('[data-testid=write-error], [data-testid=applied]');
  await foto('04-aceite-local-pendente');

  // 5. Views: designer embutido (Workstation falso), exportado, diff e gravação.
  await clicar(page, 'Views', '[role=tab]');
  await page.waitForSelector('[data-testid=views-tab]');
  await clicar(page, 'Visão geral do atendimento');
  await clicar(page, 'Abrir o designer do Workstation');
  await page.waitForSelector('[data-testid=embed-frame]');
  await pausa(900);
  const frame = page.frames().find((f) => f.url().startsWith('http://127.0.0.1:5173'));
  await frame.waitForSelector('#exportar:not([disabled])');
  await frame.click('#exportar');
  await page.waitForSelector('[data-testid=savebox]');
  await foto('05-views-designer-diff-do-exportado');
  await clicar(page, 'Salvar no projeto');
  await page.waitForSelector('[data-testid=save-result]');
  await foto('05b-views-gravada');

  // 6. Exportar: recusa por aceite pendente; o operador aceita no terminal; o pacote sai.
  await clicar(page, 'Exportar', '[role=tab]');
  await clicar(page, 'Montar pacote');
  await page.waitForSelector('[data-testid=export-error]');
  await foto('06-exportar-recusa-por-aceite-pendente');
  // O operador revisa e aceita no terminal, com o CLI de verdade (o Studio não aceita nada). A reconstrução do banco que o
  // CLI faz depois do aceite não tem o que reconstruir neste projeto sintético e termina com erro: o que importa é o aceite,
  // que conferimos pela própria API.
  try {
    execFileSync(python, ['-c', 'from langchain_seif.cli import app; app()', 'projeto', 'aceitar', '--arquivo', 'views/auditoria.view.yaml',
      '--motivo', 'revisada para o screenshot', '--projeto', projeto], { env: { ...process.env, PYTHONPATH: resolve(repo, 'src'), OPERATOR_TOKEN: tokens.operator }, cwd: repo, stdio: 'ignore' });
  } catch { /* ver o comentário acima */ }
  const lido = await (await fetch(`${API}/api/projeto/descritor?preflight=false`, { headers: { 'X-Observer-Token': tokens.observer } })).json();
  if (lido.aceites.pendentes.length) throw new Error(`o aceite não valeu: ${lido.aceites.pendentes}`);
  await clicar(page, 'Montar pacote');
  await page.waitForSelector('[data-testid=export-result]');
  await foto('07-exportar-pacote');
} finally {
  await browser.close();
  falso.close();
  parar();
}
