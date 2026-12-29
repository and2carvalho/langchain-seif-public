"""Fonte de skills em diretórios, confinada ao projeto e à pasta da skill."""

from __future__ import annotations

import warnings
from pathlib import Path, PurePosixPath
from typing import Protocol

from langchain_seif.skills.modelos import SelecaoSkill, SkillManifesto
from langchain_seif.skills.validador import SkillAdulterada, validar_skill


class FonteDeSkills(Protocol):
    def listar(self) -> list[SkillManifesto]: ...

    def manifesto(self, nome: str, selecao: SelecaoSkill | None = None) -> SkillManifesto: ...

    def ler(self, nome: str, caminho: str, selecao: SelecaoSkill | None = None) -> str: ...


class PastaSkills:
    """Lê skills em ``<raiz>/<nome>/SKILL.md`` sem permitir escapar do pacote."""

    def __init__(self, raiz: str | Path, *, limite_bytes: int = 1_000_000):
        if Path(raiz).is_symlink():
            raise ValueError(f"Symlink na raiz das skills: {raiz}")
        self.raiz = Path(raiz).resolve()
        self.limite_bytes = limite_bytes

    def listar(self) -> list[SkillManifesto]:
        manifestos, erros = self.listar_com_erros()
        for erro in erros:
            warnings.warn(
                f"Skill inválida ignorada ({erro['nome']}): {erro['erro']}",
                UserWarning,
                stacklevel=2,
            )
        return manifestos

    def listar_com_erros(self) -> tuple[list[SkillManifesto], list[dict[str, str]]]:
        """Lista skills válidas e devolve erros por diretório sem abortar a varredura."""
        if not self.raiz.is_dir():
            return [], []
        manifestos: list[SkillManifesto] = []
        erros: list[dict[str, str]] = []
        for pasta in sorted(p for p in self.raiz.iterdir() if p.is_dir()):
            if not (pasta / "SKILL.md").is_file():
                continue
            try:
                if not pasta.resolve().is_relative_to(self.raiz):
                    raise ValueError("diretório da skill aponta para fora da raiz")
                manifestos.append(validar_skill(pasta))
            except (OSError, ValueError) as exc:
                erros.append({"nome": pasta.name, "erro": str(exc)})
        return manifestos, erros

    def _raiz_skill(self, nome: str) -> Path:
        if not nome or "/" in nome or "\\" in nome or nome in {".", ".."}:
            raise ValueError("Nome de skill inválido")
        if (self.raiz / nome).is_symlink():
            raise ValueError(f"Symlink na raiz da skill: {nome}")
        try:
            pasta = (self.raiz / nome).resolve(strict=True)
        except FileNotFoundError as exc:
            raise ValueError(f"Skill inexistente: {nome}") from exc
        if not pasta.is_relative_to(self.raiz) or not (pasta / "SKILL.md").is_file():
            raise ValueError(f"Skill inexistente ou fora da raiz: {nome}")
        return pasta

    def manifesto(self, nome: str, selecao: SelecaoSkill | None = None) -> SkillManifesto:
        manifesto = validar_skill(self._raiz_skill(nome))
        if selecao and selecao.modo == "fixo" and selecao.sha256 != manifesto.digest:
            raise SkillAdulterada(
                f"Digest da skill '{nome}' diverge do valor fixado: esperado {selecao.sha256}, atual {manifesto.digest}"
            )
        # O adaptador pasta tem uma versão corrente; modo rotulo/versao é ignorado.
        return manifesto

    def ler(self, nome: str, caminho: str, selecao: SelecaoSkill | None = None) -> str:
        raiz_skill = self._raiz_skill(nome)
        manifesto = self.manifesto(nome, selecao)
        puro = PurePosixPath(caminho)
        if puro.is_absolute() or not caminho or ".." in puro.parts or "\\" in caminho:
            raise ValueError("Caminho deve ser relativo e não pode conter '..'")
        alvo = (raiz_skill / Path(*puro.parts)).resolve(strict=True)
        if not alvo.is_relative_to(raiz_skill):
            raise ValueError("Caminho da skill aponta para fora de seu diretório")
        if not alvo.is_file():
            raise ValueError("Caminho da skill não é um arquivo")
        tamanho = alvo.stat().st_size
        if tamanho > self.limite_bytes:
            raise ValueError(f"Arquivo da skill excede o limite de {self.limite_bytes} bytes")
        conteudo = alvo.read_text(encoding="utf-8")
        if caminho == "SKILL.md":
            from langchain_seif.skills.validador import corpo_skill

            conteudo = corpo_skill(conteudo)
        if len(conteudo.encode("utf-8")) > self.limite_bytes:
            raise ValueError(f"Arquivo da skill excede o limite de {self.limite_bytes} bytes")
        if not manifesto.arquivos:
            raise ValueError("Skill sem arquivos indexados")
        return conteudo
