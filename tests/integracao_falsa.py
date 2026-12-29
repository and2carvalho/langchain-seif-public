"""Adaptador de integração falso, só para os testes da porta (S9c). Não vai no pacote."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from langchain_seif.integracao import RelatorioIntegracao


class ExtensaoExemplo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rotulo: str
    peso: int = 1


class IntegracaoExemplo:
    nome = "exemplo"
    namespace = "x-exemplo"
    schema_extensao = ExtensaoExemplo

    def validar(self, release) -> RelatorioIntegracao:
        avisos = [] if release.extensoes(self.namespace)["release"] else ["release sem extensão x-exemplo"]
        return RelatorioIntegracao(ok=True, avisos=avisos)

    def exportar(self, release, destino: Path) -> list[Path]:
        destino.mkdir(parents=True, exist_ok=True)
        arquivo = destino / "exemplo.json"
        arquivo.write_text(json.dumps({
            "release": release.manifesto.digest, "tools": sorted(t.nome for t in release.manifesto.tools),
            "extensao": release.extensoes(self.namespace)["release"],
        }, sort_keys=True))
        return [arquivo]


class NamespaceErrado(IntegracaoExemplo):
    namespace = "exemplo"


class SemProtocolo:
    nome = "nada"
