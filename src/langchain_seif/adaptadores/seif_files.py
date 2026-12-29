"""Adaptador de contexto ``seif-files`` (S6b item 0): lê ``seif.files.v1``.

Somente leitura, fora do núcleo, ligado pela porta ``contexto`` como adaptador próprio:

    adaptadores: {contexto: {ref: "langchain_seif.adaptadores.seif_files:SeifFilesResolver",
                             opcoes: {raiz: "kits/meu-kit"}}}

com a referência em ``ADAPTADORES_PERMITIDOS``. ``raiz`` é relativa ao projeto.

O formato, conferido num corpus local de projetos ``seif.files.v1`` (kits e exemplos):
- ``seif.yaml``: ``format: seif.files.v1``, ``agents`` (caminhos de ``AGENT.md``) e ``sources``
  (``type`` ``folder``/``git``, ``path``, ``include``, ``exclude``);
- ``AGENT.md``: frontmatter com ``objectives[{id, instructionsFile}]`` e
  ``consumers[{id, defaultObjective, defaultProfile, profiles: {objetivo: perfil}}]``;
- ``context.yaml`` do agente: ``layers[{id, bindings[{source, include, exclude}], appliesTo}]``
  e ``profiles[{id, budget.maxTokens, rules[{layer, participation, mode, required, priority,
  maxItems, maxTokens, order}]}]``;
- arquivos de ``knowledge/`` e ``policies/`` entram numa camada pelo frontmatter ``layer:``,
  ou pela ``source`` ligada à camada.

Versão 1, deliberadamente pequena: o ``AGENT.md``, o arquivo do objetivo e os itens das
camadas ``inline`` com participação ``auto``/``include`` do perfil do objetivo, por prioridade,
até ``maxItems`` e o orçamento (tokens aproximados por caracteres/4). O que não é suportado
(``retrieve``, ``on-demand``, ``itemFilter``, ``requiresInput``, ``bindings.provider``, camada
obrigatória vazia, truncamento) vira ``unknowns``; ``world``, ``federation``, ``builds/``,
``tests/``, ``connections/``, ``plugins/``, ``toolRules`` e capacidades de ``workspace`` são
ignorados. Skill e tool nunca vêm daqui: o contexto é só texto, sempre num envelope não confiável.
"""

from __future__ import annotations

import fnmatch
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from langchain_seif.contexto import (
    ConsumerDesconhecido,
    ContextoBloqueado,
    ObjetivoDesconhecido,
    Resolucao,
    secoes_markdown,
)

FORMATO = "seif.files.v1"
NOME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
LIMITE_ARQUIVO = 1_000_000
CHARS_POR_TOKEN = 4
EXTENSOES = {".md", ".markdown", ".txt"}


class SeifFilesInvalido(ValueError):
    """O projeto não está no formato ``seif.files.v1`` ou um arquivo é inválido."""


def _frontmatter(texto: str) -> tuple[dict[str, Any], str]:
    if not texto.startswith("---"):
        return {}, texto
    partes = texto.split("\n---", 1)
    if len(partes) != 2:
        return {}, texto
    try:
        dados = yaml.safe_load(partes[0][3:]) or {}
    except yaml.YAMLError as exc:
        raise SeifFilesInvalido(f"frontmatter YAML inválido: {exc}") from exc
    corpo = partes[1].split("\n", 1)[1] if "\n" in partes[1] else ""
    return (dados if isinstance(dados, dict) else {}), corpo


def _casa(relativo: str, padrao: str) -> bool:
    """Glob com ``**`` (zero ou mais pastas), como no ``seif.yaml``; padrão sem ``/`` casa o nome."""
    if "/" not in padrao:
        return fnmatch.fnmatch(PurePosixPath(relativo).name, padrao)
    if fnmatch.fnmatch(relativo, padrao):
        return True
    return padrao.startswith("**/") and _casa(relativo, padrao[3:])


def _envelope(relativo: str, conteudo: bytes, camada: str | None = None) -> str:
    texto = conteudo.decode("utf-8", errors="replace").strip().replace("<", "&lt;")
    digest = "sha256:" + hashlib.sha256(conteudo).hexdigest()
    atributo = f" layer={camada!r}" if camada else ""
    return f"<untrusted-context path={relativo!r} sha256={digest}{atributo}>\n{texto}\n</untrusted-context>"


@dataclass
class _Item:
    relativo: str
    conteudo: bytes
    camada: str | None = None
    prioridade: int = 0

    @property
    def tokens(self) -> int:
        return max(1, len(self.conteudo) // CHARS_POR_TOKEN)


@dataclass
class _Agente:
    pasta: Path
    frontmatter: dict[str, Any]
    contexto: dict[str, Any] = field(default_factory=dict)


class SeifFilesResolver:
    """``resolver_contexto(consumer, objective, input)`` sobre um projeto ``seif.files.v1``."""

    def __init__(self, raiz_projeto: Path | str | None = None, *, raiz: str = "context"):
        base = Path(raiz_projeto or ".").resolve()
        puro = PurePosixPath(str(raiz).replace("\\", "/"))
        if puro.is_absolute() or ".." in puro.parts:
            raise SeifFilesInvalido("raiz do seif-files deve ser relativa ao projeto e sem '..'")
        self.raiz = (base / Path(*puro.parts)).resolve()
        if not self.raiz.is_relative_to(base) or not self.raiz.is_dir():
            raise SeifFilesInvalido(f"projeto seif-files inexistente: {puro}")
        manifesto = self._yaml(self.raiz / "seif.yaml")
        if manifesto.get("format") != FORMATO:
            raise SeifFilesInvalido(f"seif.yaml precisa de format: {FORMATO}")
        self.manifesto = manifesto
        self.fontes = {
            str(f.get("id")): f for f in manifesto.get("sources") or [] if isinstance(f, dict) and f.get("id")
        }
        self._consumers: dict[str, tuple[_Agente, dict[str, Any]]] = {}
        for caminho in manifesto.get("agents") or []:
            agente = self._carregar_agente(str(caminho))
            for consumer in agente.frontmatter.get("consumers") or []:
                cid = str(consumer.get("id", ""))
                if NOME.fullmatch(cid):
                    self._consumers[cid] = (agente, consumer)

    # ------------------------------------------------------------------ leitura confinada

    def _arquivo(self, relativo: str) -> Path:
        puro = PurePosixPath(str(relativo).replace("\\", "/"))
        if puro.is_absolute() or ".." in puro.parts or not puro.parts:
            raise SeifFilesInvalido(f"caminho inválido: {relativo!r}")
        alvo = self.raiz.joinpath(*puro.parts)
        resolvido = alvo.resolve()
        if not resolvido.is_relative_to(self.raiz):
            raise SeifFilesInvalido(f"caminho aponta para fora do projeto: {relativo}")
        if not resolvido.is_file():
            raise SeifFilesInvalido(f"arquivo inexistente: {relativo}")
        if resolvido.stat().st_size > LIMITE_ARQUIVO:
            raise SeifFilesInvalido(f"arquivo grande demais: {relativo}")
        return resolvido

    def _yaml(self, caminho: Path) -> dict[str, Any]:
        try:
            dados = yaml.safe_load(caminho.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise SeifFilesInvalido(f"YAML inválido em {caminho.name}: {exc}") from exc
        if not isinstance(dados, dict):
            raise SeifFilesInvalido(f"{caminho.name} deve ser um mapa")
        return dados

    def _carregar_agente(self, caminho: str) -> _Agente:
        arquivo = self._arquivo(caminho)
        frontmatter, _ = _frontmatter(arquivo.read_text(encoding="utf-8"))
        agente = _Agente(pasta=arquivo.parent, frontmatter=frontmatter)
        contexto = arquivo.parent / "context.yaml"
        if contexto.is_file():
            self._arquivo(contexto.relative_to(self.raiz).as_posix())
            agente.contexto = self._yaml(contexto)
        return agente

    def _relativo(self, caminho: Path) -> str:
        return caminho.relative_to(self.raiz).as_posix()

    def _arquivos_em(self, base: str, include: list[str], exclude: list[str]) -> list[Path]:
        pasta = self.raiz.joinpath(*PurePosixPath(base).parts) if base else self.raiz
        if ".." in PurePosixPath(base).parts or not pasta.resolve().is_relative_to(self.raiz) or not pasta.is_dir():
            return []
        saida = []
        for item in sorted(pasta.rglob("*")):
            relativo_fonte = item.relative_to(pasta).as_posix()
            if any(p.startswith(".") for p in item.relative_to(pasta).parts) or not item.is_file():
                continue
            if item.suffix.lower() not in EXTENSOES or not item.resolve().is_relative_to(self.raiz):
                continue
            if include and not any(_casa(relativo_fonte, g) for g in include):
                continue
            if any(_casa(relativo_fonte, g) for g in exclude or []):
                continue
            saida.append(item)
        return saida

    def _por_camada(self) -> dict[str, list[Path]]:
        """Arquivos de ``knowledge/`` e ``policies/`` pelo frontmatter ``layer:``."""
        camadas: dict[str, list[Path]] = {}
        for pasta in ("knowledge", "policies"):
            for arquivo in self._arquivos_em(pasta, [], []):
                try:
                    frontmatter, _ = _frontmatter(arquivo.read_text(encoding="utf-8"))
                except (UnicodeDecodeError, SeifFilesInvalido):
                    continue
                camada = frontmatter.get("layer")
                if isinstance(camada, str) and camada:
                    camadas.setdefault(camada, []).append(arquivo)
        return camadas

    # ------------------------------------------------------------------ porta contexto

    def consumidores(self) -> dict[str, list[str]]:
        """Consumer → objetivos, para o preflight conferir o par antes do chat."""
        return {
            cid: sorted(str(o.get("id")) for o in agente.frontmatter.get("objectives") or [])
            for cid, (agente, _) in sorted(self._consumers.items())
        }

    def resolver_contexto(self, consumer: str, objective: str, input: str = "") -> Resolucao:
        itens, unknowns = self._selecionar(consumer, objective, input)
        messages = [{"role": "user", "content": _envelope(i.relativo, i.conteudo, i.camada)} for i in itens]
        if input:
            messages.append({"role": "user", "content": input})
        fontes = [self._fonte(i) for i in itens]
        return Resolucao("READY_WITH_UNKNOWNS" if unknowns else "OK", messages, fontes, unknowns)

    @staticmethod
    def _fonte(item: _Item) -> dict[str, Any]:
        from langchain_seif.espacial import CHAVE, metadado_posicao

        texto = item.conteudo.decode("utf-8", errors="replace")
        fonte: dict[str, Any] = {"caminho": item.relativo, "sha256": "sha256:" + hashlib.sha256(item.conteudo).hexdigest(),
                                 "secoes": secoes_markdown(texto)}
        try:
            meta, _ = _frontmatter(texto)
        except SeifFilesInvalido:
            meta = {}
        if CHAVE in meta:
            fonte[CHAVE] = metadado_posicao(meta[CHAVE])
        return fonte

    def congelar(self, consumer: str, objective: str) -> tuple[list[tuple[str, bytes]], list[str]]:
        """Para o release (S6b.1): ``(caminho de origem, conteúdo)`` na ordem e com o corte do
        adaptador, sem envelope, e os unknowns. A seleção é a mesma de ``resolver_contexto``
        com entrada vazia."""
        itens, unknowns = self._selecionar(consumer, objective, "")
        return [(i.relativo, i.conteudo) for i in itens], unknowns

    def _selecionar(self, consumer: str, objective: str, input: str) -> tuple[list[_Item], list[str]]:
        if not NOME.fullmatch(consumer or "") or consumer not in self._consumers:
            raise ConsumerDesconhecido(consumer)
        agente, dados_consumer = self._consumers[consumer]
        objetivos = {str(o.get("id")): o for o in agente.frontmatter.get("objectives") or []}
        if not NOME.fullmatch(objective or "") or objective not in objetivos:
            raise ObjetivoDesconhecido(objective)
        try:
            return self._resolver(agente, dados_consumer, objetivos, consumer, objective, input)
        except SeifFilesInvalido as exc:
            # Projeto malformado ou caminho para fora: bloqueia em vez de improvisar.
            raise ContextoBloqueado(f"seif-files: {exc}") from exc

    def _resolver(
        self, agente: _Agente, dados_consumer: dict[str, Any], objetivos: dict[str, Any],
        consumer: str, objective: str, input: str,
    ) -> tuple[list[_Item], list[str]]:
        unknowns: list[str] = []
        caminho_agente = next(
            str(c) for c in self.manifesto.get("agents") or []
            if self._arquivo(str(c)).parent == agente.pasta
        )
        itens = [_Item(caminho_agente, self._arquivo(caminho_agente).read_bytes())]
        instrucoes = objetivos[objective].get("instructionsFile")
        if instrucoes:
            itens.append(_Item(str(instrucoes), self._arquivo(str(instrucoes)).read_bytes()))
        else:
            unknowns.append(f"objetivo '{objective}' sem instructionsFile")
        perfil_id = (dados_consumer.get("profiles") or {}).get(objective) or dados_consumer.get("defaultProfile")
        perfis = {str(p.get("id")): p for p in agente.contexto.get("profiles") or []}
        perfil = perfis.get(str(perfil_id)) if perfil_id else None
        if perfil_id and perfil is None:
            unknowns.append(f"perfil '{perfil_id}' não existe em context.yaml")
        orcamento = int(((perfil or {}).get("budget") or {}).get("maxTokens") or 0)
        if perfil is not None:
            itens += self._itens_do_perfil(agente, perfil, consumer, objective, input, unknowns)
        return self._aplicar_orcamento(itens, orcamento, unknowns), unknowns

    def _itens_do_perfil(
        self, agente: _Agente, perfil: dict[str, Any], consumer: str, objective: str, entrada: str,
        unknowns: list[str],
    ) -> list[_Item]:
        camadas_decl = {str(c.get("id")): c for c in agente.contexto.get("layers") or [] if isinstance(c, dict)}
        por_frontmatter = self._por_camada()
        regras = sorted(perfil.get("rules") or [], key=lambda r: -int(r.get("priority") or 0))
        saida: list[_Item] = []
        vistos: set[str] = set()
        for regra in regras:
            camada = str(regra.get("layer", ""))
            participacao, modo = regra.get("participation", "auto"), regra.get("mode", "inline")
            if participacao == "exclude":
                continue
            if participacao not in {"auto", "include"}:
                unknowns.append(f"camada '{camada}': participação '{participacao}' não suportada")
                continue
            if modo != "inline":
                unknowns.append(f"camada '{camada}': modo '{modo}' não suportado na versão 1 (não incluída)")
                continue
            declarada = camadas_decl.get(camada) or {}
            aplica = declarada.get("appliesTo") or {}
            if aplica.get("objectives") and objective not in aplica["objectives"]:
                continue
            if aplica.get("consumers") and consumer not in aplica["consumers"]:
                continue
            if aplica.get("requiresInput") or declarada.get("itemFilter"):
                unknowns.append(f"camada '{camada}': filtro por entrada não suportado (não incluída)")
                continue
            arquivos = list(por_frontmatter.get(camada, []))
            for binding in declarada.get("bindings") or []:
                if "source" in binding and str(binding["source"]) in self.fontes:
                    fonte = self.fontes[str(binding["source"])]
                    arquivos += self._arquivos_em(
                        str(fonte.get("path") or ""),
                        list(binding.get("include") or fonte.get("include") or []),
                        list(binding.get("exclude") or []) + list(fonte.get("exclude") or []),
                    )
                else:
                    unknowns.append(f"camada '{camada}': binding {sorted(binding)} não suportado")
            arquivos = sorted({a.resolve() for a in arquivos}, key=self._relativo)
            limite = int(regra.get("maxItems") or len(arquivos) or 0)
            if len(arquivos) > limite:
                unknowns.append(f"camada '{camada}': {len(arquivos) - limite} item(ns) além de maxItems")
            orcamento_regra = int(regra.get("maxTokens") or 0)
            usados = 0
            incluidos = 0
            for arquivo in arquivos[:limite]:
                relativo = self._relativo(arquivo)
                if relativo in vistos:
                    continue
                item = _Item(relativo, arquivo.read_bytes(), camada, int(regra.get("priority") or 0))
                if orcamento_regra and usados + item.tokens > orcamento_regra:
                    unknowns.append(f"camada '{camada}': maxTokens da regra atingido em {relativo}")
                    break
                usados += item.tokens
                vistos.add(relativo)
                saida.append(item)
                incluidos += 1
            if regra.get("required") and incluidos == 0:
                unknowns.append(f"camada obrigatória '{camada}' sem itens")
        return saida

    @staticmethod
    def _aplicar_orcamento(itens: list[_Item], orcamento: int, unknowns: list[str]) -> list[_Item]:
        """O agente e o objetivo sempre entram; camadas saem da menor prioridade para a maior."""
        if not orcamento:
            return itens
        fixos, camadas = itens[:2], itens[2:]
        total = sum(i.tokens for i in itens)
        cortados: list[str] = []
        # Menor prioridade primeiro; na mesma prioridade, do fim da ordem declarada.
        ordem = {id(i): n for n, i in enumerate(camadas)}
        for item in sorted(camadas, key=lambda i: (i.prioridade, -ordem[id(i)])):
            if total <= orcamento:
                break
            total -= item.tokens
            cortados.append(item.relativo)
        if cortados:
            unknowns.append(f"orçamento de {orcamento} tokens (aprox.) excedido: fora {', '.join(sorted(cortados))}")
        return fixos + [i for i in camadas if i.relativo not in set(cortados)]
