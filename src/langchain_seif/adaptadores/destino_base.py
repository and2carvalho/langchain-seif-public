"""Base dos adaptadores de destino de execução (S20), sobre a porta ``integracao``.

Cada destino (``destino_trinity``, ``destino_openbot``, ``destino_n8n``) herda daqui e
implementa só o que muda: como renderizar os consumers (``_renderizar`` por consumer, ou
``_renderizar_todos`` quando o formato é do conjunto) e como ler de volta o que um destino
devolve (``_ler``). Em comum:

- **Exportação é proposta.** Os arquivos seguem o formato que o exportador real do destino
  produz (``docs/trinity.md`` e ``docs/openbot-portability.md`` do workstation); o que é só deste
  framework (``estado: proposta``, ``verificado_no_destino: false``, digest do release, tools,
  observação) vai num arquivo à parte, ``.langchain-seif/<consumer>.json``, para que os arquivos
  do formato real fiquem sem campos inventados. O formato **não foi conferido contra o
  validador do destino**. Não leva token, credencial nem caminho absoluto (segredos ficam no
  destino); o conteúdo gerado é varrido antes de gravar.
- **Importação é proposta.** Lê um arquivo ou pasta do destino, nunca aplica: toda tool pedida
  entra em ``quarentena`` com aprovação ``humana``; liberação, efeito e aprovação que vierem
  da origem são ignorados e listados. Segredo na origem recusa a importação inteira.
- **Observação.** O adaptador não observa nada no destino: ``observacao()`` devolve
  ``UNAVAILABLE`` (ou ``UNKNOWN`` quando o destino afirma algo). HTTP 2xx de um webhook prova
  só "aceito".

Registro pelo operador: ``INTEGRACOES_PERMITIDAS=["langchain_seif.adaptadores.destino_n8n:N8n", ...]``.
"""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from langchain_seif import destinos as _d
from langchain_seif.integracao import RelatorioIntegracao

_NOME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_TOOL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_ENVELOPE = frozenset({
    "formato", "tipo", "modo", "estado", "verificado_no_destino", "release", "consumer", "agente",
    "objetivos", "conexao", "observacao", "unknowns", "referencia",
})
_AFIRMACOES = frozenset({"recibo", "receipt", "trace", "trace_ref", "execucao", "executado", "status_http"})
_CAMPOS_DA_TOOL = frozenset({"nome", "efeito", "aprovacao", "contrato_digest"})
LIMITE_OBJETIVOS = 100
LIMITE_TOOLS = 200
from langchain_seif.config import pasta_estado

PASTA_LATERAL = pasta_estado(None, ignorar_configurada=True).name
_AGORA = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
LIMITE_URL = 300


def agora() -> str:
    """Horário no formato de ``Date.toISOString()`` do exportador real (``…T…:…:….mmmZ``)."""
    instante = datetime.now(UTC)
    return instante.strftime("%Y-%m-%dT%H:%M:%S.") + f"{instante.microsecond // 1000:03d}Z"


@dataclass(frozen=True)
class Opcoes:
    """Parâmetros de uma exportação que não são do release nem do projeto.

    ``exportado_em`` é o horário gravado nos arquivos (injetável para uma exportação
    reproduzível); ``mcp_url`` é o endereço do servidor MCP, **sem credencial**, que o Trinity
    precisa (``hospedado`` exige https).
    """

    exportado_em: str
    mcp_url: str | None = None


def montar_opcoes(exportado_em: str | None, mcp_url: str | None) -> Opcoes:
    if exportado_em is not None and not _AGORA.match(exportado_em):
        raise _d.DestinoRecusado("exportado_em deve ter a forma 2026-01-31T12:00:00.000Z")
    if mcp_url is not None:
        partes = urlsplit(mcp_url)
        if (len(mcp_url) > LIMITE_URL or partes.scheme not in ("http", "https") or not partes.hostname
                or partes.username or partes.password or partes.query or partes.fragment
                or any(c.isspace() or c in "\\\"'<>`" for c in mcp_url)):
            raise _d.DestinoRecusado("mcp_url deve ser http(s), sem credencial, consulta, fragmento nem espaço")
        _d.conferir_sem_segredos(mcp_url, "mcp_url")
    return Opcoes(exportado_em=exportado_em or agora(), mcp_url=mcp_url)


def varrer_texto(relativo: str, texto: str) -> None:
    """Recusa segredo num arquivo gerado ou lido; ``.env*`` é varrido linha a linha.

    O padrão do núcleo deixa ``\\s*`` atravessar a quebra de linha, então ``SEIF_MCP_TOKEN=``
    vazio seguido de outra variável parece um valor. Em arquivo de variáveis cada linha é uma
    atribuição; fora dele, o texto inteiro é varrido.
    """
    if Path(relativo).name.startswith(".env"):
        for numero, linha in enumerate(texto.splitlines(), 1):
            _d.conferir_sem_segredos(linha, f"{relativo}:{numero}")
    else:
        _d.conferir_sem_segredos(texto, relativo)


def sidecar_de(relativo_consumer: str) -> str:
    return f"{PASTA_LATERAL}/{relativo_consumer}.json"


def ler_arvore(raiz: Path, *, max_arquivos: int = 500, max_profundidade: int = 8) -> dict[str, bytes | None]:
    """Arquivos de uma pasta estrangeira: caminho relativo → bytes (``None`` se passa de ``LIMITE_ENTRADA``).

    Recusa symlink e arquivo especial; não entra em ``.git``; limita quantidade e profundidade.
    Nada é executado nem aberto fora de ``raiz``.
    """
    if raiz.is_symlink() or not raiz.is_dir():
        raise _d.DestinoRecusado(f"origem inexistente ou symlink: {raiz.name}")
    achados: dict[str, bytes | None] = {}
    pilha: list[tuple[Path, int]] = [(raiz, 0)]
    while pilha:
        pasta, nivel = pilha.pop()
        if nivel >= max_profundidade:
            raise _d.DestinoRecusado("pasta profunda demais na origem")
        try:
            entradas = sorted(os.scandir(pasta), key=lambda e: e.name)
        except OSError as exc:
            raise _d.DestinoRecusado(f"pasta ilegível: {pasta.name}") from exc
        for entrada in entradas:
            modo = entrada.stat(follow_symlinks=False).st_mode
            if stat.S_ISLNK(modo):
                raise _d.DestinoRecusado(f"symlink na origem: {entrada.name}")
            if stat.S_ISDIR(modo):
                if entrada.name != ".git":
                    pilha.append((Path(entrada.path), nivel + 1))
            elif stat.S_ISREG(modo):
                relativo = Path(entrada.path).relative_to(raiz).as_posix()
                if len(achados) >= max_arquivos:
                    raise _d.DestinoRecusado("arquivos demais na origem")
                achados[relativo] = None if entrada.stat().st_size > _d.LIMITE_ENTRADA else _d.ler_entrada(entrada.path)
            else:
                raise _d.DestinoRecusado(f"arquivo especial na origem: {entrada.name}")
    return achados


def digest_da_arvore(arquivos: dict[str, bytes | None]) -> str:
    """Digest estável do conjunto lido (caminho e sha256 de cada arquivo)."""
    return _d.sha256("".join(f"{k}\0{_d.sha256(v) if v is not None else 'grande'}\n"
                             for k, v in sorted(arquivos.items())))


class ExtensaoDestino(BaseModel):
    """Valor de ``x-<destino>`` num consumer: onde ele roda e como o destino o chama (sem segredo)."""

    model_config = ConfigDict(extra="forbid")

    modo: Literal["hospedado", "ponte", "incorporado"] | None = None
    referencia: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")


class AdaptadorDestino:
    """Comportamento comum; subclasses definem ``nome`` e os dois ganchos de formato."""

    nome: str = ""
    schema_extensao = ExtensaoDestino

    @property
    def namespace(self) -> str:
        return f"x-{self.nome}"

    # ---- ganchos de formato -------------------------------------------------

    usa_mcp_url = False  # só o destino que precisa do endereço do servidor MCP o aceita

    def _renderizar(self, consumer: str, envelope: dict[str, Any]) -> dict[str, str]:
        """Caminho relativo → texto, para um consumer (formato por consumer)."""
        raise NotImplementedError

    def _renderizar_todos(self, envelopes: list[dict[str, Any]], opcoes: Opcoes) -> dict[str, str]:
        """Caminho relativo → texto, para todos os consumers. O padrão junta ``_renderizar``;
        um formato do conjunto (um pacote com manifesto) sobrescreve isto."""
        arquivos: dict[str, str] = {}
        for envelope in envelopes:
            arquivos.update(self._renderizar(envelope["consumer"], envelope))
        return arquivos

    def _conferir_arquivo(self, relativo: str, texto: str) -> None:
        """Varredura de segredo de um arquivo gerado; um destino pode isentar só o que é código fixo e fixado."""
        varrer_texto(relativo, texto)

    def _ler(self, origem: Path) -> list[dict[str, Any]]:
        """Lê a origem e devolve um dicionário bruto por consumer (``consumer``, ``release_digest``,
        ``instrucoes``, ``objetivos``, ``ignorados``, ``avisos``, ``bruto``)."""
        raise NotImplementedError

    # ---- porta integracao ---------------------------------------------------

    def validar(self, release: Any) -> RelatorioIntegracao:
        relatorio = RelatorioIntegracao(ok=True)
        usada = release.extensoes(self.namespace)
        if usada["release"] is None and not usada["consumer"] and not usada["equipe"] and not usada["tool"]:
            return relatorio
        existentes = set(_d.consumers_do_release(release))
        for consumer in sorted(usada["consumer"]):
            if consumer not in existentes:
                relatorio.ok = False
                relatorio.erros.append(f"{self.namespace}: consumer fora do release: {consumer}")
        obs = _d.observacao()
        relatorio.avisos.append(
            f"{self.namespace}: observação {obs['nivel']} ({obs['motivo']}); a exportação é proposta"
        )
        return relatorio

    def exportar(
        self, release: Any, destino: Path, *, exportado_em: str | None = None, mcp_url: str | None = None,
    ) -> list[Path]:
        """Exporta todos os consumers do release; o modo vem de ``x-<nome>`` do consumer, se houver."""
        return self._exportar(release, Path(destino), None, None, montar_opcoes(exportado_em, mcp_url))

    def exportar_destino(
        self, release: Any, declarado: _d.Destino, pasta: Path, *,
        exportado_em: str | None = None, mcp_url: str | None = None,
    ) -> list[Path]:
        """Exporta só os ``consumers`` da declaração ``execucao.destinos[]``, no modo dela."""
        if declarado.tipo != self.nome:
            raise _d.DestinoRecusado(f"destino {declarado.tipo!r} não é deste adaptador ({self.nome})")
        problemas = _d.conferir_destinos([declarado], release)
        if problemas:
            raise _d.DestinoRecusado("; ".join(problemas))
        return self._exportar(release, Path(pasta), declarado.consumers, declarado.modo,
                              montar_opcoes(exportado_em, mcp_url))

    def _exportar(
        self, release: Any, pasta: Path, escolhidos: list[str] | None, modo: str | None, opcoes: Opcoes,
    ) -> list[Path]:
        if opcoes.mcp_url is not None and not self.usa_mcp_url:
            raise _d.DestinoRecusado(f"{self.namespace} não usa mcp_url")
        consumers = _d.consumers_do_release(release)
        extensoes = release.extensoes(self.namespace)["consumer"]
        envelopes = []
        for consumer in (escolhidos if escolhidos is not None else sorted(consumers)):
            extensao = extensoes.get(consumer) or {}
            envelope = self._envelope(release, consumer, consumers[consumer], modo or extensao.get("modo"))
            if extensao.get("referencia"):
                envelope["referencia"] = extensao["referencia"]
            _d.conferir_sem_segredos(envelope, f"exportação/{consumer}")
            envelopes.append(envelope)
        arquivos = self._renderizar_todos(envelopes, opcoes)
        for relativo, texto in arquivos.items():
            self._conferir_arquivo(relativo, texto)
        return [_d.escrever_confinado(pasta, relativo, texto) for relativo, texto in sorted(arquivos.items())]

    def _envelope(self, release: Any, consumer: str, dados: dict[str, Any], modo: str | None) -> dict[str, Any]:
        unknowns = ["endpoint e credenciais do destino (ficam no destino)",
                    "formato não conferido contra o validador do destino"]
        if modo is None:
            unknowns.append("modo de conexão não declarado")
        return {
            "formato": _d.FORMATO_EXPORTACAO, "tipo": self.nome, "modo": modo,
            "estado": "proposta", "verificado_no_destino": False,
            "release": {"digest": release.manifesto.digest, "policy_digest": release.manifesto.policy_digest,
                        "projeto": release.manifesto.projeto, "equipe": release.manifesto.equipe},
            "consumer": consumer,
            "agente": {"nome": dados["agente"], "instrucoes": dados["instrucoes"],
                       "instrucoes_sha256": _d.sha256(dados["instrucoes"])},
            "objetivos": dados["objetivos"],
            "conexao": {"modo": modo, "segredos": "ficam no destino: este arquivo não leva token nem credencial"},
            "observacao": _d.observacao(),
            "unknowns": unknowns,
        }

    @staticmethod
    def _lateral(envelope: dict[str, Any], extras: list[str] | None = None) -> dict[str, str]:
        """O envelope sem o texto das instruções (que já vai no arquivo do formato), em ``.langchain-seif/``."""
        agente = {k: v for k, v in envelope["agente"].items() if k != "instrucoes"}
        doc = {**envelope, "agente": agente, "unknowns": [*envelope["unknowns"], *(extras or [])]}
        texto = json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        return {sidecar_de(envelope["consumer"]): texto}

    def _ler_lateral(
        self, arquivos: dict[str, bytes | None], consumer: str, avisos: list[str],
    ) -> dict[str, Any] | None:
        """O ``.langchain-seif/<consumer>.json`` da origem, se for deste tipo e deste consumer.

        É dado de origem, como qualquer outro: o que ele afirma só passa pelo mesmo filtro da
        importação (tools em quarentena, estado e liberação ignorados).
        """
        dados = arquivos.get(sidecar_de(consumer))
        if dados is None:
            return None
        try:
            doc = json.loads(dados.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            avisos.append(f"{sidecar_de(consumer)} ilegível: ignorado")
            return None
        if not isinstance(doc, dict) or doc.get("consumer") != consumer or doc.get("tipo") not in (None, self.nome):
            avisos.append(f"{sidecar_de(consumer)} não é deste consumer ou tipo: ignorado")
            return None
        return doc

    # ---- importação como proposta -------------------------------------------

    def importar(self, origem: Path | str, *, raiz: Path | str | None = None, release: Any = None) -> dict[str, Any]:
        """Lê a origem do destino e devolve uma **proposta**; grava em ``propostas/`` se ``raiz``.

        Com ``release``, aponta divergências (consumer ou tool fora do release, digest diferente,
        aprovação mais frouxa, contrato diferente). Nada é aplicado.
        """
        origem = Path(origem)
        lidos = self._ler(origem)
        if not lidos:
            raise _d.DestinoRecusado(f"nada a importar em {origem.name}")
        conhecidos = _d.consumers_do_release(release) if release is not None else None
        consumers, ignorados, divergencias, avisos = [], [], [], []
        digest_origem: list[str] = []
        afirma = False
        for lido in lidos:
            _d.conferir_sem_segredos(lido["bruto"], f"origem/{lido.get('consumer')}")
            if lido.get("instrucoes") is not None:
                _d.conferir_sem_segredos(lido["instrucoes"], f"instrucoes/{lido.get('consumer')}")
            consumers.append(self._consumer(lido, release, conhecidos, divergencias))
            ignorados += lido["ignorados"]
            avisos += lido["avisos"]
            digest_origem.append(lido["bruto_digest"])
            afirma = afirma or lido["afirma_observacao"]
        proposta = _d.montar_proposta(
            tipo=self.nome, origem=origem.name, origem_digest=_d.sha256("\n".join(sorted(digest_origem))),
            consumers=consumers, ignorados=ignorados, divergencias=divergencias, avisos=avisos,
            afirmacao_do_destino=afirma,
        )
        if raiz is not None:
            proposta["arquivo"] = _d.gravar_proposta(proposta, raiz)
        return proposta

    def _consumer(
        self, lido: dict[str, Any], release: Any, conhecidos: dict[str, dict[str, Any]] | None,
        divergencias: list[str],
    ) -> dict[str, Any]:
        consumer = str(lido.get("consumer") or "")
        if not _d.ID_CONSUMER.match(consumer):
            raise _d.DestinoRecusado(f"consumer com id fora do formato: {consumer!r}")
        objetivos = lido.get("objetivos") or {}
        if not isinstance(objetivos, dict) or len(objetivos) > LIMITE_OBJETIVOS:
            raise _d.DestinoRecusado(f"{consumer}: objetivos malformados ou em excesso")
        atual = (conhecidos or {}).get(consumer)
        if conhecidos is not None and atual is None:
            divergencias.append(f"consumer fora do release: {consumer}")
        digest = lido.get("release_digest")
        if release is not None:
            if digest is None:
                divergencias.append(f"{consumer}: origem sem release_digest")
            elif digest != release.manifesto.digest:
                divergencias.append(f"{consumer}: release_digest da origem difere do release")
        saida: dict[str, list[dict[str, Any]]] = {}
        for objetivo, itens in sorted(objetivos.items()):
            if not _NOME.match(str(objetivo)) or not isinstance(itens, list) or len(itens) > LIMITE_TOOLS:
                raise _d.DestinoRecusado(f"{consumer}: objetivo malformado: {objetivo!r}")
            do_release = {t["nome"]: t for t in ((atual or {}).get("objetivos") or {}).get(objetivo, [])}
            tools = []
            for item in itens:
                nome, pedido = self._tool(item, consumer, lido["ignorados"])
                esperado = do_release.get(nome)
                no_release = None if conhecidos is None else esperado is not None
                if no_release is False:
                    divergencias.append(f"{consumer}/{objetivo}: tool fora do release: {nome}")
                elif esperado is not None:
                    if pedido.get("aprovacao") == "nenhuma" and esperado["aprovacao"] != "nenhuma":
                        divergencias.append(f"{consumer}/{objetivo}/{nome}: a origem pede aprovação mais "
                                            "frouxa que o release (ignorado)")
                    if pedido.get("contrato_digest") not in (None, esperado["contrato_digest"]):
                        divergencias.append(f"{consumer}/{objetivo}/{nome}: contrato_digest difere do release")
                tools.append(_d.tool_proposta(nome, no_release=no_release))
            saida[str(objetivo)] = sorted(tools, key=lambda t: t["nome"])
        instrucoes = lido.get("instrucoes")
        return {
            "consumer": consumer, "objetivos": saida,
            "instrucoes": None if instrucoes is None else {
                "sha256": _d.sha256(instrucoes), "trecho": instrucoes[:_d.LIMITE_TRECHO],
                "truncado": len(instrucoes) > _d.LIMITE_TRECHO},
        }

    @staticmethod
    def _tool(item: Any, consumer: str, ignorados: list[str]) -> tuple[str, dict[str, Any]]:
        pedido = item if isinstance(item, dict) else {"nome": item}
        nome = str(pedido.get("nome") or "")
        if not _TOOL.match(nome):
            raise _d.DestinoRecusado(f"{consumer}: tool com nome fora do formato: {nome!r}")
        for chave in sorted(set(pedido) - _CAMPOS_DA_TOOL):
            ignorados.append(f"tool:{nome}:{chave}")
        return nome, pedido

    def _de_envelope(
        self, bruto: dict[str, Any], dados: bytes, *, instrucoes: str | None = None,
    ) -> dict[str, Any]:
        """Normaliza um envelope ``langchain-seif.destino-export.v1`` (ou o que sobrou dele)."""
        if bruto.get("tipo") not in (None, self.nome):
            raise _d.DestinoRecusado(f"a origem é de outro tipo: {bruto.get('tipo')!r}")
        ignorados = [f"{self.nome}:campo:{chave}" for chave in sorted(set(bruto) - _ENVELOPE)]
        avisos = []
        if bruto.get("estado") not in (None, "proposta"):
            ignorados.append(f"{self.nome}:estado:{bruto.get('estado')}")
            avisos.append("a origem declara um estado diferente de proposta: ignorado")
        agente = bruto.get("agente") if isinstance(bruto.get("agente"), dict) else {}
        observada = bruto.get("observacao") if isinstance(bruto.get("observacao"), dict) else {}
        afirma = bool(set(bruto) & _AFIRMACOES) or observada.get("nivel") not in (
            None, _d.NIVEL_INDISPONIVEL, _d.NIVEL_DESCONHECIDO)
        texto = instrucoes if instrucoes is not None else agente.get("instrucoes")
        return {
            "consumer": bruto.get("consumer"),
            "release_digest": (bruto.get("release") or {}).get("digest") if isinstance(bruto.get("release"), dict) else None,
            "instrucoes": texto if isinstance(texto, str) else None,
            "objetivos": bruto.get("objetivos") or {}, "ignorados": ignorados, "avisos": avisos,
            "afirma_observacao": afirma, "bruto": bruto, "bruto_digest": _d.sha256(dados),
        }
