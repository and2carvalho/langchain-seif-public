"""Construtor de release (S9a): ``releases/<digest>/`` com ``release.json`` e o conteúdo.

O release é o caminho de entrega A: imutável, endereçado pelo
conteúdo e sem dependência do estúdio. Regras:
- o preflight de cada agente precisa passar (sem ``BLOCKED``);
- só tools ``liberado`` e classificadas; skills só ``fixo``;
- cada arquivo em ``artefatos/`` com ``sha256`` e tamanho no manifesto;
- nenhum segredo nem caminho absoluto; nenhum id do banco, data ou caminho local.
O mesmo conteúdo, construído em diretórios diferentes, gera o mesmo digest.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy.orm import Session

from langchain_seif.aceites import digest_aceito
from langchain_seif.ancoragem import analisar_perfis, carregar_achatado
from langchain_seif.canonico import canonico as _canonico
from langchain_seif.canonico import digest_yaml
from langchain_seif.contexto import _SEGREDOS
from langchain_seif.fluxo import ids_envolvidos, relativo_fluxo
from langchain_seif.langchain_tools import comando_pode_executar
from langchain_seif.membros import MembroProjeto, ler_membros
from langchain_seif.models import Comando, Equipe, LigacaoCapacidade
from langchain_seif.policy import AdaptadorCustom, Adaptadores, Observabilidade, digest_policy
from langchain_seif.release import (
    ReleaseManifest,
    RuntimeRelease,
    criar_release_manifest,
    referencias_skills,
    runtime_atual,
)
from langchain_seif.release_conteudo import serializar_equipe
from langchain_seif.services import composicao
from langchain_seif.services.perfis import politica_do_objetivo
from langchain_seif.services.preflight import preflight

EXTENSOES_CONTEXTO = {".md", ".markdown", ".txt"}
LIMITE_ARQUIVO = 2_000_000


class ReleaseRecusado(ValueError):
    def __init__(self, motivo: str, achados: list[dict[str, Any]] | None = None):
        self.achados = achados or []
        super().__init__(motivo)


def _sha(dados: bytes) -> str:
    return "sha256:" + hashlib.sha256(dados).hexdigest()




def _sem_absolutos(valor: Any, onde: str) -> None:
    if isinstance(valor, str) and (valor.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", valor)):
        raise ReleaseRecusado(f"caminho absoluto em {onde}: {valor[:80]!r}")
    if isinstance(valor, dict):
        for item in valor.values():
            _sem_absolutos(item, onde)
    elif isinstance(valor, list):
        for item in valor:
            _sem_absolutos(item, onde)


def _arquivos_de(base: Path, prefixo: str) -> dict[str, bytes]:
    """Arquivos de ``base`` (sem ocultos nem symlinks) como ``prefixo/<relativo>``."""
    saida: dict[str, bytes] = {}
    if not base.is_dir():
        return saida
    raiz = base.resolve()
    for arquivo in sorted(base.rglob("*")):
        relativo = arquivo.relative_to(base)
        if any(p.startswith(".") for p in relativo.parts) or not arquivo.is_file():
            continue
        if arquivo.is_symlink() or not arquivo.resolve().is_relative_to(raiz):
            raise ReleaseRecusado(f"symlink no conteúdo do release: {prefixo}/{relativo.as_posix()}")
        if arquivo.stat().st_size > LIMITE_ARQUIVO:
            raise ReleaseRecusado(f"arquivo grande demais para o release: {prefixo}/{relativo.as_posix()}")
        saida[f"{prefixo}/{relativo.as_posix()}"] = arquivo.read_bytes()
    return saida


def _comandos_e_ligacoes(
    sessao: Session, equipe: Equipe, raiz: Path
) -> tuple[list[Comando], list[LigacaoCapacidade], list[str]]:
    comandos: dict[int, Comando] = {}
    fluxos: set[str] = set()
    for agente in equipe.agentes:
        for objetivo in agente.objetivos:
            for comando in composicao.resolver_comandos_do_objetivo(sessao, objetivo.id):
                comandos[comando.id] = comando
            perfil = objetivo.perfil_papel
            if perfil is not None and perfil.fluxo_id:
                fluxos.add(perfil.fluxo_id)
        _, do_fluxo = analisar_perfis(sessao, agente, raiz, None)
        comandos.update({c.id: c for c in do_fluxo})
    capacidades = {
        passo.capacidade
        for fluxo_id in fluxos
        for passo in carregar_achatado(raiz, fluxo_id, sessao).passos
        if passo.capacidade
    }
    ligacoes = [
        lig for lig in sessao.query(LigacaoCapacidade).all() if lig.capacidade in capacidades
    ]
    for lig in ligacoes:
        comandos[lig.comando.id] = lig.comando
    proibidas = sorted(c.nome_tool or c.nome for c in comandos.values() if not comando_pode_executar(c))
    if proibidas:
        raise ReleaseRecusado(f"tools não liberadas: {', '.join(proibidas)}")
    return sorted(comandos.values(), key=lambda c: c.nome_tool or c.nome), ligacoes, sorted(fluxos)


def _conteudo_skills(
    sessao: Session, raiz: Path, adaptadores: Adaptadores
) -> tuple[dict[str, bytes], list[Any]]:
    if adaptadores.skills == "pasta":
        referencias = referencias_skills(raiz, fonte="pasta")
        arquivos: dict[str, bytes] = {}
        for ref in referencias:
            arquivos.update(_arquivos_de(raiz / "skills" / ref.id, f"skills/{ref.id}"))
        return arquivos, referencias
    from langchain_seif.skills.langfuse import LangfuseSkills
    from langchain_seif.skills.selecao import carregar_selecoes

    origem = LangfuseSkills(carregar_selecoes(raiz, sessao))
    _, erros = origem.listar_com_erros()
    if erros:
        raise ReleaseRecusado("; ".join(f"{e['nome']}: {e['erro']}" for e in erros))
    arquivos = {}
    for nome, (_, conteudos, _) in sorted(origem._resolvidas.items()):
        arquivos.update({f"skills/{nome}/{c}": t.encode("utf-8") for c, t in conteudos.items()})
    from langchain_seif.release import ReleaseSkillRef

    referencias = [
        ReleaseSkillRef(
            id=r["nome"], fonte="langfuse", pin={"tipo": "sha256", "valor": r["digest"]},
            selecao={"modo": "fixo", "versao": str(r["versao"]), "sha256": r["digest"]},
        )
        for r in origem.versoes_resolvidas()
    ]
    return arquivos, referencias


def _conteudo_contexto(raiz: Path, equipe: Equipe, adaptadores: Adaptadores) -> dict[str, bytes]:
    if adaptadores.contexto != "pasta":
        return {}
    pastas = {"_comum"}
    for agente in equipe.agentes:
        if agente.consumer_id:
            pastas.update(f"{agente.consumer_id}/{o.perfil_contexto or o.nome}" for o in agente.objetivos)
    arquivos: dict[str, bytes] = {}
    for pasta in sorted(pastas):
        for caminho, dados in _arquivos_de(raiz / "context" / pasta, f"context/{pasta}").items():
            if PurePosixPath(caminho).suffix.lower() in EXTENSOES_CONTEXTO:
                arquivos[caminho] = dados
        espacial = raiz / "context" / pasta / ".espacial.yaml"
        if espacial.is_file() and not espacial.is_symlink():
            # Posição dos recursos (S15a): dado do recurso; a do ator e do agente fica fora.
            arquivos[f"context/{pasta}/espacial.yaml"] = espacial.read_bytes()
    return arquivos


NAMESPACE_CONGELADO = "x-contexto-congelado"
_SLUG = re.compile(r"[^a-z0-9]+")


def _testes_contra(raiz: Path, resolver_para: Any, consumers: set[str]) -> None:
    """Testes de contexto obrigatórios dos consumers da equipe falhando recusam o release (S6c)."""
    from langchain_seif.contexto_testes import rodar_testes

    falhas = [r for r in rodar_testes(raiz, resolver_para, consumers=consumers) if not r.ok and r.obrigatorio]
    if falhas:
        raise ReleaseRecusado(
            "teste de contexto obrigatório falhou: "
            + "; ".join(f"{r.arquivo}: {', '.join(r.falhas)}" for r in falhas)
        )


def _testes_contra_o_congelado(raiz: Path, resolucoes: dict[tuple[str, str], Any]) -> None:
    """Os testes rodam sobre o que foi congelado (mesma seleção, caminhos de origem)."""
    from langchain_seif.contexto import ConsumerDesconhecido, ObjetivoDesconhecido

    class Congelado:
        def resolver_contexto(self, consumer: str, objetivo: str, entrada: str = "") -> Any:
            if (consumer, objetivo) not in resolucoes:
                if not any(c == consumer for c, _ in resolucoes):
                    raise ConsumerDesconhecido(consumer)
                raise ObjetivoDesconhecido(objetivo)
            return resolucoes[(consumer, objetivo)]

    _testes_contra(raiz, lambda _c: Congelado(), {c for c, _ in resolucoes})


def _contexto_congelado(
    raiz: Path, equipe: Equipe, adaptador: Any
) -> tuple[dict[str, bytes], dict[str, Any], dict[tuple[str, str], Any]]:
    """Congela o contexto de cada consumer e objetivo (S6b.1).

    Os arquivos vão em ``context/<consumer>/<objetivo>/NN-<nome>.md``, sem envelope (o
    ``PastaResolver`` aplica na carga), na ordem e com o corte do adaptador. Recusa par que
    não resolve, caminho para fora, camada obrigatória vazia e adaptador sem ``congelar``;
    os demais unknowns (como cortes por orçamento) ficam na proveniência.
    """
    from langchain_seif.contexto import (
        AdaptadorIndisponivel,
        ConsumerDesconhecido,
        ContextoBloqueado,
        ObjetivoDesconhecido,
        criar_resolver_contexto,
    )

    nome_adaptador = getattr(adaptador, "ref", None) or str(adaptador)
    try:
        resolver = criar_resolver_contexto(adaptador, raiz, ctx_caminho=equipe.ctx_caminho)
    except AdaptadorIndisponivel as exc:
        raise ReleaseRecusado(str(exc)) from exc
    testar = getattr(resolver, "testar", None)
    if testar is not None:
        # O adaptador tem testes próprios (seif ctx test): obrigatório falhando recusa o release.
        try:
            resultado = testar()
        except Exception as exc:
            from langchain_seif.contexto import _sanitizar_texto_diagnostico

            raise ReleaseRecusado(
                f"os testes do adaptador {nome_adaptador} não rodaram: {_sanitizar_texto_diagnostico(exc)}"
            ) from exc
        if int(resultado.get("requiredFailed") or 0):
            raise ReleaseRecusado(f"testes obrigatórios do adaptador {nome_adaptador} falham",
                                  [{"codigo": "CONTEXTO_TESTE_FALHOU", "origem": nome_adaptador,
                                    "falharam": int(resultado.get("requiredFailed") or 0)}])
    congelar = getattr(resolver, "congelar", None)
    if congelar is None:
        raise ReleaseRecusado(f"o adaptador de contexto {nome_adaptador} não sabe congelar o contexto")
    from langchain_seif.contexto import Resolucao, secoes_markdown

    arquivos: dict[str, bytes] = {}
    lidos: set[str] = set()
    pares: dict[str, Any] = {}
    resolucoes: dict[tuple[str, str], Resolucao] = {}
    for agente in sorted(equipe.agentes, key=lambda a: a.nome):
        if not agente.consumer_id:
            continue
        for objetivo in sorted(agente.objetivos, key=lambda o: o.nome):
            nome = objetivo.perfil_contexto or objetivo.nome
            par = f"{agente.consumer_id}/{nome}"
            try:
                itens, unknowns = congelar(agente.consumer_id, nome)
            except (ConsumerDesconhecido, ObjetivoDesconhecido, ContextoBloqueado, ValueError) as exc:
                raise ReleaseRecusado(f"o contexto de {par} não resolve: {exc}") from exc
            vazias = [u for u in unknowns if u.startswith("camada obrigatória")]
            if vazias:
                raise ReleaseRecusado(f"{par}: {'; '.join(vazias)}")
            if not itens:
                raise ReleaseRecusado(f"{par}: contexto vazio")
            largura = max(2, len(str(len(itens) - 1)))
            for numero, (origem, dados) in enumerate(itens):
                puro = PurePosixPath(str(origem))
                if puro.is_absolute() or ".." in puro.parts:
                    raise ReleaseRecusado(f"{par}: caminho de origem fora da raiz: {origem}")
                slug = _SLUG.sub("-", puro.stem.lower()).strip("-") or "item"
                arquivos[f"context/{par}/{numero:0{largura}d}-{slug}.md"] = dados
                lidos.add(_sha(dados))
            pares[par] = {"arquivos": len(itens), "unknowns": list(unknowns)}
            resolucoes[(agente.consumer_id, nome)] = Resolucao(
                "READY_WITH_UNKNOWNS" if unknowns else "OK", [],
                [{"caminho": str(o), "sha256": _sha(d),
                  "secoes": secoes_markdown(d.decode("utf-8", errors="replace"))} for o, d in itens],
                list(unknowns),
            )
    if not pares:
        raise ReleaseRecusado("nenhum consumer da equipe tem contexto para congelar")
    proveniencia = {
        "adaptador": nome_adaptador,
        # Hash dos conteúdos lidos, sem caminho: muda quando a origem muda.
        "digest_origem": _sha(_canonico(sorted(lidos))),
        "arquivos": len(lidos),
        "pares": pares,
    }
    return arquivos, proveniencia, resolucoes


def _identidade_do_protocolo(
    raiz: Path, extensoes: Any, registradas: dict[str, Any], arquivos_skills: dict[str, bytes],
    adaptadores: Adaptadores,
) -> Any:
    """S6e: com ``x-seif`` registrado e ``x-seif-digest`` no contrato, a identidade das skills.

    Calculada pela integração (o núcleo não importa o pacote do protocolo); sem o pacote, o
    campo fica ausente (o preflight avisa). Nossos digests não mudam.
    """
    from langchain_seif.protocolo import NAMESPACE, carregar_protocolo, comportamento_ativo

    if not comportamento_ativo("x-seif-digest", raiz, registradas=registradas):
        return extensoes
    integracao = registradas[NAMESPACE]
    calcular = getattr(integracao, "identidades", None)
    if calcular is None:
        return extensoes
    raiz_skills = raiz if adaptadores.skills == "pasta" else None
    identidade = calcular(arquivos_skills, raiz_skills, carregar_protocolo(raiz).fonte.get("commit"))
    if identidade is None:
        return extensoes
    atual = extensoes.release.get(NAMESPACE, {})
    if not isinstance(atual, dict) or "identidade" in atual:
        raise ReleaseRecusado(f"{NAMESPACE}.identidade é calculada pelo framework; não a declare em extensoes.yaml")
    return extensoes.model_copy(update={"release": {**extensoes.release, NAMESPACE: {**atual, "identidade": identidade}}})


def montar_release(
    sessao: Session,
    raiz: Path,
    equipe_id: int,
    *,
    destino_base: Path | None = None,
    runtime: RuntimeRelease | None = None,
    seif_versao: str = "não detectado",
    defaults_digest: str | None = None,
    defaults_include: list[str] | None = None,
) -> tuple[ReleaseManifest, dict[str, bytes]]:
    """Manifesto e conteúdo do release, sem gravar nada."""
    raiz = Path(raiz).resolve()
    from langchain_seif.aceites import verificar_sessao_do_projeto
    from langchain_seif.projects import get_project_root

    verificar_sessao_do_projeto(raiz, sessao)
    if get_project_root() != raiz:
        raise ReleaseRecusado("O projeto aberto não corresponde à raiz do release")
    destino_base = (destino_base or raiz / "releases").resolve()
    membros = _membros_do_release(sessao, raiz, destino_base)
    defaults_refs = _defaults_do_release(defaults_digest, defaults_include)
    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise LookupError(f"Equipe id={equipe_id} inexistente")
    if not equipe.agentes:
        raise ReleaseRecusado("a equipe não tem agentes")
    bloqueios = []
    for agente in sorted(equipe.agentes, key=lambda a: a.nome):
        resultado = preflight(agente.id, sessao=sessao)
        bloqueios += [
            {**a, "agente": agente.nome} for a in resultado["achados"] if a.get("status") == "BLOCKED"
        ]
    if bloqueios:
        raise ReleaseRecusado("preflight BLOCKED", bloqueios)
    from langchain_seif.projects import adaptadores_da_equipe

    adaptadores = Adaptadores.model_validate(adaptadores_da_equipe(raiz, equipe.adaptadores))
    for porta in ("auditoria", "transporte"):
        if isinstance(getattr(adaptadores, porta), AdaptadorCustom):
            raise ReleaseRecusado(f"adaptador próprio na porta {porta} não entra em release")
    congelado = isinstance(adaptadores.contexto, AdaptadorCustom) or adaptadores.contexto == "seif-ctx"

    comandos, ligacoes, fluxos = _comandos_e_ligacoes(sessao, equipe, raiz)
    documento = serializar_equipe(sessao, equipe, comandos, ligacoes)
    if congelado:
        # O release não leva código de adaptador nem caminho absoluto externo: a equipe usa "pasta" sobre o contexto congelado.
        documento["equipe"]["adaptadores"] = {**documento["equipe"]["adaptadores"], "contexto": "pasta"}
        if documento["equipe"].get("ctx_caminho"):
            documento["equipe"]["ctx_caminho"] = None
    _sem_absolutos(documento, "equipe.json")
    arquivos: dict[str, bytes] = {"equipe.json": _canonico(documento)}
    fluxo_ids: list[str] = []
    for fluxo_id in fluxos:
        fluxo_ids.extend(ids_envolvidos(raiz, fluxo_id, aceito=lambda a: digest_aceito(sessao, a)))
    for identificador in sorted(set(fluxo_ids)):
        dados = (raiz / relativo_fluxo(identificador)).read_bytes()
        if digest_aceito(sessao, relativo_fluxo(identificador)) != _sha(dados):
            raise ReleaseRecusado(f"fluxo sem aceite local: {identificador}")
        arquivos[relativo_fluxo(identificador)] = dados
    arquivos_skills, refs_skills = _conteudo_skills(sessao, raiz, adaptadores)
    arquivos.update(arquivos_skills)
    proveniencia: dict[str, Any] | None = None
    if congelado:
        arquivos_contexto, proveniencia, resolucoes = _contexto_congelado(raiz, equipe, adaptadores.contexto)
        arquivos.update(arquivos_contexto)
        _testes_contra_o_congelado(raiz, resolucoes)
    else:
        arquivos.update(_conteudo_contexto(raiz, equipe, adaptadores))
        if adaptadores.contexto == "pasta":
            from langchain_seif.contexto import PastaResolver

            _testes_contra(raiz, lambda _c: PastaResolver(raiz),
                           {a.consumer_id for a in equipe.agentes if a.consumer_id})
    tipos = raiz / "grafos" / "tipos.yaml"
    if tipos.is_file():
        arquivos["grafos/tipos.yaml"] = tipos.read_bytes()
    for caminho, dados in arquivos.items():
        try:
            texto = dados.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if _SEGREDOS.search(texto):
            raise ReleaseRecusado(f"conteúdo parece conter um segredo: {caminho}")

    from langchain_seif.integracao import (
        IntegracaoInvalida,
        conferir_extensoes,
        extensoes_do_projeto,
        integracoes_registradas,
    )

    try:
        extensoes = extensoes_do_projeto(raiz)
        registradas = integracoes_registradas()
        relatorio = conferir_extensoes(extensoes, registradas)
    except IntegracaoInvalida as exc:
        raise ReleaseRecusado(str(exc)) from exc
    if not relatorio.ok:
        raise ReleaseRecusado(f"extensões inválidas: {'; '.join(relatorio.erros)}")
    _sem_absolutos(extensoes.model_dump(mode="json"), "extensoes.yaml")
    if proveniencia is not None:
        if NAMESPACE_CONGELADO in extensoes.release:
            raise ReleaseRecusado(f"{NAMESPACE_CONGELADO} é reservado ao congelamento de contexto")
        extensoes = extensoes.model_copy(update={"release": {**extensoes.release, NAMESPACE_CONGELADO: proveniencia}})
    extensoes = _identidade_do_protocolo(raiz, extensoes, registradas, arquivos_skills, adaptadores)

    agentes = sorted(equipe.agentes, key=lambda a: a.nome)
    policies = {
        a.nome: {o.nome: digest_policy(politica_do_objetivo(a, o)) for o in a.objetivos} for a in agentes
    }
    fontes = sorted({c.fonte.nome: c.fonte for c in comandos if c.fonte is not None}.items())
    import yaml

    manifesto_projeto = yaml.safe_load((raiz / "projeto.yaml").read_text(encoding="utf-8")) or {}
    manifesto = criar_release_manifest(
        projeto=str(manifesto_projeto.get("nome") or raiz.name),
        equipe=equipe.nome,
        fontes=[{"id": nome, "pin": {"tipo": "sha256", "valor": _sha(_canonico(dado))}}
                for nome, dado in ((n, next(f for f in documento["fontes"] if f["nome"] == n))
                                   for n, _ in fontes)],
        toolkits=[
            {"id": t.nome, "pin": {"tipo": "sha256", "valor": _sha(_canonico({
                "nome": t.nome, "fontes": sorted(f.nome for f in t.fontes),
                "policy_padrao": t.policy_padrao, "adaptadores_exigidos": t.adaptadores_exigidos,
            }))}}
            for t in sorted(equipe.toolkits, key=lambda t: t.nome)
        ],
        policy_digest=_sha(_canonico(policies)),
        adaptadores={
            k: ("pasta" if k == "contexto" and congelado else str(v))
            for k, v in adaptadores.model_dump(mode="json").items()
        },
        observabilidade=Observabilidade.model_validate(agentes[0].observabilidade or {}),
        tools=[
            {"nome": c.nome_tool or c.nome, "max_chamadas": c.max_chamadas, "timeout_ms": c.timeout_ms,
             "aprovacao": c.aprovacao}
            for c in comandos
        ],
        skills=[r.model_dump(mode="json") for r in refs_skills],
        grafos=[{"id": "tipos", "pin": {"tipo": "sha256", "valor": digest_yaml(arquivos["grafos/tipos.yaml"], "grafos/tipos.yaml")}}]
        if "grafos/tipos.yaml" in arquivos else [],
        fluxos=[{"id": i, "pin": {"tipo": "sha256", "valor": digest_yaml(arquivos[relativo_fluxo(i)], relativo_fluxo(i))}}
                for i in sorted(set(fluxo_ids))],
        artefatos=[{"caminho": c, "sha256": _sha(d), "tamanho": len(d)} for c, d in sorted(arquivos.items())],
        membros=membros,
        defaults=defaults_refs,
        extensoes=extensoes,
        runtime=runtime or _runtime_do_projeto(raiz, seif_versao),
    )
    return manifesto, arquivos


def _defaults_do_release(
    defaults_digest: str | None,
    defaults_include: list[str] | None,
) -> list[dict[str, Any]]:
    if not defaults_digest:
        if defaults_include:
            raise ReleaseRecusado("defaults_include exige defaults_digest fixado")
        return []
    from langchain_seif.defaults import DefaultsError, load_default_collection, select_defaults

    try:
        collection = load_default_collection(expected_digest=defaults_digest)
        items = select_defaults(collection, include_ids=defaults_include)
    except DefaultsError as exc:
        raise ReleaseRecusado(f"coleção de defaults inválida: {exc}") from exc
    return [
        {
            "id": item.id,
            "kind": item.kind,
            "collection_id": collection.collection_id,
            "collection_version": collection.version,
            "collection_digest": collection.digest,
            "digest": item.digest,
            "version_digest": item.origin.version_digest,
            "license": item.license,
            "classification": item.classification,
            "decision_id": item.promotion.decision_id,
            "decision_digest": item.promotion.decision_digest,
            "source_path": item.origin.source_path,
        }
        for item in sorted(items, key=lambda i: i.id)
    ]


def _membros_do_release(sessao: Session, raiz: Path, destino_base: Path) -> list[MembroProjeto]:
    from langchain_seif.runtime import verificar_release

    try:
        referencias = ler_membros(raiz, sessao)
    except (OSError, ValueError) as exc:
        raise ReleaseRecusado(str(exc)) from exc
    membros = []
    for referencia in referencias:
        pasta = (raiz / referencia.caminho).resolve()
        try:
            manifesto = verificar_release(pasta)
        except (OSError, ValueError) as exc:
            raise ReleaseRecusado(f"membro {referencia.caminho} inválido: {exc}") from exc
        if manifesto.digest != referencia.digest_esperado:
            raise ReleaseRecusado(f"digest do membro {referencia.caminho} difere do digest esperado")
        membros.append(MembroProjeto(
            caminho=Path(os.path.relpath(pasta, destino_base)).as_posix(),
            digest_esperado=referencia.digest_esperado,
            papel=referencia.papel,
        ))
    return membros


def _runtime_do_projeto(raiz: Path, seif_versao: str) -> RuntimeRelease:
    """Registra a identidade observada; só associa a versão do engine ao pin exato."""
    import subprocess

    import yaml

    pin_arquivo = raiz / "fontes" / "seif" / "fonte.yaml"
    try:
        fonte = yaml.safe_load(pin_arquivo.read_text(encoding="utf-8")) or {}
        pin = fonte.get("pin") or {}
        saida = subprocess.run(["seif", "--version"], capture_output=True, text=True,
                               timeout=10, check=True).stdout
        match = re.search(r"\(commit ([0-9a-f]{7,40})([^,)]*)", saida)
        commit = match.group(1) if match else "desconhecido"
        esperado = str(pin.get("seif_cli_commit") or "")
        limpo = bool(match and not match.group(2))
        engine = str(pin.get("engine_version") or "desconhecido") if (
            limpo and esperado and commit.startswith(esperado)
        ) else "desconhecido"
        return runtime_atual(seif=seif_versao, seif_cli=commit, seif_engine=engine)
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        return runtime_atual(seif=seif_versao)


def gravar_release(manifesto: ReleaseManifest, arquivos: dict[str, bytes], destino_base: Path) -> Path:
    """Grava em ``destino_base/<hex do digest>/`` de forma atômica; idempotente."""
    destino_base = Path(destino_base)
    destino_base.mkdir(parents=True, exist_ok=True)
    final = destino_base / manifesto.digest.removeprefix("sha256:")
    if final.exists():
        from langchain_seif.runtime import verificar_release

        verificar_release(final)  # já existe: precisa estar íntegro
        return final
    temporario = Path(tempfile.mkdtemp(dir=destino_base, prefix=".construindo-"))
    try:
        for caminho, dados in arquivos.items():
            alvo = temporario / "artefatos" / caminho
            alvo.parent.mkdir(parents=True, exist_ok=True)
            alvo.write_bytes(dados)
        (temporario / "release.json").write_text(
            manifesto.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        os.replace(temporario, final)
    finally:
        if temporario.exists():
            shutil.rmtree(temporario)
    return final


def construir_release(
    sessao: Session,
    raiz: Path,
    equipe_id: int,
    *,
    destino: Path | None = None,
    runtime: RuntimeRelease | None = None,
    seif_versao: str = "não detectado",
    defaults_digest: str | None = None,
    defaults_include: list[str] | None = None,
) -> tuple[Path, ReleaseManifest]:
    destino_base = destino or Path(raiz) / "releases"
    manifesto, arquivos = montar_release(
        sessao, raiz, equipe_id, destino_base=destino_base, runtime=runtime, seif_versao=seif_versao,
        defaults_digest=defaults_digest, defaults_include=defaults_include,
    )
    pasta = gravar_release(manifesto, arquivos, destino_base)
    return pasta, manifesto
