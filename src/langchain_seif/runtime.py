"""Runtime de cliente (S9a): ``carregar(release)`` sem o estúdio, o banco do projeto nem a API.

``verificar_release`` confere a integridade: o digest do ``release.json`` e o ``sha256`` e o
tamanho de **cada** arquivo de ``artefatos/``, sem arquivo a mais, a menos ou symlink.
``carregar`` além disso:
- recusa tool que não esteja liberada e skill que não seja ``fixo``, **sem depender de
  ``LANGCHAIN_SEIF_AMBIENTE``** (o release já é produção);
- confere as skills embutidas contra o pin e as invariantes contra as tools;
- confere o bloco ``runtime`` com o ambiente (versão maior; em ``0.x``, a menor);
- monta a equipe num banco **efêmero em memória**, para usar o mesmo contrato de execução
  do estúdio (aprovação antes do despacho, limites, ``call_id``, registro de intenção).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from langchain_seif.canonico import digest_yaml, ler_json
from langchain_seif.release import (
    ReleaseManifest,
    RuntimeRelease,
    calcular_digest_release,
    runtime_atual,
)

LIMITE_MANIFESTO = 5_000_000

__all__ = [
    "ReleaseAdulterado",
    "ReleaseCarregado",
    "ReleaseRecusadoNaCarga",
    "ReleaseSemAncora",
    "RuntimeIncompativel",
    "carregar",
    "verificar_release",
]


class ReleaseAdulterado(ValueError):
    """O conteúdo não confere com o digest ou com os sha256 do manifesto."""


class ReleaseSemAncora(ValueError):
    """O cliente não informou o digest esperado (a âncora de confiança fora do release)."""


class ReleaseRecusadoNaCarga(ValueError):
    """O release está íntegro, mas viola uma regra de produção."""


class RuntimeIncompativel(RuntimeError):
    """As versões do ambiente não são compatíveis com as do release."""


def _sha(dados: bytes) -> str:
    return "sha256:" + hashlib.sha256(dados).hexdigest()


def verificar_release(caminho: str | Path) -> ReleaseManifest:
    """Integridade do release; devolve o manifesto validado."""
    pasta = Path(caminho).resolve(strict=True)
    arquivo = pasta / "release.json"
    if not arquivo.is_file() or arquivo.is_symlink() or arquivo.stat().st_size > LIMITE_MANIFESTO:
        raise ReleaseAdulterado("release.json ausente, symlink ou grande demais")
    try:
        dados = ler_json(arquivo.read_text(encoding="utf-8"))
        manifesto = ReleaseManifest.model_validate(dados)
    except ValueError as exc:
        raise ReleaseAdulterado(f"release.json inválido: {exc}") from exc
    if calcular_digest_release(dados) != manifesto.digest:
        raise ReleaseAdulterado("o digest do release.json não confere com o conteúdo")
    base = pasta / "artefatos"
    esperados = {a.caminho: a for a in manifesto.artefatos}
    encontrados: set[str] = set()
    if base.exists():
        for item in base.rglob("*"):
            if item.is_symlink():
                raise ReleaseAdulterado(f"symlink no release: {item.relative_to(base)}")
            if item.is_file():
                encontrados.add(item.relative_to(base).as_posix())
    if encontrados != set(esperados):
        raise ReleaseAdulterado(
            f"arquivos divergentes do manifesto: a mais {sorted(encontrados - set(esperados))}, "
            f"faltando {sorted(set(esperados) - encontrados)}"
        )
    for caminho_rel, artefato in esperados.items():
        dados = (base / caminho_rel).read_bytes()
        if len(dados) != artefato.tamanho or _sha(dados) != artefato.sha256:
            raise ReleaseAdulterado(f"conteúdo adulterado: {caminho_rel}")
    if manifesto.defaults:
        _verificar_defaults_do_release(manifesto)
    return manifesto


def _verificar_defaults_do_release(manifesto: ReleaseManifest) -> None:
    from langchain_seif.defaults import DefaultsError, load_default_collection

    digests = {ref.collection_digest for ref in manifesto.defaults}
    if len(digests) != 1:
        raise ReleaseAdulterado("o release referencia mais de um collection_digest de defaults")
    expected_digest = next(iter(digests))
    try:
        collection = load_default_collection(expected_digest=expected_digest)
    except DefaultsError as exc:
        raise ReleaseAdulterado(f"coleção de defaults inválida: {exc}") from exc
    by_id = {item.id: item for item in collection.items}
    for ref in manifesto.defaults:
        item = by_id.get(ref.id)
        if item is None:
            raise ReleaseAdulterado(f"default desconhecido na coleção pinada: {ref.id}")
        if (
            ref.kind != item.kind
            or ref.collection_id != collection.collection_id
            or ref.collection_version != collection.version
            or ref.digest != item.digest
            or ref.version_digest != item.origin.version_digest
            or ref.license != item.license
            or ref.classification != item.classification
            or ref.decision_id != item.promotion.decision_id
            or ref.decision_digest != item.promotion.decision_digest
            or ref.source_path != item.origin.source_path
        ):
            raise ReleaseAdulterado(f"referência de default divergente da coleção pinada: {ref.id}")


def _compativel(registrada: str, atual: str) -> bool:
    try:
        a = [int(x) for x in registrada.split("+")[0].split(".")[:2]]
        b = [int(x) for x in atual.split("+")[0].split(".")[:2]]
    except ValueError:
        return registrada == atual
    return a[0] == b[0] and (a[0] != 0 or a[1] == b[1])


def conferir_runtime(registrado: RuntimeRelease, atual: RuntimeRelease | None = None) -> list[str]:
    """Divergências de versão; incompatível levanta, compatível vira aviso."""
    atual = atual or runtime_atual()
    avisos, incompativeis = [], []
    for nome in ("langchain_seif", "langchain", "langgraph"):
        antes, agora = getattr(registrado, nome), getattr(atual, nome)
        if antes == agora:
            continue
        (avisos if _compativel(antes, agora) else incompativeis).append(f"{nome}: {antes} → {agora}")
    if incompativeis:
        raise RuntimeIncompativel(f"versões incompatíveis com o release: {'; '.join(incompativeis)}")
    return avisos


class _SkillsDoRelease:
    """Skills embutidas no release, sempre conferidas contra o pin ``fixo``."""

    def __init__(self, raiz: Path, selecoes: dict[str, Any]):
        from langchain_seif.skills.fontes import PastaSkills

        self._pasta = PastaSkills(raiz)
        self.selecoes = selecoes

    def listar(self) -> list[Any]:
        return [self.manifesto(nome) for nome in sorted(self.selecoes)]

    def listar_com_erros(self) -> tuple[list[Any], list[dict[str, str]]]:
        return self.listar(), []

    def manifesto(self, nome: str, selecao: Any = None) -> Any:
        if nome not in self.selecoes:
            raise ValueError(f"Skill fora do release: {nome}")
        return self._pasta.manifesto(nome, self.selecoes[nome])

    def ler(self, nome: str, caminho: str, selecao: Any = None) -> str:
        if nome not in self.selecoes:
            raise ValueError(f"Skill fora do release: {nome}")
        return self._pasta.ler(nome, caminho, self.selecoes[nome])


@dataclass
class ReleaseCarregado:
    pasta: Path
    manifesto: ReleaseManifest
    avisos: list[str] = field(default_factory=list)
    _sessao: Session | None = None
    _skills: _SkillsDoRelease | None = None
    membros: dict[str, ReleaseCarregado] = field(default_factory=dict)

    @property
    def raiz(self) -> Path:
        return self.pasta / "artefatos"

    def fechar(self) -> None:
        """Encerra as sessões e os bancos efêmeros do release e de cada membro."""
        for membro in self.membros.values():
            membro.fechar()
        if self._sessao is not None:
            engine = self._sessao.bind
            self._sessao.close()
            engine.dispose()
            self._sessao = None

    def _agente(self, agente: str | None) -> Any:
        from langchain_seif.models import AgenteClasse

        agentes = sorted(self._sessao.query(AgenteClasse).all(), key=lambda a: a.nome)
        if agente is None:
            if len(agentes) != 1:
                raise LookupError(f"Escolha o agente: {[a.nome for a in agentes]}")
            return agentes[0]
        for candidato in agentes:
            if agente in {candidato.nome, candidato.consumer_id}:
                return candidato
        raise LookupError(f"Agente fora do release: {agente}")

    @staticmethod
    def _objetivo(agente: Any, objetivo: str | None) -> Any:
        if objetivo is None:
            if len(agente.objetivos) != 1:
                raise LookupError(f"Escolha o objetivo: {[o.nome for o in agente.objetivos]}")
            return agente.objetivos[0]
        for candidato in agente.objetivos:
            if candidato.nome == objetivo:
                return candidato
        raise LookupError(f"Objetivo fora do release: {objetivo}")

    def _provedores(self, provedores: Any, funcoes: dict[str, Any] | None) -> Any:
        """``funcoes`` (nome da tool → função) dispensa o cliente de montar provedores."""
        if provedores is not None or not funcoes:
            return provedores
        from langchain_seif.langchain_tools import criar_provedores_padrao
        from langchain_seif.tools.contexto_tool import funcoes_python_padrao
        from langchain_seif.tools.python_provider import PythonToolProvider

        mapa = dict(criar_provedores_padrao(self._sessao))
        mapa["python"] = PythonToolProvider({**funcoes_python_padrao(), **funcoes})
        return mapa

    def extensoes(self, namespace: str) -> dict[str, Any]:
        """O que o release guarda para um adaptador (``x-<nome>``), por escopo."""
        return self.manifesto.extensoes.do_namespace(namespace)

    def validar_integracoes(self, registradas: dict[str, Any] | None = None) -> dict[str, Any]:
        """Schema de cada namespace e o ``validar`` de cada adaptador registrado."""
        from langchain_seif.integracao import conferir_extensoes, integracoes_registradas

        registradas = integracoes_registradas() if registradas is None else registradas
        relatorio = conferir_extensoes(self.manifesto.extensoes, registradas)
        adaptadores = {ns: a.validar(self) for ns, a in sorted(registradas.items())}
        return {"extensoes": relatorio, "adaptadores": adaptadores}

    def contratos_das_tools(self) -> dict[str, dict[str, Any]]:
        """Nome da tool → ``contrato_digest`` e o pin da fonte dela neste release."""
        from langchain_seif.models import Comando

        pins = {f.id: f.pin.valor for f in self.manifesto.fontes}
        return {
            (c.nome_tool or c.nome): {"contrato_digest": c.contrato_digest,
                                      "pin": pins.get(c.fonte.nome) if c.fonte is not None else None}
            for c in self._sessao.query(Comando)
        }

    def registrar_execucao(
        self, estado: dict[str, Any], *, thread_id: str, funcoes_revisao: str | None = None,
        trace_ref: str | None = None, extensoes: dict[str, Any] | None = None, destino: Path | None = None,
        observado_por: str = "langchain-seif", verificadas: Any = (),
    ) -> dict[str, Any]:
        """``execucao.json`` desta execução (só referências); grava em ``destino`` se informado.

        ``estado`` é o estado final do grafo; ``funcoes_revisao`` é a revisão do pacote de
        funções Python do cliente (por exemplo o commit), que o release não conhece.
        ``verificadas`` são os ``call_id`` cujo resultado o cliente verificou por fora (sobem
        de ``terminou`` para ``resultado-verificado``); ``observado_por`` é quem observou.
        """
        from langchain_seif.execucao import gravar_registro, montar_registro

        registro = montar_registro(
            execucao_id=thread_id, mensagens=estado.get("messages") or [], tools=self.contratos_das_tools(),
            policy_digest=self.manifesto.policy_digest, release_digest=self.manifesto.digest,
            funcoes_revisao=funcoes_revisao, trace_ref=trace_ref, extensoes=extensoes,
            observado_por=observado_por, verificadas=verificadas,
        )
        if destino is not None:
            gravar_registro(registro, Path(destino))
        return registro

    def agentes(self) -> dict[str, list[str]]:
        from langchain_seif.models import AgenteClasse

        return {a.nome: sorted(o.nome for o in a.objetivos) for a in self._sessao.query(AgenteClasse)}

    def grafo(
        self,
        agente: str | None = None,
        objetivo: str | None = None,
        *,
        model_factory: Any = None,
        provedores: Any = None,
        checkpointer: Any = None,
        resolver: Any = None,
        observador: Any = None,
        funcoes: dict[str, Any] | None = None,
    ) -> Any:
        """O agente pronto (``AgenteSeif``), com checkpointer em memória por padrão."""
        from langchain_seif.graph import construir_agente

        alvo = self._agente(agente)
        alvo_objetivo = self._objetivo(alvo, objetivo)
        return construir_agente(
            alvo.id, alvo_objetivo.nome, sessao=self._sessao, model_factory=model_factory,
            provedores=self._provedores(provedores, funcoes), checkpointer=checkpointer or InMemorySaver(),
            resolver=resolver, observador=observador, exigir_preflight=False,
            raiz=self.raiz, fonte_skills=self._skills if self._skills.selecoes else None,
            selecoes_skills=self._skills.selecoes,
        )

    def toolkit(
        self, agente: str | None = None, objetivo: str | None = None, *,
        provedores: Any = None, funcoes: dict[str, Any] | None = None,
    ) -> list[Any]:
        """As tools do objetivo, já com o contrato de execução (registro de intenção, limites)."""
        from langchain_seif.langchain_tools import construir_tool, criar_provedores_padrao
        from langchain_seif.services import composicao

        alvo = self._objetivo(self._agente(agente), objetivo)
        mapa = self._provedores(provedores, funcoes) or criar_provedores_padrao(self._sessao)
        return [construir_tool(c, provedores=mapa)
                for c in composicao.resolver_comandos_do_objetivo(self._sessao, alvo.id, apenas_liberadas=True)]

    def config_de_execucao(
        self, agente: str | None = None, objetivo: str | None = None, *, thread_id: str, usuario: str | None = None
    ) -> dict[str, Any]:
        from langchain_seif.observabilidade import ChatRef, config_de_execucao

        alvo = self._agente(agente)
        config = config_de_execucao(
            alvo, self._objetivo(alvo, objetivo), ChatRef(thread_id, self.manifesto.digest, usuario)
        )
        config["metadata"]["release_digest"] = self.manifesto.digest
        return config


def _checar_regras(sessao: Session, manifesto: ReleaseManifest, raiz: Path) -> None:
    from langchain_seif.contexto import AdaptadorIndisponivel, verificar_adaptador
    from langchain_seif.models import AgenteClasse, Comando, Equipe
    from langchain_seif.policy import Adaptadores
    from langchain_seif.services import composicao, preflight_embutidos

    comandos = sessao.query(Comando).all()
    nomes = {c.nome_tool or c.nome for c in comandos}
    if nomes != {t.nome for t in manifesto.tools}:
        raise ReleaseRecusadoNaCarga("as tools do equipe.json não conferem com tools[] do manifesto")
    bloqueios = preflight_embutidos.verificar_tools_liberadas(comandos)
    bloqueios += preflight_embutidos.verificar_efeito_classificado(comandos)
    if bloqueios:
        raise ReleaseRecusadoNaCarga(f"tool não liberada no release: {bloqueios[0].get('tool')}")
    equipe = sessao.query(Equipe).one()
    adaptadores = Adaptadores.model_validate(equipe.adaptadores or {})
    try:
        verificar_adaptador("contexto", adaptadores.contexto)
    except AdaptadorIndisponivel as exc:
        raise ReleaseRecusadoNaCarga(str(exc)) from exc
    for agente in sessao.query(AgenteClasse):
        for objetivo in agente.objetivos:
            efetivos = composicao.resolver_comandos_do_objetivo(sessao, objetivo.id)
            invariantes = list(equipe.invariantes)
            if objetivo.perfil_papel is not None:
                invariantes += list(objetivo.perfil_papel.invariantes)
            violacoes, _ = preflight_embutidos.verificar_invariantes(efetivos, invariantes)
            if violacoes:
                raise ReleaseRecusadoNaCarga(f"invariante violada: {violacoes[0].get('mensagem')}")
    pastas_skills = {p.name for p in (raiz / "skills").iterdir() if p.is_dir()} if (raiz / "skills").is_dir() else set()
    if pastas_skills != {s.id for s in manifesto.skills}:
        raise ReleaseRecusadoNaCarga("as skills embutidas não conferem com skills[] do manifesto")


DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def carregar(
    caminho: str | Path,
    *,
    digest_esperado: str | None = None,
    confiar_no_digest_proprio: bool = False,
    conferir_versoes: bool = True,
) -> ReleaseCarregado:
    """Verifica, aplica as regras de produção e prepara o release para ``grafo()``.

    O digest e os ``sha256`` moram **dentro** do release: sozinhos, só detectam corrupção e
    edição ingênua. Quem forja um release consistente recalcula tudo. A âncora de confiança é ``digest_esperado``, guardado pelo cliente **fora** do release (por
    exemplo na configuração do deploy); sem ele, ``carregar`` recusa, a menos que o cliente
    aceite explicitamente o risco com ``confiar_no_digest_proprio=True``.
    """
    if digest_esperado is None and not confiar_no_digest_proprio:
        raise ReleaseSemAncora(
            "Informe digest_esperado (o digest impresso por 'release construir', guardado fora "
            "do release) ou confiar_no_digest_proprio=True para aceitar o risco"
        )
    if digest_esperado is not None and not DIGEST_RE.match(digest_esperado):
        raise ReleaseSemAncora("digest_esperado deve ser sha256:<64 hex>")
    return _carregar(caminho, digest_esperado, conferir_versoes, frozenset())


def _carregar(
    caminho: str | Path, digest_esperado: str | None, conferir_versoes: bool, ancestrais: frozenset[Path],
) -> ReleaseCarregado:
    pasta = Path(caminho).resolve(strict=True)
    if pasta in ancestrais:
        raise ReleaseRecusadoNaCarga("ciclo nas referências de membros do release")
    manifesto = verificar_release(pasta)
    if digest_esperado is not None and manifesto.digest != digest_esperado:
        raise ReleaseAdulterado(
            f"o digest do release ({manifesto.digest}) difere do digest esperado ({digest_esperado})"
        )
    carregado = _materializar_release(pasta, manifesto, conferir_versoes)
    try:
        ancestrais = ancestrais | {pasta}
        for membro in manifesto.membros:
            carregado.membros[membro.caminho] = _carregar(
                pasta.parent / membro.caminho, membro.digest_esperado, conferir_versoes, ancestrais,
            )
    except BaseException:
        carregado.fechar()
        raise
    return carregado


def _materializar_release(pasta: Path, manifesto: ReleaseManifest, conferir_versoes: bool) -> ReleaseCarregado:
    from datetime import UTC, datetime

    from langchain_seif.database import Base
    from langchain_seif.models import AceiteArquivo as Aceite
    from langchain_seif.release_conteudo import ConteudoInvalido, materializar_equipe

    avisos = conferir_runtime(manifesto.runtime) if conferir_versoes else []
    raiz = pasta / "artefatos"
    for skill in manifesto.skills:  # o modelo já exige "fixo"; reforço explícito
        if skill.selecao.modo != "fixo":
            raise ReleaseRecusadoNaCarga(f"skill por rótulo no release: {skill.id}")
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    sessao = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    try:
        Base.metadata.create_all(engine)
        try:
            documento = ler_json((raiz / "equipe.json").read_text(encoding="utf-8"))
            materializar_equipe(sessao, documento)
        except (ConteudoInvalido, KeyError, ValueError) as exc:
            raise ReleaseRecusadoNaCarga(f"equipe.json recusado: {exc}") from exc
        # O conteúdo dos fluxos já foi conferido pelo sha256: vale como aceite.
        for fluxo in manifesto.fluxos:
            caminho = f"fluxos/{fluxo.id}.yaml"
            conteudo = (raiz / caminho).read_bytes()
            if digest_yaml(conteudo, caminho) != fluxo.pin.valor:
                raise ReleaseAdulterado(f"Pin do fluxo divergente: {caminho}")
            sessao.add(Aceite(arquivo=caminho, digest_aceito=_sha(conteudo),
                              quem="release", quando=datetime.now(UTC),
                              motivo=f"conteúdo verificado {manifesto.digest}"))
        sessao.commit()
        _checar_regras(sessao, manifesto, raiz)
        selecoes = {s.id: s.selecao for s in manifesto.skills}
        skills = _SkillsDoRelease(raiz / "skills", selecoes)
        skills.listar()  # confere o digest de cada skill embutida contra o pin
    except BaseException:
        sessao.close()
        engine.dispose()
        raise
    return ReleaseCarregado(pasta=pasta, manifesto=manifesto, avisos=avisos, _sessao=sessao, _skills=skills)
