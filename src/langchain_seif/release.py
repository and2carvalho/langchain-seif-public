"""Contrato neutro de release e digest canônico dos arquivos do projeto."""

from __future__ import annotations

import re
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from langchain_seif.aceites import ARQUIVO_MEMBROS
from langchain_seif.canonico import digest_json, digest_pasta, digest_yaml
from langchain_seif.membros import MembroProjeto
from langchain_seif.policy import Observabilidade
from langchain_seif.skills.modelos import SelecaoSkill


class RuntimeRelease(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    langchain_seif: str
    langchain: str
    langgraph: str
    seif: str
    seif_cli: str = "desconhecido"
    seif_engine: str = "desconhecido"


class ReleasePin(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tipo: Literal["sha256", "commit"]
    valor: str

    @field_validator("valor")
    @classmethod
    def validar_valor(cls, valor: str, info):
        padrao = r"^sha256:[0-9a-f]{64}$" if info.data.get("tipo") == "sha256" else r"^[0-9a-f]{7,40}$"
        if not re.fullmatch(padrao, valor):
            raise ValueError("Pin deve ser sha256:<64 hex> ou hash de commit Git")
        return valor


class _ReleaseReferencia(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, max_length=200)
    pin: ReleasePin

    @field_validator("id")
    @classmethod
    def validar_id(cls, valor: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}", valor):
            raise ValueError("id de referência não pode conter caminho ou separador de diretório")
        return valor


class ReleaseFonteRef(_ReleaseReferencia):
    pass


class ReleaseToolkitRef(_ReleaseReferencia):
    pass


class ReleaseSkillRef(_ReleaseReferencia):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fonte: Literal["pasta", "langfuse"] = "pasta"
    selecao: SelecaoSkill

    @model_validator(mode="after")
    def pin_coerente_com_selecao(self) -> ReleaseSkillRef:
        # C1: release é produção, e produção só aceita skill fixa.
        if self.selecao.modo != "fixo":
            raise ValueError(
                f"Skill '{self.id}' em release precisa ser 'fixo' (versão e sha256); "
                "'rotulo' vale só em desenvolvimento"
            )
        if self.pin.tipo != "sha256" or self.pin.valor != self.selecao.sha256:
            raise ValueError("Skill fixada precisa usar o mesmo pin sha256 da seleção")
        if self.fonte == "langfuse" and not (self.selecao.versao or "").isdigit():
            raise ValueError(f"Skill '{self.id}' do Langfuse fixada exige a versão numérica")
        return self


class ReleaseGrafoRef(_ReleaseReferencia):
    model_config = ConfigDict(extra="forbid", frozen=True)



class ReleaseFluxoRef(_ReleaseReferencia):
    """Fluxo ``fluxos/<id>.yaml`` fixado por sha256."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    @model_validator(mode="after")
    def pin_sha256(self) -> ReleaseFluxoRef:
        if self.pin.tipo != "sha256":
            raise ValueError("Fluxo exige pin sha256")
        return self


class ReleaseArtefato(BaseModel):
    """Um arquivo do release (``artefatos/<caminho>``) com o sha256 do conteúdo (S9a)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    caminho: str = Field(min_length=1, max_length=400)
    sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    tamanho: int = Field(ge=0)

    @field_validator("caminho")
    @classmethod
    def caminho_relativo(cls, valor: str) -> str:
        partes = valor.split("/")
        if (
            valor.startswith("/") or "\\" in valor or re.match(r"^[A-Za-z]:", valor)
            or any(p in {"", ".", ".."} for p in partes) or any(p.startswith(".") for p in partes)
        ):
            raise ValueError(f"caminho de artefato inválido: {valor!r}")
        return valor


class ReleaseTool(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    nome: str
    max_chamadas: int = Field(ge=1, le=20)
    timeout_ms: int = Field(ge=100, le=30_000)
    aprovacao: Literal["humana", "nenhuma"]


NAMESPACE_RE = re.compile(r"^x-[a-z0-9][a-z0-9-]{0,62}$")


class ReleaseExtensoes(BaseModel):
    """Dados de adaptadores, sempre sob o namespace do adaptador (``x-<nome>``) (S9c).

    ``release`` e ``equipe``: namespace → valor. ``tool`` e ``consumer``: nome → namespace →
    valor. O framework guarda sem interpretar; quem valida é o adaptador registrado.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    release: dict[str, Any] = Field(default_factory=dict)
    tool: dict[str, dict[str, Any]] = Field(default_factory=dict)
    consumer: dict[str, dict[str, Any]] = Field(default_factory=dict)
    equipe: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def namespaces(self) -> ReleaseExtensoes:
        chaves = [*self.release, *self.equipe]
        chaves += [ns for porta in (self.tool, self.consumer) for valores in porta.values() for ns in valores]
        invalidas = sorted({c for c in chaves if not NAMESPACE_RE.match(c)})
        if invalidas:
            raise ValueError(f"extensões fora de um namespace x-<adaptador>: {invalidas}")
        return self

    def namespaces_usados(self) -> set[str]:
        usados = {*self.release, *self.equipe}
        for porta in (self.tool, self.consumer):
            for valores in porta.values():
                usados |= set(valores)
        return usados

    def do_namespace(self, namespace: str) -> dict[str, Any]:
        """Tudo o que o release guarda para um namespace, por escopo."""
        return {
            "release": self.release.get(namespace),
            "equipe": self.equipe.get(namespace),
            "tool": {n: v[namespace] for n, v in self.tool.items() if namespace in v},
            "consumer": {n: v[namespace] for n, v in self.consumer.items() if namespace in v},
        }


class ReleaseDefaultRef(BaseModel):
    """Referência fixada a um item promovido da coleção LANGCHAIN-SEIF-DEFAULTS-v1."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    kind: Literal["skill", "context_policy", "tool"]
    collection_id: str
    collection_version: str
    collection_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    version_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    license: str
    classification: str
    decision_id: str
    decision_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    source_path: str


class ReleaseManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    versao_formato: int = Field(default=1, ge=1)
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    projeto: str
    equipe: str
    fontes: list[ReleaseFonteRef] = Field(default_factory=list)
    toolkits: list[ReleaseToolkitRef] = Field(default_factory=list)
    policy_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    adaptadores: dict[str, str] = Field(default_factory=dict)
    observabilidade: Observabilidade = Field(default_factory=Observabilidade)
    ambientes: list[str] = Field(default_factory=list)
    tools: list[ReleaseTool] = Field(default_factory=list)
    skills: list[ReleaseSkillRef] = Field(default_factory=list)
    grafos: list[ReleaseGrafoRef] = Field(default_factory=list)
    fluxos: list[ReleaseFluxoRef] = Field(default_factory=list)
    artefatos: list[ReleaseArtefato] = Field(default_factory=list)
    membros: list[MembroProjeto] = Field(default_factory=list, exclude_if=lambda membros: not membros)
    defaults: list[ReleaseDefaultRef] = Field(default_factory=list, exclude_if=lambda itens: not itens)
    runtime: RuntimeRelease
    extensoes: ReleaseExtensoes = Field(default_factory=ReleaseExtensoes)

    @field_validator("projeto", "equipe")
    @classmethod
    def nomes_sem_caminho(cls, valor: str) -> str:
        if (
            not valor.strip()
            or Path(valor).is_absolute()
            or re.match(r"^[A-Za-z]:[\\/]", valor)
            or "/" in valor
            or "\\" in valor
            or ".." in valor
        ):
            raise ValueError("projeto/equipe no release devem ser identificadores, não caminhos")
        return valor

    @model_validator(mode="after")
    def sem_caminhos_absolutos(self) -> ReleaseManifest:
        def verificar(valor: Any) -> None:
            if isinstance(valor, str) and (
                Path(valor).is_absolute() or re.match(r"^[A-Za-z]:[\\/]", valor)
            ):
                raise ValueError("ReleaseManifest não pode conter caminhos absolutos")
            if isinstance(valor, dict):
                for chave, item in valor.items():
                    verificar(chave)
                    verificar(item)
            elif isinstance(valor, (list, tuple)):
                for item in valor:
                    verificar(item)

        verificar(self.model_dump(mode="python"))
        if len({artefato.caminho for artefato in self.artefatos}) != len(self.artefatos):
            raise ValueError("O release declara o mesmo caminho de artefato mais de uma vez")
        if len({membro.caminho for membro in self.membros}) != len(self.membros):
            raise ValueError("O release declara o mesmo caminho de membro mais de uma vez")
        return self


def _versao(nome: str) -> str:
    try:
        return version(nome)
    except PackageNotFoundError:
        return "desconhecida"


def runtime_atual(*, seif: str = "não detectado", seif_cli: str = "desconhecido",
                  seif_engine: str = "desconhecido") -> RuntimeRelease:
    return RuntimeRelease(
        langchain_seif=_versao("langchain-seif"),
        langchain=_versao("langchain"),
        langgraph=_versao("langgraph"),
        seif=seif,
        seif_cli=seif_cli,
        seif_engine=seif_engine,
    )


def calcular_digest(projeto: str | Path | dict[str, Any]) -> str:
    """Calcula digest só dos arquivos declarativos que compõem o projeto."""
    if isinstance(projeto, dict):
        return digest_json(projeto)
    raiz = Path(projeto).expanduser().absolute()
    if not raiz.is_dir():
        raise FileNotFoundError(raiz)
    caminhos = [raiz / nome for nome in ("projeto.yaml", "liberacoes.yaml", ARQUIVO_MEMBROS)]
    for nome in ("fontes", "skills", "grafos", "fluxos", "context"):
        pasta = raiz / nome
        caminhos.append(pasta)
        if not pasta.is_symlink():
            caminhos.extend(pasta.rglob("*"))

    def incluir(caminho: Path) -> bool:
        nome = caminho.name
        return (nome not in {".DS_Store", "locais.yaml"} and not nome.startswith((".liberacoes-", "~"))
                and not nome.endswith((".tmp", ".temp", ".swp")))

    return digest_pasta(raiz, caminhos, incluir=incluir)


def calcular_digest_release(manifesto: ReleaseManifest | dict[str, Any]) -> str:
    """Hash do conteúdo do release, incluindo extensões e excluindo o próprio digest."""
    if isinstance(manifesto, ReleaseManifest):
        dados = manifesto.model_dump(mode="json")
    else:
        dados = dict(manifesto)
    dados.pop("digest", None)
    return digest_json(dados)


class FluxoSemPin(ValueError):
    """O projeto tem um fluxo que o release não fixa (ou o pin diverge do arquivo)."""


def referencias_fluxos(projeto: str | Path) -> list[ReleaseFluxoRef]:
    raiz = Path(projeto).expanduser().resolve(strict=True)
    pasta = raiz / "fluxos"
    if not pasta.is_dir():
        return []
    return [
        ReleaseFluxoRef(id=arquivo.stem, pin={
            "tipo": "sha256",
            "valor": digest_yaml(arquivo.read_bytes(), arquivo),
        })
        for arquivo in sorted(pasta.glob("*.yaml"))
        if arquivo.is_file() and not arquivo.is_symlink()
    ]


def verificar_fluxos_do_release(manifesto: ReleaseManifest, projeto: str | Path) -> None:
    """Todo ``fluxos/*.yaml`` precisa constar em ``fluxos`` com o sha256 atual do arquivo."""
    esperados = {ref.id: ref.pin.valor for ref in referencias_fluxos(projeto)}
    fixados = {ref.id: ref.pin.valor for ref in manifesto.fluxos}
    sem_pin = sorted(set(esperados) - set(fixados))
    divergentes = sorted(i for i in esperados if i in fixados and esperados[i] != fixados[i])
    sobrando = sorted(set(fixados) - set(esperados))
    if sem_pin or divergentes or sobrando:
        raise FluxoSemPin(
            f"fluxos sem pin: {sem_pin}; pin divergente do arquivo: {divergentes}; "
            f"pin sem arquivo: {sobrando}"
        )


class SkillSemPin(ValueError):
    """Uma skill do projeto não está fixada no release (ou o pin diverge)."""


def _selecoes_do_projeto(raiz: Path, sessao: Any) -> dict[str, SelecaoSkill]:
    from langchain_seif.skills.selecao import carregar_selecoes

    if sessao is not None:
        return carregar_selecoes(raiz, sessao)
    from langchain_seif.database import criar_sessao_local

    with criar_sessao_local()() as propria:  # o aceite de skills/fontes.yaml vale aqui também
        return carregar_selecoes(raiz, propria)


def referencias_skills(
    projeto: str | Path,
    *,
    fonte: Literal["pasta", "langfuse"] = "pasta",
    sessao: Any = None,
    cliente: Any = None,
) -> list[ReleaseSkillRef]:
    """Referências ``fixo`` de todas as skills do projeto, prontas para o release (C1).

    ``pasta``: digest atual de cada ``skills/<nome>/``. ``langfuse``: resolve cada seleção
    de ``skills/fontes.yaml`` (um rótulo vira a versão para a qual aponta agora).
    """
    raiz = Path(projeto).expanduser().resolve(strict=True)
    if fonte == "pasta":
        from langchain_seif.skills.fontes import PastaSkills

        manifestos, erros = PastaSkills(raiz / "skills").listar_com_erros()
        if erros:
            raise SkillSemPin(f"skills inválidas: {[e['nome'] for e in erros]}")
        pares = [(m.nome, m.digest, None) for m in manifestos]
    else:
        from langchain_seif.skills.langfuse import LangfuseSkills

        origem = LangfuseSkills(_selecoes_do_projeto(raiz, sessao), cliente=cliente)
        manifestos, erros = origem.listar_com_erros()
        if erros:
            raise SkillSemPin("; ".join(f"{e['nome']}: {e['erro']}" for e in erros))
        pares = [(r["nome"], r["digest"], str(r["versao"])) for r in origem.versoes_resolvidas()]
    return [
        ReleaseSkillRef(
            id=nome, fonte=fonte, pin={"tipo": "sha256", "valor": digest},
            selecao={"modo": "fixo", "sha256": digest, **({"versao": versao} if versao else {})},
        )
        for nome, digest, versao in sorted(pares)
    ]


def verificar_skills_do_release(
    manifesto: ReleaseManifest,
    projeto: str | Path,
    *,
    fonte: Literal["pasta", "langfuse"] = "pasta",
    sessao: Any = None,
) -> None:
    """Toda skill da fonte do projeto precisa estar fixada no release.

    ``pasta``: o pin precisa ser o digest atual da pasta. ``langfuse``: cada seleção de
    ``skills/fontes.yaml`` precisa constar; as já fixas no arquivo precisam ter o mesmo pin
    (o conteúdo remoto é conferido na execução, pelo adaptador).
    """
    raiz = Path(projeto).expanduser().resolve(strict=True)
    fixados = {ref.id: ref for ref in manifesto.skills if ref.fonte == fonte}
    if fonte == "pasta":
        esperados = {ref.id: ref.pin.valor for ref in referencias_skills(raiz, fonte="pasta")}
    else:
        selecoes = _selecoes_do_projeto(raiz, sessao)
        esperados = {n: s.sha256 for n, s in selecoes.items()}
    sem_pin = sorted(set(esperados) - set(fixados))
    divergentes = sorted(
        n for n, esperado in esperados.items()
        if n in fixados and esperado is not None and fixados[n].pin.valor != esperado
    )
    if sem_pin or divergentes:
        raise SkillSemPin(f"skills sem pin: {sem_pin}; pin divergente: {divergentes}")


def criar_release_manifest(
    *,
    projeto_dir: str | Path | None = None,
    fonte_skills: Literal["pasta", "langfuse"] = "pasta",
    sessao: Any = None,
    **campos: Any,
) -> ReleaseManifest:
    """Valida referências e sela o manifesto com digest canônico do conteúdo.

    Com ``projeto_dir``, recusa o release se algum fluxo ou skill do projeto estiver sem pin.
    Skills em release são sempre ``fixo`` (C1).
    """
    manifesto = ReleaseManifest(digest="sha256:" + "0" * 64, **campos)
    if projeto_dir is not None:
        verificar_fluxos_do_release(manifesto, projeto_dir)
        verificar_skills_do_release(manifesto, projeto_dir, fonte=fonte_skills, sessao=sessao)
    return manifesto.model_copy(update={"digest": calcular_digest_release(manifesto)})


def referencias_grafos(projeto: str | Path) -> list[ReleaseGrafoRef]:
    raiz = Path(projeto).expanduser().resolve(strict=True)
    arquivo = raiz / "grafos" / "tipos.yaml"
    if not arquivo.is_file():
        return []
    return [ReleaseGrafoRef(
        id="tipos",
        pin={
            "tipo": "sha256",
            "valor": digest_yaml(arquivo.read_bytes(), arquivo),
        },
    )]
