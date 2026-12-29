"""Integração ``x-seif`` (S6e): identidade de protocolo das skills, à parte.

Registro pelo operador: ``INTEGRACOES_PERMITIDAS=["langchain_seif.adaptadores.seif_protocolo:SeifProtocolo"]``.

Com o comportamento ``x-seif-digest`` ligado no ``protocolo.yaml``, o release guarda em
``extensoes.release["x-seif"]["identidade"]`` o ``version_digest`` do perfil
``agent-skills-dir/1`` de cada skill, com o perfil e o commit do contrato. O cálculo usa o
código de referência ``seif_protocol_contract`` (instalado à parte, opcional),
importado só aqui; sem ele, o campo fica ausente e o preflight avisa. Os digests do
framework (release, ``fixo``, policy) não mudam e não devem ser comparados com estes.

O resto de ``x-seif`` é proveniência de ativos do ``seif-cli`` (rótulo, promoção, digest de
captura): informação, nunca autoridade.
"""

from __future__ import annotations

import importlib
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

PERFIL = "agent-skills-dir/1"


class ExtensaoSeif(BaseModel):
    """Valor de ``x-seif``: proveniência livre e, opcionalmente, a identidade calculada."""

    model_config = ConfigDict(extra="allow")

    identidade: dict[str, Any] | None = None
    # Pod do engine só como referência (S16): nunca criado, ligado nem reconciliado daqui.
    pod: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{0,62}/[a-z0-9][a-z0-9-]{0,62}$")


def referencia() -> Any | None:
    """O módulo ``asset_version_v1`` do contrato, ou ``None`` se o extra não estiver instalado."""
    try:
        return importlib.import_module("seif_protocol_contract.asset_version_v1")
    except ImportError:
        return None


def identidade_de_skill(nome: str, arquivos: dict[str, tuple[bytes, bool]]) -> dict[str, str]:
    """``version_digest`` e ``capture_digest`` de uma skill (caminho relativo → (bytes, executável))."""
    modulo = referencia()
    if modulo is None:
        raise ImportError("seif_protocol_contract não instalado")
    arvore = [modulo.TreeEntry(caminho, "file", dados, executavel)
              for caminho, (dados, executavel) in sorted(arquivos.items())]
    versao = modulo.directory_version(nome, arvore)
    return {"version_digest": versao.version_digest, "capture_digest": versao.capture_digest}


class SeifProtocolo:
    nome = "seif"
    namespace = "x-seif"
    schema_extensao = ExtensaoSeif

    def disponivel(self) -> bool:
        return referencia() is not None

    def identidades(
        self, arquivos_skills: dict[str, bytes], raiz: Path | None, commit: str | None,
    ) -> dict[str, Any] | None:
        """Identidade de cada skill do release (``skills/<id>/...``); ``None`` sem o pacote."""
        if referencia() is None:
            return None
        por_skill: dict[str, dict[str, tuple[bytes, bool]]] = {}
        for caminho, dados in arquivos_skills.items():
            partes = PurePosixPath(caminho).parts
            if len(partes) < 3 or partes[0] != "skills":
                continue
            origem = Path(raiz, *partes) if raiz is not None else None
            executavel = bool(origem and origem.is_file() and origem.stat().st_mode & 0o111)
            por_skill.setdefault(partes[1], {})["/".join(partes[2:])] = (dados, executavel)
        skills: dict[str, Any] = {}
        erros: dict[str, str] = {}
        for nome, arquivos in sorted(por_skill.items()):
            try:
                skills[nome] = identidade_de_skill(nome, arquivos)
            except ValueError as exc:  # AssetError: nome fora do perfil, SKILL.md inválido
                erros[nome] = str(exc) or type(exc).__name__
        resultado: dict[str, Any] = {"perfil": PERFIL, "commit": commit, "skills": skills}
        if erros:
            resultado["recusadas"] = erros
        return resultado

    def validar(self, release: Any) -> Any:
        from langchain_seif.integracao import RelatorioIntegracao

        return RelatorioIntegracao(ok=True)

    def exportar(self, release: Any, destino: Path) -> list[Path]:
        return []
