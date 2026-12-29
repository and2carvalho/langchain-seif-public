"""Adaptador ``langfuse`` da porta de skills (S8c).

Lê o manifesto e os arquivos de uma skill do Langfuse por **rótulo** ou **versão**
(``GET /api/public/skills/{nome}``, com o conteúdo inline). Credenciais só por variável de
ambiente (``LANGFUSE_PUBLIC_KEY``, ``LANGFUSE_SECRET_KEY``, ``LANGFUSE_BASE_URL``).

Regras:
- A versão é resolvida **uma vez por instância** (uma instância por execução) e fica
  fixa durante ela, como o Langfuse recomenda; ``versoes_resolvidas`` vai para o trace.
- Cada arquivo tem o conteúdo conferido contra o ``sha256Hash`` (base64) do manifesto.
- ``fixo`` exige versão e o ``sha256`` do nosso digest (o mesmo do adaptador ``pasta``);
  divergência levanta ``SkillAdulterada``.
- Skill não concede tool: o frontmatter só vira texto, como no adaptador ``pasta``.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from langchain_seif.skills.modelos import SelecaoSkill, SkillArquivo, SkillManifesto
from langchain_seif.skills.validador import (
    ErroSkill,
    SkillAdulterada,
    _digest_registros,
    _separar_frontmatter,
    corpo_skill,
)

VARIAVEIS = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")
URL_PADRAO = "https://cloud.langfuse.com"


class LangfuseSkillsIndisponivel(ErroSkill):
    """Credenciais ausentes, servidor fora do ar ou resposta inválida."""


LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})
NOME_SKILL_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def validar_url_base(base: str) -> str:
    """Só ``https``; ``http`` apenas em loopback (as credenciais vão em Basic auth)."""
    url = urlsplit(base.strip())
    host = (url.hostname or "").lower()
    if not host or url.username or url.password or url.query or url.fragment:
        raise LangfuseSkillsIndisponivel(f"LANGFUSE_BASE_URL inválida: {base!r}")
    if url.scheme == "https" or (url.scheme == "http" and host in LOOPBACK):
        return base.strip().rstrip("/")
    raise LangfuseSkillsIndisponivel(
        "LANGFUSE_BASE_URL precisa usar https (http só para localhost, 127.0.0.1 ou ::1)"
    )


def validar_nome_skill(nome: str) -> str:
    if not isinstance(nome, str) or len(nome) > 64 or not NOME_SKILL_RE.fullmatch(nome):
        raise ErroSkill(f"Nome de skill inválido: {nome!r}")
    return nome


def credenciais_langfuse() -> tuple[str, str, str]:
    faltam = [nome for nome in VARIAVEIS if not os.environ.get(nome)]
    if faltam:
        raise LangfuseSkillsIndisponivel(f"Variáveis de ambiente ausentes: {', '.join(faltam)}")
    base = os.environ.get("LANGFUSE_BASE_URL") or os.environ.get("LANGFUSE_HOST") or URL_PADRAO
    return os.environ["LANGFUSE_PUBLIC_KEY"], os.environ["LANGFUSE_SECRET_KEY"], validar_url_base(base)


def _sha256_b64(dados: bytes) -> str:
    return base64.b64encode(hashlib.sha256(dados).digest()).decode("ascii")


class LangfuseSkills:
    """Fonte de skills do Langfuse para as skills selecionadas (nome → seleção)."""

    def __init__(
        self,
        selecoes: dict[str, SelecaoSkill],
        *,
        cliente: httpx.Client | None = None,
        limite_bytes: int = 1_000_000,
        timeout_s: float = 10.0,
        observador: Any = None,
    ):
        for nome in selecoes:
            validar_nome_skill(nome)
        self.selecoes = dict(selecoes)
        self.limite_bytes = limite_bytes
        self._cliente = cliente
        self._timeout = timeout_s
        self._observador = observador
        self._resolvidas: dict[str, tuple[SkillManifesto, dict[str, str], dict[str, Any]]] = {}

    # ------------------------------------------------------------------ rede

    def _http(self) -> httpx.Client:
        if self._cliente is None:
            publica, secreta, base = credenciais_langfuse()
            self._cliente = httpx.Client(
                base_url=base, auth=(publica, secreta), timeout=self._timeout
            )
        return self._cliente

    def _buscar(self, nome: str, selecao: SelecaoSkill) -> dict[str, Any]:
        params: dict[str, Any] = {"includeContent": "true"}
        if selecao.modo == "fixo":
            if not selecao.versao or not selecao.versao.isdigit():
                raise ErroSkill(f"Skill '{nome}' fixa exige 'versao' numérica do Langfuse")
            params["version"] = int(selecao.versao)
        else:
            params["label"] = selecao.rotulo
        try:
            segmento = quote(validar_nome_skill(nome), safe="")
            resposta = self._http().get(f"/api/public/skills/{segmento}", params=params)
        except httpx.HTTPError as exc:
            raise LangfuseSkillsIndisponivel(f"Langfuse inacessível: {type(exc).__name__}") from exc
        if resposta.status_code == 404:
            raise ErroSkill(f"Skill inexistente no Langfuse: {nome}")
        if resposta.status_code >= 400:
            raise LangfuseSkillsIndisponivel(f"Langfuse respondeu {resposta.status_code} para '{nome}'")
        try:
            return resposta.json()
        except ValueError as exc:
            raise LangfuseSkillsIndisponivel("Langfuse devolveu JSON inválido") from exc

    # ------------------------------------------------------------------ resolução

    def _resolver(self, nome: str) -> tuple[SkillManifesto, dict[str, str], dict[str, Any]]:
        if nome in self._resolvidas:  # fixa durante a execução
            return self._resolvidas[nome]
        selecao = self.selecoes.get(nome)
        if selecao is None:
            raise ErroSkill(f"Skill não selecionada para o Langfuse: {nome}")
        dados = self._buscar(nome, selecao)
        conteudos: dict[str, str] = {}
        registros: list[SkillArquivo] = []
        total = 0
        for arquivo in dados.get("files") or []:
            caminho = str(arquivo.get("path", ""))
            puro = PurePosixPath(caminho)
            if not caminho or puro.is_absolute() or ".." in puro.parts or "\\" in caminho:
                raise SkillAdulterada(f"Caminho inválido no manifesto de '{nome}': {caminho!r}")
            conteudo = arquivo.get("content")
            if not isinstance(conteudo, str):
                raise LangfuseSkillsIndisponivel(f"Arquivo sem conteúdo inline: {nome}/{caminho}")
            dados_bytes = conteudo.encode("utf-8")
            if _sha256_b64(dados_bytes) != arquivo.get("sha256Hash"):
                raise SkillAdulterada(f"Conteúdo de {nome}/{caminho} diverge do sha256Hash do manifesto")
            total += len(dados_bytes)
            if total > self.limite_bytes:
                raise ErroSkill(f"Skill '{nome}' excede o limite de {self.limite_bytes} bytes")
            conteudos[caminho] = conteudo
            registros.append(SkillArquivo(
                caminho=caminho, sha256="sha256:" + hashlib.sha256(dados_bytes).hexdigest(),
                tamanho=len(dados_bytes),
            ))
        if "SKILL.md" not in conteudos:
            raise ErroSkill(f"Skill '{nome}' sem SKILL.md no Langfuse")
        meta, _ = _separar_frontmatter(conteudos["SKILL.md"])
        if meta.get("name") != nome or dados.get("name", nome) != nome:
            raise ErroSkill(f"O nome no SKILL.md de '{nome}' não coincide")
        registros.sort(key=lambda r: r.caminho)
        manifesto = SkillManifesto(
            nome=nome,
            descricao=str(meta.get("description") or dados.get("description") or ""),
            licenca=meta.get("license"),
            compatibilidade=meta.get("compatibility"),
            metadata={str(k): str(v) for k, v in (meta.get("metadata") or {}).items()},
            allowed_tools=meta.get("allowed-tools"),
            arquivos=tuple(registros),
            digest=_digest_registros(registros),
        )
        if selecao.modo == "fixo" and selecao.sha256 != manifesto.digest:
            raise SkillAdulterada(
                f"Digest da skill '{nome}' diverge do valor fixado: esperado {selecao.sha256}, "
                f"atual {manifesto.digest}"
            )
        referencia = {
            "nome": nome, "fonte": "langfuse", "modo": selecao.modo,
            "rotulo": selecao.rotulo, "versao": dados.get("version"), "digest": manifesto.digest,
        }
        self._resolvidas[nome] = (manifesto, conteudos, referencia)
        if self._observador is not None:
            dados = {("skill" if k == "nome" else k): v for k, v in referencia.items()}
            self._observador.evento("skill_resolvida", **dados)
        return self._resolvidas[nome]

    # ------------------------------------------------------------------ FonteDeSkills

    def listar(self) -> list[SkillManifesto]:
        manifestos, _ = self.listar_com_erros()
        return manifestos

    def listar_com_erros(self) -> tuple[list[SkillManifesto], list[dict[str, str]]]:
        manifestos, erros = [], []
        for nome in sorted(self.selecoes):
            try:
                manifestos.append(self._resolver(nome)[0])
            except ErroSkill as exc:
                erros.append({"nome": nome, "erro": str(exc)})
        return manifestos, erros

    def manifesto(self, nome: str, selecao: SelecaoSkill | None = None) -> SkillManifesto:
        manifesto = self._resolver(nome)[0]
        if selecao and selecao.modo == "fixo" and selecao.sha256 != manifesto.digest:
            raise SkillAdulterada(f"Digest da skill '{nome}' diverge do valor fixado")
        return manifesto

    def ler(self, nome: str, caminho: str, selecao: SelecaoSkill | None = None) -> str:
        self.manifesto(nome, selecao)
        conteudos = self._resolver(nome)[1]
        if caminho not in conteudos:
            raise ValueError(f"Arquivo inexistente na skill '{nome}': {caminho}")
        conteudo = conteudos[caminho]
        return corpo_skill(conteudo) if caminho == "SKILL.md" else conteudo

    def versoes_resolvidas(self) -> list[dict[str, Any]]:
        """Nome, modo, rótulo, versão e digest de cada skill usada nesta execução."""
        return [self._resolvidas[n][2] for n in sorted(self._resolvidas)]
