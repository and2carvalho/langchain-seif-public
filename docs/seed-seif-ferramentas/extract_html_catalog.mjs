/**
 * scripts/extract_html_catalog.mjs
 *
 * Extrai o catálogo do canvas `seif-cli-grafo.html` executando o seu
 * `<script>` inline num contexto VM isolado (com stubs de DOM suficientes
 * para não quebrar) e gravando `taxonomia.yaml` e `catalogo/*.json`, um arquivo
 * por categoria. O YAML contém JSON válido (JSON é um subconjunto de YAML).
 *
 * Uso (da raiz que tem o HTML): node <esta pasta>/extract_html_catalog.mjs
 * Grava no seed real (privado), a pasta `seed-seif` vizinha desta.
 */

import fs from "node:fs";
import vm from "node:vm";
import path from "node:path";

const HTML = path.resolve("seif-cli-grafo.html");
const OUT_DIR = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..", "seed-seif");
const CATALOGO_DIR = path.join(OUT_DIR, "catalogo");

if (!fs.existsSync(HTML)) {
  console.error(`Arquivo não encontrado: ${HTML}`);
  process.exit(1);
}

const html = fs.readFileSync(HTML, "utf8");

// Pega o <script> inline (sem atributo src), que é o maior e contem os dados.
// A tag <script src="..."> é ignorada.
const scripts = html.match(/<script\b[^>]*>([\s\S]*?)<\/script>/g) || [];
let script = "";
for (const s of scripts) {
  if (!s.includes('src=') && s.length > script.length) {
    script = s.match(/<script\b[^>]*>([\s\S]*?)<\/script>/)?.[1] || s;
  }
}
if (!script) {
  console.error("Não foi encontrar <script> inline no HTML.");
  process.exit(1);
}

// Corta a partir do bloco de navegação/renderização que depende do DOM.
// Tudo até aqui é pura definição de dados (SUPERGRUPOS, CATEGORIAS,
// SUBGRUPOS, add, addMCP, NOS, ARISTAS, aresta).
const corte = script.indexOf("// ==================== NAVEGAÇÃO ====================");
if (corte !== -1) {
  script = script.slice(0, corte);
}

// Contexto isolado. `globalThis` expõe as variáveis globais definidas pelo
// script (SUPERGRUPOS, CATEGORIAS, SUBGRUPOS, NOS, ...). `console` e `setTimeout`
// estão disponíveis por padrão no contexto do vm.
const contexto = {
  globalThis,
  console,
  setTimeout,
  clearTimeout,
};
vm.createContext(contexto);

// Anexa uma linha ao final que expõe os dados no globalThis (const/let de nível
// superior do script não viram propriedades do objeto global por si só).
script += "\nglobalThis.__catalogo = { SUPERGRUPOS, CATEGORIAS, SUBGRUPOS, NOS, ARISTAS: ARISTAS || [] };\n";

try {
  vm.runInContext(script, contexto, { filename: "seif-cli-grafo.html" });
} catch (err) {
  console.error("Erro ao executar o script do HTML:", err.message);
  process.exit(1);
}

const dados = contexto.globalThis.__catalogo;
const { SUPERGRUPOS, CATEGORIAS, SUBGRUPOS, NOS, ARISTAS } = dados;

if (!SUPERGRUPOS || !CATEGORIAS || !SUBGRUPOS || !Array.isArray(NOS)) {
  console.error(
    "Dados esperados não encontrados após executar o script: " +
    `SUPERGRUPOS=${!!SUPERGRUPOS} CATEGORIAS=${!!CATEGORIAS} ` +
    `SUBGRUPOS=${!!SUBGRUPOS} NOS=${Array.isArray(NOS)}`,
  );
  process.exit(1);
}

const catalogo = {
  SUPERGRUPOS: Object.values(SUPERGRUPOS),
  CATEGORIAS: Object.values(CATEGORIAS),
  SUBGRUPOS: Object.values(SUBGRUPOS),
  NOS,
  ARISTAS: ARISTAS || [],
  extraido_em: new Date().toISOString(),
  fonte: HTML,
};

function slug(texto) {
  return texto.normalize("NFKD").replace(/[\u0300-\u036f]/g, "")
    .toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
}

fs.mkdirSync(CATALOGO_DIR, { recursive: true });
for (const arquivo of fs.readdirSync(CATALOGO_DIR)) {
  if (arquivo.endsWith(".json")) fs.unlinkSync(path.join(CATALOGO_DIR, arquivo));
}
const categoriaPorId = new Map(catalogo.CATEGORIAS.map((categoria) => [categoria.id, categoria]));
const numeroPorSuper = new Map();
for (const categoria of catalogo.CATEGORIAS) {
  const partes = categoria.id.match(/^cat:(cli|mcp):(\d+)$/);
  const supergrupo = partes?.[1] ?? categoria.super;
  const proximo = (numeroPorSuper.get(supergrupo) ?? 0) + 1;
  numeroPorSuper.set(supergrupo, proximo);
  const numero = Number(partes?.[2] ?? proximo).toString().padStart(2, "0");
  const label = categoria.label.replace(/^\d+\.\s*/, "");
  const arquivo = `${supergrupo}-${numero}-${slug(label)}.json`;
  const nosCategoria = NOS.filter((no) => no.categoria === categoria.id);
  const ids = new Set(nosCategoria.map((no) => no.id));
  const arestasCategoria = (ARISTAS || []).filter((aresta) => ids.has(aresta.from));
  fs.writeFileSync(
    path.join(CATALOGO_DIR, arquivo),
    `${JSON.stringify({ NOS: nosCategoria, ARISTAS: arestasCategoria }, null, 2)}\n`,
  );
}
const taxonomia = {
  SUPERGRUPOS: catalogo.SUPERGRUPOS,
  CATEGORIAS: catalogo.CATEGORIAS,
  SUBGRUPOS: catalogo.SUBGRUPOS,
  extraido_em: catalogo.extraido_em,
  fonte: catalogo.fonte,
};
const taxonomiaYaml = Object.entries(taxonomia)
  .map(([chave, valor]) => `${chave}: ${JSON.stringify(valor)}`)
  .join("\n");
fs.writeFileSync(path.join(OUT_DIR, "taxonomia.yaml"), `${taxonomiaYaml}\n`);
const legacyCatalog = path.join(OUT_DIR, "catalogo-html.json");
if (fs.existsSync(legacyCatalog)) fs.unlinkSync(legacyCatalog);

const nosCli = NOS.filter((n) => n.super === "cli" && n.tipo === "cmd").length;
const nosMcp = NOS.filter((n) => n.super === "mcp" && n.tipo === "tool").length;
console.log(
  `Extraído: ${Object.values(SUPERGRUPOS).length} super-grupos, ` +
  `${Object.values(CATEGORIAS).length} categorias, ` +
  `${Object.values(SUBGRUPOS).length} sub-grupos, ` +
  `${NOS.length} nós (${nosCli} comandos CLI, ${nosMcp} tools MCP), ` +
  `${(ARISTAS || []).length} arestas.`,
);
console.log(`Gravado em ${OUT_DIR} (taxonomia.yaml e ${categoriaPorId.size} arquivos de categoria)`);
