"""Orquestração somente leitura dos verificadores de preflight S6a."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import contextmanager
from typing import Any

from sqlalchemy.orm import Session

from langchain_seif.aceites import arquivos_pendentes
from langchain_seif.ancoragem import analisar_perfis
from langchain_seif.contexto import ID_MOTOR, _raiz
from langchain_seif.models import AgenteClasse, Comando, Invariante
from langchain_seif.projects import adaptadores_da_equipe, get_project_root
from langchain_seif.services import composicao, preflight_embutidos
from langchain_seif.skills.fontes import PastaSkills

TIMEOUT_SEIF_CTX_S = 90.0


def preflight(agente_id: int, *, sessao: Session, timeout_s: float = 2.0) -> dict[str, Any]:
    """Avalia tools, invariantes, skills, observabilidade e aceites sem escrever no banco."""
    agente = sessao.get(AgenteClasse, agente_id)
    if agente is None:
        raise LookupError(f"Agente id={agente_id} inexistente")
    invalidos = _adaptadores_invalidos(agente)
    if invalidos:
        # Sem portas válidas, os outros verificadores não têm como rodar: bloqueia aqui.
        return {"agente_id": agente_id, "status": "BLOCKED", "achados": invalidos}

    comandos: dict[int, Comando] = {}
    for objetivo in agente.objetivos:
        for comando in composicao.resolver_comandos_do_objetivo(sessao, objetivo.id):
            comandos[comando.id] = comando
    # Carrega a relação ORM no thread da sessão antes de passar os objetos aos gates.
    for comando in comandos.values():
        _ = comando.fonte
    invariantes: dict[int, Invariante] = {inv.id: inv for inv in agente.equipe.invariantes}
    for toolkit in agente.equipe.toolkits:
        invariantes.update({inv.id: inv for inv in toolkit.invariantes})

    raiz = get_project_root()
    adaptadores_equipe = adaptadores_da_equipe(raiz, agente.equipe.adaptadores)
    resolver_ctx = _resolver_para_testes(agente, raiz)
    # Fluxos e rotinas rodam tools por código: valem as mesmas barreiras (liberação, invariantes).
    from langchain_seif.skills.selecao import fonte_de_skills
    from langchain_seif.skills.validador import ErroSkill

    try:
        fonte_fluxo = fonte_de_skills(raiz, adaptadores_equipe, sessao)
    except ErroSkill:
        fonte_fluxo = None  # o verificador de skills relata o motivo
    achados_perfil, comandos_fluxo = analisar_perfis(sessao, agente, raiz, fonte_fluxo)
    for comando in comandos_fluxo:
        comandos[comando.id] = comando
        _ = comando.fonte
    for objetivo in agente.objetivos:
        if objetivo.perfil_papel is not None:
            invariantes.update({inv.id: inv for inv in objetivo.perfil_papel.invariantes})
    checks: list[tuple[str, Callable[[], list[dict[str, Any]]]]] = [
        ("tools_liberadas", lambda: preflight_embutidos.verificar_tools_liberadas(list(comandos.values()))),
        ("efeito_classificado", lambda: preflight_embutidos.verificar_efeito_classificado(list(comandos.values()))),
        ("invariantes", lambda: _achados_invariantes(list(comandos.values()), list(invariantes.values()))),
        ("adaptadores", lambda: _verificar_adaptadores(agente, raiz)),
        ("extensoes", lambda: _verificar_extensoes(raiz)),
        ("testes_de_contexto", lambda: _verificar_testes_de_contexto(raiz, agente.consumer_id, resolver_ctx)),
        ("testes_do_adaptador", lambda: _verificar_testes_do_adaptador(resolver_ctx)),
        ("contexto_do_consumer", lambda: _verificar_contexto_do_consumer(agente, raiz)),
        ("observabilidade", lambda: preflight_embutidos.verificar_observabilidade(agente)),
        ("skill_valida", lambda: _verificar_skills(raiz, adaptadores_equipe)),
        ("aceites_pendentes", lambda: _verificar_aceites(raiz)),
        ("protocolo_seif", lambda: _verificar_protocolo_seif(raiz)),
        ("composicao", lambda: _verificar_composicao(raiz, agente)),
    ]
    achados: list[dict[str, Any]] = list(achados_perfil)
    ids = [agente.consumer_id, *(o.nome for o in agente.objetivos), *(o.perfil_contexto for o in agente.objetivos)]
    for valor in dict.fromkeys(ids):
        if valor is not None and not ID_MOTOR.fullmatch(valor):
            achados.append({"status": "READY_WITH_UNKNOWNS", "codigo": "ID_FORA_DO_FORMATO_DO_MOTOR",
                            "mensagem": f"Identificador legado fora do formato do motor: {valor!r}"})
    # O seif ctx sobe um processo Node a cada chamada: os verificadores que o usam esperam mais.
    lentos = {"contexto_do_consumer", "testes_de_contexto", "testes_do_adaptador", "composicao"}
    from langchain_seif.composicao_contexto import ComposicaoInvalida, ler_declaracao

    try:
        compoe = raiz is not None and ler_declaracao(raiz) is not None
    except (ComposicaoInvalida, OSError, ValueError):
        compoe = False
    limite_lento = (max(timeout_s, TIMEOUT_SEIF_CTX_S)
                    if adaptadores_equipe.get("contexto") == "seif-ctx" or compoe else timeout_s)
    executor = ThreadPoolExecutor(max_workers=len(checks))
    try:
        for nome, verificar in checks:
            futuro = executor.submit(verificar)
            limite = limite_lento if nome in lentos else timeout_s
            try:
                achados.extend(futuro.result(timeout=limite))
            except TimeoutError:
                futuro.cancel()
                achados.append({
                    "status": "BLOCKED", "codigo": "VERIFICADOR_TIMEOUT",
                    "verificador": nome, "mensagem": f"Verificador excedeu {limite:g}s.",
                })
            except Exception as exc:  # noqa: BLE001 - qualquer falha do verificador bloqueia
                achados.append({
                    "status": "BLOCKED", "codigo": "VERIFICADOR_ERRO",
                    "verificador": nome, "mensagem": str(exc),
                })
    finally:
        # Um verificador preso não deve segurar a resposta do preflight.
        executor.shutdown(wait=False, cancel_futures=True)

    status = "BLOCKED" if any(item.get("status") == "BLOCKED" for item in achados) else (
        "READY_WITH_UNKNOWNS" if achados else "READY"
    )
    return {"agente_id": agente_id, "status": status, "achados": achados}


def _verificar_composicao(raiz, agente: AgenteClasse) -> list[dict[str, Any]]:
    """S16: com ``composicao`` no projeto, ``seif compose plan`` por objetivo (só leitura)."""
    from langchain_seif.composicao_contexto import verificar_no_preflight

    achados: list[dict[str, Any]] = []
    for objetivo in agente.objetivos or [None]:
        for achado in verificar_no_preflight(raiz, agente.equipe, objetivo):
            if achado not in achados:
                achados.append(achado)
    return achados


def _verificar_protocolo_seif(raiz) -> list[dict[str, Any]]:
    """S6e: só com a integração ``x-seif`` registrada; sem SEIF, nada a relatar."""
    from langchain_seif.protocolo import ProtocoloInvalido, carregar_protocolo, integracao_seif

    integracao = integracao_seif()
    if integracao is None:
        return []
    try:
        contrato = carregar_protocolo(raiz)
    except ProtocoloInvalido as exc:
        return [{"status": "READY_WITH_UNKNOWNS", "codigo": "PROTOCOLO_INVALIDO", "mensagem": str(exc)}]
    achados = [{"status": "READY_WITH_UNKNOWNS", "codigo": "PROTOCOLO_AVISO", "mensagem": a} for a in contrato.avisos]
    disponivel = getattr(integracao, "disponivel", None)
    if "x-seif-digest" in contrato.comportamentos() and disponivel is not None and not disponivel():
        achados.append({
            "status": "READY_WITH_UNKNOWNS", "codigo": "PROTOCOLO_SEIF_INDISPONIVEL",
            "mensagem": "x-seif-digest ligado, mas o pacote seif_protocol_contract não está instalado "
                        "(opcional, instalado à parte): o release sai sem a identidade x-seif.",
        })
    return achados


def _verificar_testes_do_adaptador(resolver: Any) -> list[dict[str, Any]]:
    """Adaptador com testes próprios (``seif ctx test``): obrigatório falhando bloqueia.

    ``testar()`` devolve ``total``, ``failed``, ``unknown`` e ``requiredFailed``; falha não
    obrigatória ou ``UNKNOWN`` fica documentada em ``READY_WITH_UNKNOWNS``.
    """
    testar = getattr(resolver, "testar", None)
    if testar is None:
        return []
    resultado = testar()
    achados = []
    obrigatorios = int(resultado.get("requiredFailed") or 0)
    if obrigatorios:
        achados.append({"status": "BLOCKED", "codigo": "CONTEXTO_TESTE_FALHOU", "origem": "adaptador",
                        "mensagem": f"{obrigatorios} teste(s) obrigatório(s) do adaptador não passam."})
    outros = int(resultado.get("failed") or 0) + int(resultado.get("unknown") or 0) - obrigatorios
    if outros > 0:
        achados.append({"status": "READY_WITH_UNKNOWNS", "codigo": "CONTEXTO_TESTE_FALHOU", "origem": "adaptador",
                        "mensagem": f"{outros} teste(s) do adaptador falham ou ficam UNKNOWN."})
    if not resultado.get("total"):
        achados.append({"status": "READY_WITH_UNKNOWNS", "codigo": "CONTEXTO_SEM_TESTES", "origem": "adaptador",
                        "mensagem": "O adaptador de contexto não tem testes."})
    return achados


def preflight_da_equipe(equipe_id: int, *, sessao: Session) -> dict[str, Any]:
    """Preflight de todos os agentes da equipe (gate de pipeline): ``ok`` só sem ``BLOCKED``."""
    from langchain_seif.models import Equipe

    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise LookupError(f"Equipe id={equipe_id} inexistente")
    agentes = [preflight(a.id, sessao=sessao) | {"agente": a.nome} for a in sorted(equipe.agentes, key=lambda a: a.id)]
    estados = {a["status"] for a in agentes}
    status = "BLOCKED" if "BLOCKED" in estados or not agentes else (
        "READY_WITH_UNKNOWNS" if "READY_WITH_UNKNOWNS" in estados else "READY"
    )
    resultado: dict[str, Any] = {
        "equipe_id": equipe_id, "status": status, "ok": status != "BLOCKED", "agentes": agentes,
    }
    if not agentes:
        resultado["motivo"] = "a equipe não tem agentes"
        resultado["acao"] = "adicione ao menos um agente à equipe antes de executar o preflight"
    return resultado


def _achados_invariantes(comandos: list[Comando], invariantes: list[Invariante]) -> list[dict[str, Any]]:
    bloqueios, desconhecidos = preflight_embutidos.verificar_invariantes(comandos, invariantes)
    return bloqueios + desconhecidos


def _adaptadores_invalidos(agente: AgenteClasse) -> list[dict[str, Any]]:
    """``equipe.adaptadores`` gravado no banco que não é uma configuração válida das portas."""
    from pydantic import ValidationError

    from langchain_seif.policy import Adaptadores

    try:
        Adaptadores.model_validate(agente.equipe.adaptadores or {})
    except ValidationError as exc:
        campos = sorted({str(e["loc"][0]) for e in exc.errors() if e.get("loc")})
        return [{
            "status": "BLOCKED", "codigo": "ADAPTADORES_INVALIDOS", "portas": campos,
            "mensagem": f"Configuração de adaptadores inválida nas portas: {', '.join(campos) or '?'}.",
        }]
    return []


def _verificar_adaptadores(agente: AgenteClasse, raiz) -> list[dict[str, Any]]:
    from langchain_seif.contexto import AdaptadorIndisponivel, verificar_adaptador
    from langchain_seif.policy import Adaptadores
    from langchain_seif.projects import adaptadores_da_equipe

    adaptadores = Adaptadores.model_validate(adaptadores_da_equipe(raiz, agente.equipe.adaptadores))
    achados = []
    for porta in ("contexto", "auditoria", "transporte"):
        try:
            verificar_adaptador(porta, getattr(adaptadores, porta))
        except AdaptadorIndisponivel as exc:
            achados.append({
                "status": "BLOCKED", "codigo": "ADAPTADOR_INDISPONIVEL",
                "porta": porta, "mensagem": str(exc),
            })
    portas_seif = [
        porta for porta, nome in (
            ("auditoria", adaptadores.auditoria), ("transporte", adaptadores.transporte),
        ) if isinstance(nome, str) and nome in {"seif-journal", "seif-room"}
    ]
    if adaptadores.contexto == "seif-ctx":
        import shutil

        from langchain_seif.config import get_settings

        if shutil.which(get_settings().SEIF_BIN) is None:
            achados.append({
                "status": "BLOCKED", "codigo": "SEIF_INDISPONIVEL", "porta": "contexto",
                "mensagem": f"binário '{get_settings().SEIF_BIN}' não encontrado (seif-ctx)",
            })
    if portas_seif:
        import shutil

        from langchain_seif.config import get_settings
        from langchain_seif.seif_cli import SeifIndisponivel, workspace_seif

        motivo = None
        if shutil.which(get_settings().SEIF_BIN) is None:
            motivo = f"binário '{get_settings().SEIF_BIN}' não encontrado"
        else:
            try:
                workspace_seif()
            except SeifIndisponivel as exc:
                motivo = str(exc)
        if motivo:
            achados.append({
                "status": "BLOCKED", "codigo": "SEIF_INDISPONIVEL",
                "porta": ", ".join(portas_seif), "mensagem": motivo,
            })
    return achados


def _contexto_do_adaptador_proprio(agente: AgenteClasse, adaptador: Any, raiz) -> list[dict[str, Any]]:
    """Adaptador próprio ou ``seif-ctx``: se ele lista ``consumidores()``, confere o par."""
    import shlex
    from pathlib import Path

    from langchain_seif.config import get_settings
    from langchain_seif.contexto import (
        AdaptadorIndisponivel,
        ContextoBloqueado,
        criar_resolver_contexto,
    )

    ref = getattr(adaptador, "ref", None)
    if ref is not None and ref not in get_settings().ADAPTADORES_PERMITIDOS:
        return []  # o verificador de adaptadores já relata
    try:
        resolver = criar_resolver_contexto(adaptador, raiz, ctx_caminho=agente.equipe.ctx_caminho)
    except AdaptadorIndisponivel as exc:
        if ref is None:
            import shutil

            if shutil.which(get_settings().SEIF_BIN) is None:
                return []  # seif-ctx sem binário: o verificador de adaptadores já relata
        return [{"status": "BLOCKED", "codigo": "CONTEXTO_INVALIDO", "mensagem": str(exc)}]
    except ValueError as exc:
        return [{"status": "BLOCKED", "codigo": "CONTEXTO_INVALIDO", "mensagem": str(exc)}]
    listar = getattr(resolver, "consumidores", None)
    if listar is None:
        return []
    try:
        pares = listar()
    except ContextoBloqueado as exc:
        return [{"status": "BLOCKED", "codigo": "CONTEXTO_INVALIDO", "mensagem": f"contexto bloqueado: {exc}"}]
    achados = []
    disponiveis = ", ".join(
        f"{c}/[{', '.join(objs)}]" for c, objs in sorted(pares.items())
    ) or "nenhum"
    pasta_ctx = (Path(str(agente.equipe.ctx_caminho).strip()).name if agente.equipe.ctx_caminho else "") or "context"
    for objetivo in agente.objetivos:
        nome = objetivo.perfil_contexto or objetivo.nome
        if nome not in pares.get(agente.consumer_id, []):
            comando = ""
            # Verbo introduzido no seif-cli (engine 0.8.11+): declara o consumer/objetivo
            # diretamente no Context Project sem criar uma segunda fonte de verdade.
            if adaptador == "seif-ctx" and not agente.consumer_id.startswith("-") and not nome.startswith("-"):
                comando = (
                    f" Declare-o na raiz do projeto de contexto ('{pasta_ctx}') com: "
                    f"seif ctx consumer add {shlex.quote(agente.consumer_id)} "
                    f"--objective {shlex.quote(nome)} --profile default"
                )
            achados.append({
                "status": "BLOCKED", "codigo": "CONSUMER_SEM_CONTEXTO", "objetivo": objetivo.nome,
                "caminho": f"{agente.consumer_id}/{nome}",
                "mensagem": (
                    f"O adaptador de contexto não conhece {agente.consumer_id}/{nome} "
                    f"(disponíveis no projeto de contexto: {disponiveis}).{comando}"
                ),
            })
    return achados


def _verificar_contexto_do_consumer(agente: AgenteClasse, raiz) -> list[dict[str, Any]]:
    """Com o adaptador ``pasta``, cada objetivo precisa de ``context/<consumer>/<objetivo>/``."""
    from pathlib import Path

    from langchain_seif.contexto import ctx_caminho_ignorado
    from langchain_seif.policy import Adaptadores

    adaptadores = Adaptadores.model_validate(adaptadores_da_equipe(raiz, agente.equipe.adaptadores))
    adaptador = adaptadores.contexto
    if (getattr(adaptador, "ref", None) is not None or adaptador == "seif-ctx") and agente.consumer_id:
        return _contexto_do_adaptador_proprio(agente, adaptador, raiz)
    achados = []
    if ctx_caminho_ignorado(adaptadores, agente.equipe.ctx_caminho):
        nome_ctx = Path(str(agente.equipe.ctx_caminho).strip()).name or "ctx_caminho"
        achados.append({
            "status": "READY_WITH_UNKNOWNS", "codigo": "CTX_CAMINHO_IGNORADO",
            "mensagem": (
                f"ctx_caminho ('{nome_ctx}') está configurado, mas o adaptador de contexto é 'pasta' "
                "e não lê esse projeto; configure adaptadores: {contexto: seif-ctx} ou remova ctx_caminho."
            ),
        })
    if adaptador != "pasta" or not agente.consumer_id:
        return achados
    for objetivo in agente.objetivos:
        nome = objetivo.perfil_contexto or objetivo.nome
        esperado = f"context/{agente.consumer_id}/{nome}/"
        if not ID_MOTOR.fullmatch(agente.consumer_id) or not ID_MOTOR.fullmatch(nome):
            continue
        if raiz is None or not (raiz / "context" / agente.consumer_id / nome).is_dir():
            achados.append({
                "status": "BLOCKED", "codigo": "CONSUMER_SEM_CONTEXTO",
                "objetivo": objetivo.nome, "caminho": esperado,
                "mensagem": f"O consumer '{agente.consumer_id}' não tem a pasta {esperado}.",
            })
    return achados


def _resolver_para_testes(agente: AgenteClasse, raiz) -> Any:
    from langchain_seif.contexto import AdaptadorIndisponivel, criar_resolver_contexto
    from langchain_seif.policy import Adaptadores

    if raiz is None or not agente.consumer_id:
        return None
    try:
        return criar_resolver_contexto(
            Adaptadores.model_validate(adaptadores_da_equipe(raiz, agente.equipe.adaptadores)).contexto,
            raiz,
            ctx_caminho=agente.equipe.ctx_caminho,
        )
    except (AdaptadorIndisponivel, ValueError):
        return None  # outros verificadores relatam o adaptador


def _verificar_testes_de_contexto(raiz, consumer: str | None, resolver: Any) -> list[dict[str, Any]]:
    """Testes de ``context/tests`` deste consumer: obrigatório falhando bloqueia, o resto avisa."""
    if raiz is None or not consumer or resolver is None:
        return []
    from langchain_seif.contexto_testes import rodar_testes

    achados = []
    for resultado in rodar_testes(raiz, lambda _c: resolver, consumers={consumer}):
        if resultado.ok:
            continue
        achados.append({
            "status": "BLOCKED" if resultado.obrigatorio else "READY_WITH_UNKNOWNS",
            "codigo": "CONTEXTO_TESTE_FALHOU", "teste": resultado.arquivo,
            "mensagem": "; ".join(resultado.falhas)[:500],
        })
    return achados


def _verificar_extensoes(raiz) -> list[dict[str, Any]]:
    """Extensões do projeto: namespace sem adaptador avisa; inválida para o adaptador bloqueia."""
    if raiz is None:
        return []
    from langchain_seif.integracao import (
        IntegracaoInvalida,
        conferir_extensoes,
        extensoes_do_projeto,
        integracoes_registradas,
    )

    try:
        relatorio = conferir_extensoes(extensoes_do_projeto(raiz), integracoes_registradas())
    except IntegracaoInvalida as exc:
        return [{"status": "BLOCKED", "codigo": "INTEGRACAO_INVALIDA", "mensagem": str(exc)}]
    achados = [{"status": "READY_WITH_UNKNOWNS", "codigo": "EXTENSAO_SEM_ADAPTADOR", "mensagem": aviso}
               for aviso in relatorio.avisos]
    achados += [{"status": "BLOCKED", "codigo": "EXTENSAO_INVALIDA", "mensagem": erro} for erro in relatorio.erros]
    return achados


def _verificar_skills(raiz, adaptadores: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    if raiz is None:
        return []
    from langchain_seif.policy import Adaptadores
    from langchain_seif.skills.modelos import SelecaoSkill
    from langchain_seif.skills.preflight import skill_valida

    if Adaptadores.model_validate(adaptadores or {}).skills == "langfuse":
        return _verificar_skills_langfuse(raiz)
    fonte = PastaSkills(raiz / "skills")
    manifestos, erros = fonte.listar_com_erros()
    achados = [
        {"status": "BLOCKED", "codigo": "SKILL_INVALIDA", "skill": item["nome"], "mensagem": item["erro"]}
        for item in erros
    ]
    # O schema ainda não associa pins de skill ao agente; valida as skills locais
    # pela porta oficial com referência rotulada ao estado corrente.
    for manifesto in manifestos:
        resultado = skill_valida(
            manifesto.nome, SelecaoSkill(modo="rotulo", rotulo="corrente"), fonte
        )
        if not resultado["ok"]:
            achados.append({
                "status": "BLOCKED", "codigo": "SKILL_INVALIDA",
                "skill": manifesto.nome, "mensagem": resultado["erro"],
            })
    return achados


def _verificar_skills_langfuse(raiz) -> list[dict[str, Any]]:
    """Seleções com aceite, credenciais presentes, ``rotulo`` avisado e cada skill resolvível."""
    from langchain_seif.skills.langfuse import (
        LangfuseSkills,
        LangfuseSkillsIndisponivel,
        credenciais_langfuse,
    )
    from langchain_seif.skills.selecao import SelecoesSemAceite, carregar_selecoes
    from langchain_seif.skills.validador import ErroSkill

    try:
        with _sessao_de_leitura(raiz) as sessao:
            selecoes = carregar_selecoes(raiz, sessao)
    except SelecoesSemAceite as exc:
        return [{"status": "BLOCKED", "codigo": "SKILLS_SEM_ACEITE", "mensagem": str(exc)}]
    except ErroSkill as exc:
        return [{"status": "BLOCKED", "codigo": "SKILL_INVALIDA", "mensagem": str(exc)}]
    try:
        credenciais_langfuse()
    except LangfuseSkillsIndisponivel as exc:
        return [{"status": "BLOCKED", "codigo": "LANGFUSE_SEM_CREDENCIAIS", "mensagem": str(exc)}]
    from langchain_seif.skills.selecao import em_producao

    producao = em_producao()
    achados: list[dict[str, Any]] = [
        {
            "status": "BLOCKED" if producao else "READY_WITH_UNKNOWNS",
            "codigo": "SKILL_POR_ROTULO_EM_PRODUCAO" if producao else "SKILL_POR_ROTULO",
            "skill": nome,
            "mensagem": (
                f"A skill '{nome}' segue o rótulo '{sel.rotulo}': a versão é resolvida ao "
                "iniciar a execução; em produção use 'fixo' (versão e sha256)."
            ),
        }
        for nome, sel in sorted(selecoes.items()) if sel.modo == "rotulo"
    ]
    if producao and achados:
        return achados
    _, erros = LangfuseSkills(selecoes, timeout_s=1.5).listar_com_erros()
    achados.extend(
        {"status": "BLOCKED", "codigo": "SKILL_INVALIDA", "skill": e["nome"], "mensagem": e["erro"]}
        for e in erros
    )
    return achados


@contextmanager
def _sessao_de_leitura(raiz) -> Iterator[Session]:
    """Sessão do banco do projeto aberta em modo ``ro`` (o preflight só lê).

    Sem o arquivo do banco no projeto (por exemplo um banco configurado fora dele), cai na sessão
    local de sempre.
    """
    from langchain_seif.database import criar_sessao_local, sessao_somente_leitura

    with sessao_somente_leitura(_raiz(raiz)) as somente_leitura:
        if somente_leitura is not None:
            yield somente_leitura
            return
    with criar_sessao_local()() as sessao:
        yield sessao


def _verificar_aceites(raiz) -> list[dict[str, Any]]:
    if raiz is None:
        return []
    with _sessao_de_leitura(raiz) as sessao:
        pendentes = arquivos_pendentes(_raiz(raiz), sessao)
    if not pendentes:
        return []
    return [{
        "status": "READY_WITH_UNKNOWNS", "codigo": "ACEITE_PENDENTE",
        "arquivo": item["arquivo"], "mensagem": "Arquivo de segurança aguarda aceite local.",
    } for item in pendentes]
