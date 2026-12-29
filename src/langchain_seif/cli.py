"""CLI pública mínima para projetos e servidor."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import typer

from langchain_seif.cli_aprovador import aprovador_app, decidir_no_terminal
from langchain_seif.projects import (
    abrir_projeto,
    abrir_projeto_leitura,
    get_project_root,
    listar_projetos,
    novo_projeto,
)

app = typer.Typer(no_args_is_help=True, help="langchain-seif")
projeto_app = typer.Typer(no_args_is_help=True, help="Gerenciar projetos")
app.add_typer(projeto_app, name="projeto")
projeto_app.add_typer(aprovador_app, name="aprovador")
views_app = typer.Typer(no_args_is_help=True, help="Views do projeto (seif.view.v1) e o pacote seif.view-app.v1")
projeto_app.add_typer(views_app, name="views")
contexto_app = typer.Typer(no_args_is_help=True, help="Contexto do projeto")
app.add_typer(contexto_app, name="contexto")
release_app = typer.Typer(no_args_is_help=True, help="Releases imutáveis da equipe")
app.add_typer(release_app, name="release")
skills_app = typer.Typer(no_args_is_help=True, help="Skills do projeto")
app.add_typer(skills_app, name="skills")
room_app = typer.Typer(no_args_is_help=True, help="Consumers em processos diferentes (seif room)")
app.add_typer(room_app, name="room")
importar_app = typer.Typer(no_args_is_help=True, help="Importadores de mão única (somente leitura da origem)")
app.add_typer(importar_app, name="importar")
composicao_app = typer.Typer(no_args_is_help=True, help="Composição de contexto com o SEIF (só planejamento)")
app.add_typer(composicao_app, name="composicao")
execucao_app = typer.Typer(no_args_is_help=True, help="Registros de execução (execucao.json)")
app.add_typer(execucao_app, name="execucao")
seed_app = typer.Typer(no_args_is_help=True, help="Seed do toolkit seif (catálogo do binário instalado)")
app.add_typer(seed_app, name="seed")
protocolo_app = typer.Typer(no_args_is_help=True, help="Contrato do protocolo SEIF (opcional)")
app.add_typer(protocolo_app, name="protocolo")
mcp_app = typer.Typer(no_args_is_help=True, help="Servidor MCP de orientação e governança")
app.add_typer(mcp_app, name="mcp")
template_app = typer.Typer(no_args_is_help=True, help="Importar templates externos como candidatos inertes")
app.add_typer(template_app, name="template")

# Pontos de injeção dos testes do chat: None usa LLM_* e os provedores padrão.
_FABRICA_MODELO = None
_PROVEDORES = None


def _imprimir(dados: object) -> None:
    typer.echo(json.dumps(dados, ensure_ascii=False, indent=2))


@projeto_app.command("novo")
def projeto_novo(
    pasta: Path = typer.Argument(..., help="Pasta do novo projeto"),
    nome: str | None = typer.Option(None, "--nome"),
    liberar: str = typer.Option("nada", "--liberar", help="nada, leitura ou classificadas"),
    sem_seif: bool = typer.Option(False, "--sem-seif", help="Cria o projeto sem fonte/toolkit seif"),
    de: Path | None = typer.Option(None, "--de", help="Pasta ou pacote de modelo de projeto"),
    digest_esperado: str | None = typer.Option(None, "--digest-esperado", help="SHA-256 do pacote de modelo"),
    contexto_seif_ctx: Path | None = typer.Option(
        None, "--contexto-seif-ctx", help="Context Project selecionado para este projeto"
    ),
    confirmar_contexto: bool = typer.Option(
        False, "--confirmar-contexto", help="Confirma o acesso ao Context Project indicado"
    ),
) -> None:
    try:
        _imprimir(novo_projeto(
            pasta, nome=nome, liberar=liberar, sem_seif=sem_seif, de=de, digest_esperado=digest_esperado,
            contexto_seif_ctx=contexto_seif_ctx, confirmar_contexto=confirmar_contexto,
        ))
    except (OSError, TypeError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc


@projeto_app.command("abrir")
def projeto_abrir(
    caminho: Path | None = typer.Argument(None),
) -> None:
    try:
        _imprimir(abrir_projeto(caminho))
    except (OSError, TypeError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc


@projeto_app.command("listar")
def projeto_listar(
    pasta: Path = typer.Argument(..., help="Diretório cujos filhos serão listados"),
) -> None:
    try:
        _imprimir(listar_projetos(pasta))
    except (OSError, TypeError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc


@projeto_app.command("reconstruir")
def projeto_reconstruir(
    caminho: Path | None = typer.Argument(None, help="Projeto a reconstruir; usa a descoberta local"),
    forcar: bool = typer.Option(
        False,
        "--forcar",
        help="Lê proposta com checksum interno divergente; continua pendente de projeto aceitar.",
    ),
) -> None:
    """Reconcilia o catálogo do projeto com taxonomia, catálogo e efeitos em arquivos."""
    try:
        abrir_projeto(caminho)
        if forcar:
            _exigir_operador("usar --forcar")
        from langchain_seif.catalog_sync import reconstruir_banco

        resumo = reconstruir_banco(forcar=forcar)
        _imprimir(resumo)
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    if resumo.get("pendente_de_aceite"):
        raise typer.Exit(code=1)


@projeto_app.command("aceitar")
def projeto_aceitar(
    arquivos: list[str] | None = typer.Option(
        None, "--arquivo", help="Caminho relativo de arquivo de segurança; repetível"
    ),
    motivo: str = typer.Option(..., "--motivo"),
    caminho: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Aceita localmente propostas de segurança após revisão; exige OPERATOR_TOKEN."""
    if not motivo.strip():
        raise typer.BadParameter("--motivo não pode ficar vazio.")
    try:
        raiz = Path(abrir_projeto(caminho)["caminho"])
        _exigir_operador("aceitar arquivos")
        if arquivos is None or "liberacoes.yaml" in arquivos:
            from langchain_seif.liberacoes import gravar_liberacoes, ler_liberacoes

            registros = ler_liberacoes(raiz, forcar=True)
            gravar_liberacoes(registros, raiz, forcar=True)
        from langchain_seif.aceites import registrar_aceite
        from langchain_seif.database import criar_sessao_local

        with criar_sessao_local()() as sessao:
            aceitos = registrar_aceite(
                raiz,
                arquivos,
                quem="operador",
                motivo=motivo,
                sessao=sessao,
            )
        from langchain_seif.catalog_sync import reconstruir_banco

        resumo = reconstruir_banco()
        _imprimir({"aceitos": aceitos, "reconstrucao": resumo})
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    if resumo.get("pendente_de_aceite"):
        raise typer.Exit(code=1)


@projeto_app.command("liberar")
def projeto_liberar(
    comando_id: int | None = typer.Argument(None),
    estado: str | None = typer.Argument(None, help="quarentena, liberado ou bloqueado"),
    motivo: str = typer.Option("", "--motivo"),
    perfil: str | None = typer.Option(None, "--perfil", help="Perfil de liberação: leitura"),
) -> None:
    """Registra uma decisão de liberação, exigindo OPERATOR_TOKEN configurado."""
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.liberacoes import registrar_liberacao
    from langchain_seif.services.catalogo import classificar_comando, obter_comando

    _exigir_operador("alterar liberações")
    if perfil is not None and perfil != "leitura":
        raise typer.BadParameter("--perfil aceita somente leitura.")
    if perfil is None and (comando_id is None or estado not in {"quarentena", "liberado", "bloqueado"}):
        raise typer.BadParameter("Estado deve ser quarentena, liberado ou bloqueado.")
    try:
        from sqlalchemy import select

        from langchain_seif.aceites import arquivos_pendentes
        from langchain_seif.liberacoes import gravar_liberacoes
        from langchain_seif.models import Comando

        with criar_sessao_local()() as sessao:
            comando = obter_comando(sessao, comando_id) if comando_id is not None else None
            raiz = Path(get_project_root())
            pendentes = arquivos_pendentes(raiz, sessao)
            if pendentes:
                raise ValueError(
                    "Arquivos de segurança pendentes de aceite; use 'projeto aceitar' antes."
                )
            if perfil == "leitura":
                comandos = list(sessao.scalars(select(Comando).order_by(Comando.id)))
                registros = []
                agora = datetime.now(UTC).isoformat()
                for item in comandos:
                    liberado = item.efeito == "read" and item.efeito_classificado
                    item.liberacao = "liberado" if liberado else "quarentena"
                    registros.append({
                        "fonte": item.fonte.nome if item.fonte else "desconhecida",
                        "nome": item.nome_tool or item.nome,
                        "contrato_digest": item.contrato_digest,
                        "estado": item.liberacao,
                        "efeito_classificado": item.efeito_classificado,
                        "quem": "operador",
                        "quando": agora,
                        "motivo": motivo or "perfil leitura",
                    })
                gravar_liberacoes(registros, raiz)
                from langchain_seif.aceites import registrar_aceite

                registrar_aceite(
                    raiz,
                    ["liberacoes.yaml"],
                    quem="operador",
                    motivo=motivo or "perfil leitura",
                    sessao=sessao,
                )
                from langchain_seif.liberacoes import resumo_classificacao

                resumo = resumo_classificacao(comandos, raiz)
                _imprimir({"perfil": "leitura", **resumo})
                typer.echo(resumo["mensagem"], err=True)
                return
            assert comando_id is not None and estado is not None
            if estado == "liberado" and not comando.efeito_classificado:
                raise ValueError("Classifique o efeito antes de liberar o comando.")
            comando = classificar_comando(sessao, comando_id, liberacao=estado, motivo=motivo)
            registrar_liberacao(comando, motivo=motivo, sessao=sessao, raiz=raiz)
            _imprimir({"id": comando.id, "nome": comando.nome, "estado": estado})
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        raise typer.BadParameter(str(exc)) from exc


@projeto_app.command("token")
def projeto_token(
    acao: str = typer.Argument(..., help="gerar"),
    rotacionar: bool = typer.Option(False, "--rotacionar", help="Troca o token existente (pede confirmação)"),
    projeto: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Gera o token de operador do projeto (.langchain-seif/operator-token, modo 0600), mostrado uma vez."""
    from langchain_seif.token_operador import gerar_token_operador

    if acao != "gerar":
        raise typer.BadParameter("Ação desconhecida; use: gerar")
    raiz = _abrir_ou_falhar(projeto)
    if rotacionar and not typer.confirm("Trocar o token de operador? O token atual deixa de valer."):
        raise typer.Abort()
    try:
        token = gerar_token_operador(raiz, rotacionar=rotacionar)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(token)
    typer.echo("Guarde este token: ele não será mostrado de novo.", err=True)


@projeto_app.command("grafo")
def projeto_grafo(
    equipe_id: int | None = typer.Argument(None, help="Equipe (obrigatória sem --json)"),
    caminho: Path | None = typer.Option(None, "--projeto"),
    forcar: bool = typer.Option(False, "--forcar"),
    como_json: bool = typer.Option(
        False, "--json",
        help="Imprime o grafo de recursos neutro (langchain-seif.project-graph.v2), sem criar nada no projeto",
    ),
    max_nos: int = typer.Option(500, "--max-nos", min=1, max=100_000),
    formato: str = typer.Option("v2", "--formato", help="Com --json: v2 (padrão, ids lcs:) ou v1 (ids do banco; sai na próxima versão)"),
) -> None:
    """Gera langgraph.json e graph.py da equipe; com --json, imprime o grafo de recursos do projeto."""
    if como_json:
        from langchain_seif.database import sessao_somente_leitura
        from langchain_seif.grafo_recursos import FORMATOS, grafo_de_recursos

        if formato not in FORMATOS:
            raise typer.BadParameter("--formato aceita v1 ou v2")
        try:
            raiz = Path(abrir_projeto_leitura(caminho)["caminho"])
            with sessao_somente_leitura(raiz) as sessao:
                _imprimir(grafo_de_recursos(sessao, raiz, equipe_id=equipe_id, max_nos=max_nos, formato=formato))
        except (OSError, TypeError, ValueError, LookupError) as exc:
            raise typer.BadParameter(str(exc)) from exc
        return
    if equipe_id is None:
        raise typer.BadParameter("Informe a equipe (ou use --json para o grafo de recursos).")
    try:
        raiz = Path(abrir_projeto(caminho)["caminho"])
        from langchain_seif.graph_assets import gerar_langgraph

        _imprimir(gerar_langgraph(raiz, equipe_id, forcar=forcar))
    except (OSError, TypeError, ValueError, RuntimeError, LookupError) as exc:
        raise typer.BadParameter(str(exc)) from exc


@projeto_app.command("descrever")
def projeto_descrever(
    caminho: Path | None = typer.Option(None, "--projeto"),
    sem_preflight: bool = typer.Option(False, "--sem-preflight", help="Não roda o preflight das equipes"),
    formato: str = typer.Option("v2", "--formato", help="v2 (padrão, ids lcs: e operations[]) ou v1 (sai na próxima versão)"),
) -> None:
    """Imprime o descritor neutro do projeto (langchain-seif.project-descriptor.v2), só leitura e sem criar nada."""
    from langchain_seif.database import sessao_somente_leitura
    from langchain_seif.descritor import FORMATOS, descrever_projeto

    if formato not in FORMATOS:
        raise typer.BadParameter("--formato aceita v1 ou v2")
    try:
        manifesto = abrir_projeto_leitura(caminho)
        with sessao_somente_leitura(Path(manifesto["caminho"])) as sessao:
            _imprimir(descrever_projeto(sessao, Path(manifesto["caminho"]), manifesto,
                                        com_preflight=not sem_preflight, formato=formato))
    except (OSError, TypeError, ValueError, LookupError) as exc:
        raise typer.BadParameter(str(exc)) from exc


@projeto_app.command("diff")
def projeto_diff(caminho: Path | None = typer.Argument(None)) -> None:
    """Compara somente leitura os arquivos declarativos com o SQLite local."""
    try:
        from langchain_seif.projeto_diff import comparar_projeto

        resultado = comparar_projeto(caminho)
        _imprimir(resultado)
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    if resultado["diferente"]:
        raise typer.Exit(code=1)


@views_app.command("exportar")
def projeto_views_exportar(
    saida: Path = typer.Option(..., "--saida", help="Pasta nova (ou vazia) que recebe o pacote seif.view-app.v1"),
    caminho: Path | None = typer.Option(None, "--projeto"),
    versao: int = typer.Option(1, "--versao", min=1, max=1_000_000, help="version do pacote"),
    source_type: list[Path] | None = typer.Option(
        None, "--source-type",
        help="Definição seif.view-source-type.v1 (JSON) de um source type que o langchain-seif não publica; repetível"),
) -> None:
    """Exporta as views do projeto como pacote seif.view-app.v1 (views e source types exigidos por id, versão e digest).

    Só lê o projeto e só grava em --saida. Recusa view inválida, view com exposição de evidências pendente de aceite
    local e source type desconhecido. Não leva credencial, caminho absoluto nem personalização.
    """
    from sqlalchemy.exc import SQLAlchemyError

    from langchain_seif.aceites import arquivos_sem_aceite
    from langchain_seif.database import sessao_somente_leitura
    from langchain_seif.views import ViewInvalida, ler_arquivo_de_view
    from langchain_seif.views_export import (
        ExportacaoRecusada,
        digest_do_pacote,
        gravar_pacote,
        montar_pacote,
    )

    try:
        manifesto = abrir_projeto_leitura(caminho)
        raiz = Path(manifesto["caminho"])
        extras: dict[str, dict[str, Any]] = {}
        for arquivo in source_type or []:
            definicao = ler_arquivo_de_view(arquivo.read_bytes(), arquivo.name)
            if not isinstance(definicao, dict) or not isinstance(definicao.get("id"), str):
                raise ExportacaoRecusada(f"{arquivo.name}: não é uma definição de source type")
            extras[definicao["id"]] = definicao
        with sessao_somente_leitura(raiz) as sessao:
            try:
                pendentes = arquivos_sem_aceite(raiz, sessao)
            except (ValueError, SQLAlchemyError):
                pendentes = arquivos_sem_aceite(raiz, None)
        arquivos = montar_pacote(raiz, manifesto.get("nome"), versao=versao, pendentes=pendentes,
                                 definicoes_extras=extras)
        gravados = gravar_pacote(arquivos, saida)
    except (OSError, TypeError, ValueError, LookupError, ExportacaoRecusada, ViewInvalida) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _imprimir({"saida": saida.name, "digest": digest_do_pacote(arquivos), "arquivos": gravados})


@app.command("servir")
def servir(
    projeto: Path | None = typer.Option(None, "--projeto"),
    host: str = typer.Option("127.0.0.1", "--host"),
    porta: int = typer.Option(8000, "--porta", min=1, max=65535),
) -> None:
    from langchain_seif.config import get_settings
    from langchain_seif.security import exigir_tokens_para_expor

    try:
        abrir_projeto(projeto)
        exigir_tokens_para_expor(host)
    except (OSError, TypeError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    # A API valida o Host contra a porta do bind (F1).
    os.environ["LANGCHAIN_SEIF_API_PORTA"] = str(porta)
    if host not in {"127.0.0.1", "localhost", "::1"}:
        os.environ["LANGCHAIN_SEIF_SERVIDOR_EXPOSTO"] = "1"
    get_settings.cache_clear()
    import uvicorn

    uvicorn.run("langchain_seif.main:app", host=host, port=porta)


@room_app.command("atender")
def room_atender(
    agente_id: int = typer.Option(..., "--agente"),
    objetivo: str = typer.Option(..., "--objetivo"),
    vezes: int = typer.Option(0, "--vezes", help="Rodadas de escuta (0 = sem fim)"),
    timeout: float = typer.Option(10.0, "--timeout", help="Espera por rodada, em segundos"),
) -> None:
    """Atende pelo seif room as mensagens endereçadas ao consumer deste agente."""
    from langchain_seif.auditoria import criar_auditoria
    from langchain_seif.cadeia import ChainGuard
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.graph import construir_agente
    from langchain_seif.models import AgenteClasse
    from langchain_seif.seif_cli import SeifIndisponivel, workspace_seif
    from langchain_seif.transporte_seif_room import TransporteSeifRoom, atender_uma_vez

    try:
        with criar_sessao_local()() as sessao:
            agente = sessao.get(AgenteClasse, agente_id)
            if agente is None:
                raise ValueError(f"Agente id={agente_id} inexistente")
            consumer = agente.consumer_id or agente.nome
            auditoria = criar_auditoria(agente.equipe.adaptadores, get_project_root())
            grafo = construir_agente(agente_id, objetivo, sessao=sessao)
            transporte = TransporteSeifRoom(workspace_seif(), consumer)
            transporte.entrar()
            guarda = ChainGuard()
            rodada = 0
            while vezes == 0 or rodada < vezes:
                rodada += 1
                respondidas = atender_uma_vez(
                    grafo, transporte, guarda=guarda, auditoria=auditoria, timeout_s=timeout
                )
                if respondidas:
                    typer.echo(f"[{consumer}] respondeu {respondidas} mensagem(ns)", err=True)
    except (SeifIndisponivel, OSError, ValueError, LookupError, PermissionError) as exc:
        raise typer.BadParameter(str(exc)) from exc


@skills_app.command("fixar")
def skills_fixar(
    fonte: str = typer.Option("pasta", "--fonte", help="pasta ou langfuse"),
) -> None:
    """Imprime as referências 'fixo' (versão e sha256) das skills, para o release (C1).

    Não altera arquivos: um rótulo do Langfuse vira a versão para a qual aponta agora.
    """
    from langchain_seif.release import SkillSemPin, referencias_skills
    from langchain_seif.skills.validador import ErroSkill

    if fonte not in {"pasta", "langfuse"}:
        raise typer.BadParameter("--fonte aceita pasta ou langfuse.")
    raiz = get_project_root()
    if raiz is None:
        raise typer.BadParameter("Nenhum projeto aberto.")
    try:
        referencias = referencias_skills(raiz, fonte=fonte)  # type: ignore[arg-type]
    except (SkillSemPin, ErroSkill, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _imprimir({"skills": [r.model_dump(mode="json") for r in referencias]})


def _versao_seif() -> str:
    import shutil
    import subprocess

    binario = shutil.which("seif")
    if binario is None:
        return "não detectado"
    try:
        saida = subprocess.run(
            [binario, "--version"], capture_output=True, text=True, timeout=10, check=False,
            env={"PATH": os.environ.get("PATH", ""), "SEIF_NO_UPDATE_CHECK": "1"},
        ).stdout.strip().split()
    except (OSError, subprocess.TimeoutExpired):
        return "não detectado"
    return saida[1] if len(saida) > 1 else "não detectado"


@release_app.command("construir")
def release_construir(
    equipe_id: int = typer.Option(..., "--equipe"),
    destino: Path | None = typer.Option(None, "--destino", help="Padrão: <projeto>/releases"),
    projeto: Path | None = typer.Option(None, "--projeto", help="Raiz do projeto (ou LANGCHAIN_SEIF_PROJETO)"),
    defaults_digest: str | None = typer.Option(None, "--defaults-digest", help="Digest sha256 pinado da coleção LANGCHAIN-SEIF-DEFAULTS-v1"),
    default_id: list[str] | None = typer.Option(None, "--default-id", help="ID de item da coleção de defaults a incluir (repetível)"),
) -> None:
    """Constrói releases/<digest>/ com o manifesto e o conteúdo (só tools liberadas, skills fixas)."""
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.release_build import ReleaseRecusado, construir_release

    raiz = _abrir_ou_falhar(projeto)
    try:
        with criar_sessao_local()() as sessao:
            pasta, manifesto = construir_release(
                sessao, raiz, equipe_id, destino=destino, seif_versao=_versao_seif(),
                defaults_digest=defaults_digest, defaults_include=default_id or None,
            )
            from langchain_seif.langchain_tools import comando_pode_executar
            from langchain_seif.models import Equipe

            equipe = sessao.get(Equipe, equipe_id)
            excluidas = (
                sorted(c.nome_tool or c.nome for c in equipe.comandos if not comando_pode_executar(c))
                if equipe is not None
                else []
            )
    except ReleaseRecusado as exc:
        _imprimir({"erro": str(exc), "achados": exc.achados})
        raise typer.Exit(1) from exc
    except (LookupError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _imprimir({"digest": manifesto.digest, "pasta": str(pasta), "tools": len(manifesto.tools),
               "skills": len(manifesto.skills), "artefatos": len(manifesto.artefatos)})
    if excluidas:
        typer.echo(
            f"Aviso: {len(excluidas)} tool(s) vinculada(s) à equipe ficaram fora do release por quarentena: "
            f"{', '.join(excluidas)}",
            err=True,
        )
    typer.echo(
        f"Guarde o digest na configuração do cliente (fora do release): {manifesto.digest}\n"
        f"  carregar(pasta, digest_esperado=\"{manifesto.digest}\")",
        err=True,
    )


@release_app.command("ancora")
def release_ancora(pasta: Path = typer.Argument(...)) -> None:
    """Confere o release e imprime sua referência relativa para o seif.config.jsonc."""
    from langchain_seif.runtime import carregar

    raiz = get_project_root()
    if raiz is None:
        raise typer.BadParameter("Nenhum projeto aberto.")
    try:
        caminho = pasta.resolve(strict=True)
        relativo = caminho.relative_to((raiz / "releases").resolve())
        carregado = carregar(caminho, confiar_no_digest_proprio=True)
        try:
            digest = carregado.manifesto.digest
        finally:
            carregado.fechar()
        if len(relativo.parts) != 1 or relativo.name != digest.removeprefix("sha256:"):
            raise ValueError("O release deve estar em releases/<digest> do projeto aberto.")
    except (ValueError, OSError, RuntimeError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _imprimir({"caminho": f"releases/{relativo.name}", "digest_esperado": digest})


@release_app.command("verificar")
def release_verificar(
    pasta: Path = typer.Argument(...),
    digest: str | None = typer.Option(None, "--digest", help="Digest esperado (sha256:...), a âncora"),
) -> None:
    """Confere digest e sha256 e aplica as regras de produção (como faz o cliente).

    Sem ``--digest`` só há integridade interna: um release forjado de forma consistente
    passa. Com ``--digest`` o release precisa ser exatamente o esperado.
    """
    from langchain_seif.runtime import (
        ReleaseAdulterado,
        ReleaseRecusadoNaCarga,
        ReleaseSemAncora,
        RuntimeIncompativel,
        carregar,
    )

    try:
        carregado = carregar(pasta, digest_esperado=digest, confiar_no_digest_proprio=digest is None)
    except (ReleaseAdulterado, ReleaseRecusadoNaCarga, ReleaseSemAncora, RuntimeIncompativel, OSError) as exc:
        _imprimir({"ok": False, "erro": str(exc)})
        raise typer.Exit(1) from exc
    avisos = list(carregado.avisos)
    if digest is None:
        avisos.append("sem --digest: só a integridade interna foi conferida (sem âncora)")
    _imprimir({"ok": True, "digest": carregado.manifesto.digest, "ancorado": digest is not None,
               "agentes": carregado.agentes(), "avisos": avisos})


@contexto_app.command("testar")
def contexto_testar(projeto: Path | None = typer.Option(None, "--projeto")) -> None:
    """Roda testes locais e SEIF; sai com 1 se qualquer teste falha ou fica UNKNOWN."""
    from sqlalchemy.exc import SQLAlchemyError

    from langchain_seif.contexto import PastaResolver
    from langchain_seif.contexto_testes import (
        resolvedor_do_projeto,
        rodar_testes,
        testar_context_projects,
    )
    from langchain_seif.database import sessao_somente_leitura
    from langchain_seif.models import Equipe

    try:
        abrir_projeto(projeto) if projeto is not None else None
    except (OSError, TypeError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    raiz = get_project_root()
    if raiz is None:
        raise typer.BadParameter("Nenhum projeto aberto.")
    with sessao_somente_leitura(raiz) as sessao:
        erro_catalogo = None
        try:
            equipes = sessao.query(Equipe).all() if sessao is not None else []
            resolver_local = resolvedor_do_projeto(raiz, sessao) if sessao is not None else lambda _c: PastaResolver(raiz)
            resultados = rodar_testes(raiz, resolver_local)
        except (SQLAlchemyError, RuntimeError, TypeError, ValueError) as exc:
            equipes = []
            resultados = []
            erro_catalogo = type(exc).__name__
        fontes_seif = testar_context_projects(raiz, equipes)
        if erro_catalogo:
            fontes_seif.append({"adaptador": "langchain-seif", "erro": erro_catalogo})
    testes_locais = [r.como_dict() for r in resultados]
    falhas_seif = sum(f.get("failed", 0) + f.get("unknown", 0) for f in fontes_seif)
    erros = sum("erro" in f for f in fontes_seif)
    erro_seif = erros > 0
    passou = sum(r.ok for r in resultados) + sum(f.get("passed", 0) for f in fontes_seif)
    falhou = sum(not r.ok for r in resultados) + falhas_seif + erros
    total = len(resultados) + sum(f.get("total", 0) for f in fontes_seif)
    _imprimir({"testes": testes_locais, "fontes_seif": fontes_seif, "total": total,
               "passaram": passou, "falharam": falhou,
               "erros": erros,
               "sem_testes": total == 0 and not erro_seif,
               "aviso": "Nenhum teste encontrado: use context/tests/*.yaml ou declare testes no Context Project SEIF."
               if total == 0 and not erro_seif else None})
    if falhou or erro_seif:
        raise typer.Exit(1)


def _abrir_ou_falhar(projeto: Path | None) -> Path:
    try:
        if projeto is not None:
            abrir_projeto(projeto)
    except (OSError, TypeError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    raiz = get_project_root()
    if raiz is None:
        raise typer.BadParameter("Nenhum projeto aberto.")
    return Path(raiz)


def _exigir_operador(acao: str) -> None:
    from langchain_seif.token_operador import token_operador_do_projeto

    try:
        token = token_operador_do_projeto()
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if not token:
        raise typer.BadParameter(
            f"Configure .langchain-seif/operator-token ou OPERATOR_TOKEN para {acao}."
        )


@mcp_app.command("serve")
def mcp_serve(
    http: bool = typer.Option(False, "--http", help="Streamable HTTP no loopback (padrão: stdio)"),
    porta: int = typer.Option(8765, "--porta", min=1, max=65535),
    equipe: int | None = typer.Option(None, "--equipe", help="executar_comando só com tools desta equipe"),
    limite_por_tool: int | None = typer.Option(
        None, "--limite-por-tool", min=0, help="Execuções por tool neste processo (padrão 3)"),
    projeto: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Serve as tools de orientação e governança por MCP (stdio por padrão).

    ``--http`` exige OPERATOR_TOKEN e CONSUMER_TOKEN; cada requisição leva X-Consumer-Token
    ou X-Operator-Token, e importar_fonte e propor_classificacao exigem o de operador.
    """
    _abrir_ou_falhar(projeto)
    from langchain_seif.mcp_server import servir as servir_mcp

    try:
        servir_mcp(http=http, porta=porta, equipe_id=equipe, limite_por_tool=limite_por_tool)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


@app.command("preflight")
def preflight_cli(
    equipe_id: int = typer.Option(..., "--equipe"),
    projeto: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Preflight de todos os agentes da equipe; saída 1 se algum está BLOCKED (gate de pipeline)."""
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.services.preflight import preflight_da_equipe

    _abrir_ou_falhar(projeto)
    try:
        with criar_sessao_local()() as sessao:
            resultado = preflight_da_equipe(equipe_id, sessao=sessao)
    except LookupError as exc:
        raise typer.BadParameter(str(exc)) from exc
    _imprimir(resultado)
    if not resultado["ok"]:
        raise typer.Exit(1)


@app.command("export")
def export_cli(
    equipe_id: int = typer.Option(..., "--equipe"),
    saida: Path | None = typer.Option(None, "--saida", help="Arquivo .seif-equipe.json; padrão: stdout"),
    projeto: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Exporta o pacote da equipe (composição, sem a liberação local)."""
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.fluxo import FluxoInvalido
    from langchain_seif.services.pacote import exportar_pacote

    raiz = _abrir_ou_falhar(projeto)
    try:
        with criar_sessao_local()() as sessao:
            pacote = exportar_pacote(sessao, raiz, equipe_id)
    except (LookupError, FluxoInvalido, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    texto = json.dumps(pacote, ensure_ascii=False, indent=2, sort_keys=True)
    if saida is None:
        typer.echo(texto)
        return
    saida.write_text(texto + "\n", encoding="utf-8")
    typer.echo(f"Pacote gravado em {saida}", err=True)


@app.command("import")
def import_cli(
    pacote: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True),
    nome: str | None = typer.Option(None, "--nome", help="Nome da equipe importada"),
    projeto: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Importa um pacote: tools novas em quarentena, fluxos pendentes de aceite (exige OPERATOR_TOKEN)."""
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.services.pacote import PacoteInvalido, importar_pacote

    raiz = _abrir_ou_falhar(projeto)
    _exigir_operador("importar")
    try:
        dados = json.loads(pacote.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(f"pacote ilegível: {exc}") from exc
    with criar_sessao_local()() as sessao:
        try:
            _imprimir(importar_pacote(sessao, raiz, dados, nome=nome))
        except (PacoteInvalido, KeyError, TypeError, AttributeError) as exc:
            sessao.rollback()
            raise typer.BadParameter(f"pacote recusado: {exc}") from exc


def _mostrar_eventos(eventos: list) -> dict | None:
    pendencia = None
    for evento in eventos:
        if evento.tipo == "mensagem":
            dados = evento.dados
            typer.echo(f"[{dados.get('de')} → {dados.get('para')}] {dados.get('texto')}")
        elif evento.tipo == "aguardando":
            pendencia = evento.dados
    return pendencia


_URL_RE_PREFIX = r"(?<![A-Za-z0-9_:])"
_CAMINHOS_HOST_RES = (
    re.compile(r"file:///[^\s'\",;:)>\]]+"),
    re.compile(r"(['\"])/(?:[^'\"\r\n]+/)+[^'\"\r\n]+\1"),
    re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:\\[^\s'\",;:)>\]]+"),
    re.compile(r"(?<![A-Za-z0-9_])~/[^\s'\",;:)>\]]+"),
    re.compile(_URL_RE_PREFIX + r"/(?:[A-Za-z0-9._-]+/)+[A-Za-z0-9._-]+"),
)


_ERROS_MODELO_AUTH = frozenset({
    "OpenAIAuthenticationError",
    "AuthenticationError",
    "PermissionDeniedError",
})
_ERROS_MODELO_BASE = _ERROS_MODELO_AUTH | frozenset({"OpenAIError"})


def _mensagem_erro_modelo(exc: BaseException) -> str | None:
    """Converte erros de ausência/autenticação do provider em orientação acionável."""
    mro = {cls.__name__ for cls in type(exc).__mro__}
    if not (mro & _ERROS_MODELO_BASE):
        return None
    from langchain_seif.config import (
        MSG_MODELO_NAO_CONFIGURADO,
        get_settings,
        is_loopback_http_url,
    )

    try:
        settings = get_settings()
    except (OSError, RuntimeError, ValueError):
        return MSG_MODELO_NAO_CONFIGURADO
    tem_chave = bool(
        (settings.LLM_API_KEY or "").strip() or os.environ.get("OPENAI_API_KEY", "").strip()
    )
    if not tem_chave and not is_loopback_http_url(settings.LLM_BASE_URL):
        return MSG_MODELO_NAO_CONFIGURADO
    if mro & _ERROS_MODELO_AUTH:
        return (
            "Falha de autenticação no modelo. Verifique LLM_BASE_URL, LLM_MODEL e LLM_API_KEY "
            "(exemplo local: Ollama em LLM_BASE_URL=http://127.0.0.1:11434/v1, "
            "LLM_MODEL=qwen2.5, LLM_API_KEY=ollama). "
            "Guia: docs/publico/instalacao.md#exemplo-com-ollama-local-sem-chave-real"
        )
    return None


def _sanitizar_erro_cli(exc: BaseException) -> str:
    """Mensagem curta sem caminhos absolutos do host nem trecho de código."""
    dica_modelo = _mensagem_erro_modelo(exc)
    if dica_modelo is not None:
        return dica_modelo
    texto = " ".join(str(exc).strip().splitlines())
    if not texto:
        return type(exc).__name__
    for padrao in _CAMINHOS_HOST_RES:
        texto = padrao.sub("<caminho>", texto)
    return texto[:300]


@app.command("chat")
def chat_cli(
    equipe_id: int = typer.Option(..., "--equipe"),
    consumer: str | None = typer.Option(None, "--consumer", help="Endereça as mensagens a este consumer"),
    objetivo: str | None = typer.Option(None, "--objetivo", help="Padrão: o único objetivo da equipe"),
    projeto: Path | None = typer.Option(None, "--projeto"),
    debug: bool = typer.Option(False, "--debug", help="Exibe o traceback completo em caso de erro."),
    explain_context: bool = typer.Option(
        False, "--explain-context",
        help="Mostra em stderr quais fontes de contexto foram entregues em cada invocação (sem conteúdo ou caminhos do host).",
    ),
) -> None:
    """Conversa com a equipe no terminal (uma mensagem por linha; linha vazia ou EOF encerra)."""
    import sys

    from langchain_seif.contexto import formatar_explicacao_contexto
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.models import Equipe
    from langchain_seif.services import chats

    raiz = _abrir_ou_falhar(projeto)
    abrir = {"model_factory": _FABRICA_MODELO, "provedores": _PROVEDORES}
    with criar_sessao_local()() as sessao:
        equipe = sessao.get(Equipe, equipe_id)
        if equipe is None:
            raise typer.BadParameter(f"Equipe id={equipe_id} inexistente")
        if objetivo is None:
            nomes = sorted({o.nome for a in equipe.agentes for o in a.objetivos})
            if len(nomes) != 1:
                raise typer.BadParameter(f"Informe --objetivo (a equipe tem: {', '.join(nomes) or 'nenhum'}).")
            objetivo = nomes[0]
        consumers = {a.consumer_id or a.nome for a in equipe.agentes}
        if consumer is not None and consumer not in consumers:
            raise typer.BadParameter(f"Consumer '{consumer}' não está na equipe.")
        try:
            chat = chats.criar_chat(sessao, equipe_id, objetivo, raiz=raiz, **abrir)
        except chats.ChatBloqueado as exc:
            if explain_context:
                achados_contexto = [
                    a
                    for achados in exc.achados.values()
                    for a in achados
                    if a.get("verificador") in {
                        "contexto_do_consumer", "testes_de_contexto", "testes_do_adaptador",
                    }
                    or a.get("codigo") in {
                        "CONSUMER_SEM_CONTEXTO", "CONTEXTO_TESTE_FALHOU", "CONTEXTO_INVALIDO",
                        "CTX_SYMLINK_FORA_DA_RAIZ",
                    }
                ]
                if achados_contexto:
                    motivo = "; ".join(sorted({
                        "CTX_SYMLINK_FORA_DA_RAIZ"
                        if "CTX_SYMLINK_FORA_DA_RAIZ" in str(a.get("mensagem") or a.get("codigo"))
                        else str(a.get("codigo") or "CONTEXTO_BLOQUEADO")
                        for a in achados_contexto
                    }))
                    adaptador_explicado = "seif-ctx"
                    status_explicado = "BLOCKED"
                else:
                    motivo = "preflight bloqueado antes da resolução do contexto"
                    adaptador_explicado = "não avaliado"
                    status_explicado = "NOT_EVALUATED"
                typer.echo(
                    formatar_explicacao_contexto(
                        {consumer or "equipe": {"diagnostico": {
                            "adaptador": adaptador_explicado, "status": status_explicado,
                            "objetivo": objetivo, "motivo": motivo, "fontes": [],
                        }}},
                        consumer=consumer or "equipe",
                    ),
                    err=True,
                )
            _imprimir({"erro": "preflight bloqueado", "agentes": {
                str(k): sorted({str(a.get("codigo")) for a in v}) for k, v in exc.achados.items()}})
            raise typer.Exit(1) from exc
        except (LookupError, ValueError, chats.TransporteEmOutroProcesso) as exc:
            raise typer.BadParameter(_sanitizar_erro_cli(exc)) from exc
        except Exception as exc:
            if debug:
                raise
            typer.echo(
                f"erro: {_sanitizar_erro_cli(exc)} (use --debug para o traceback completo)",
                err=True,
            )
            raise typer.Exit(1) from None
        typer.echo(f"chat {chat.id} ({objetivo}); linha vazia encerra", err=True)
        while linha := sys.stdin.readline():
            texto = linha.strip()
            if not texto:
                break
            if consumer is not None and not texto.startswith("@"):
                texto = f"@{consumer} {texto}"
            try:
                diagnosticos: dict[str, Any] = {}
                extras = {**abrir, "diagnosticos": diagnosticos} if explain_context else abrir
                pendencia = _mostrar_eventos(chats.enviar_mensagem(sessao, chat.id, texto, **extras))
                if explain_context:
                    typer.echo(formatar_explicacao_contexto(diagnosticos, consumer=consumer), err=True)
                while pendencia is not None:
                    if pendencia.get("tipo") == "aprovar_escrita":
                        if not decidir_no_terminal(sessao, raiz, pendencia):
                            break  # sem aprovador identificado a escrita continua pendente
                        eventos = chats.retomar_chat(sessao, chat.id, **extras)
                    else:
                        resposta = typer.prompt(pendencia.get("mensagem") or "Resposta")
                        eventos = chats.retomar_chat(sessao, chat.id, resposta=resposta, **extras)
                    pendencia = _mostrar_eventos(eventos)
                    if explain_context:
                        typer.echo(formatar_explicacao_contexto(diagnosticos, consumer=consumer), err=True)
            except Exception as exc:
                if debug:
                    raise
                typer.echo(
                    f"erro: {_sanitizar_erro_cli(exc)} (use --debug para o traceback completo)",
                    err=True,
                )


@importar_app.command("invariantes")
def importar_invariantes_cli(
    registro: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True,
                                    help="Registro SEIF-PIR-v1 (product-invariant-registry.seif)"),
    projeto: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Cria as invariantes do registro que faltam (lê a origem, não toca .seif/; exige OPERATOR_TOKEN)."""
    from langchain_seif.adaptadores.importadores import RegistroInvalido, importar_invariantes
    from langchain_seif.database import criar_sessao_local

    _abrir_ou_falhar(projeto)
    _exigir_operador("importar invariantes")
    try:
        with criar_sessao_local()() as sessao:
            resultado = importar_invariantes(sessao, registro)
    except (RegistroInvalido, UnicodeDecodeError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _imprimir(resultado)
    if resultado["conflitos"]:
        raise typer.Exit(1)


@importar_app.command("projeto")
def importar_projeto_cli(
    pasta: Path = typer.Argument(..., exists=True, file_okay=False, help="Projeto existente (só leitura)"),
    projeto: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Etapas 1 e 2: inventário (seif ctx migration scan) e proposta de persona, regras e fontes."""
    from langchain_seif.adaptadores.importadores import propor_importacao
    from langchain_seif.adaptadores.seif_ctx import SeifCtxErro
    from langchain_seif.contexto import AdaptadorIndisponivel

    raiz = _abrir_ou_falhar(projeto)
    try:
        _imprimir(propor_importacao(pasta, raiz=raiz))
    except (SeifCtxErro, AdaptadorIndisponivel, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc


@contexto_app.command("iniciar-seif-ctx")
def contexto_iniciar_seif_ctx(
    nome: str | None = typer.Option(None, "--nome", help="Nome do projeto de contexto a criar"),
    projeto: Path | None = typer.Option(None, "--projeto"),
    caminho: Path | None = typer.Option(
        None, "--caminho", exists=True, file_okay=False,
        help="Usa um Context Project existente em vez de criar <projeto>/context",
    ),
    confirmar_caminho: bool = typer.Option(
        False, "--confirmar-caminho", help="Confirma o vínculo com o Context Project existente"
    ),
) -> None:
    """Cria ou vincula um Context Project e registra sua raiz no manifesto do projeto."""
    from langchain_seif.adaptadores.seif_ctx import SeifCtxErro, criar_projeto_ctx
    from langchain_seif.contexto import AdaptadorIndisponivel
    from langchain_seif.projects import gravar_contexto_seif_ctx

    raiz = _abrir_ou_falhar(projeto)
    try:
        if caminho is not None:
            if not confirmar_caminho:
                raise typer.BadParameter("Context Project existente requer --confirmar-caminho.")
            selecionado = gravar_contexto_seif_ctx(raiz, caminho)
            _imprimir({"caminho": str(selecionado), "vinculado": True})
        else:
            if confirmar_caminho:
                raise typer.BadParameter("--confirmar-caminho requer --caminho.")
            if not nome:
                raise typer.BadParameter("Informe --nome para criar um Context Project novo.")
            resultado = criar_projeto_ctx(raiz / "context", nome)
            gravar_contexto_seif_ctx(raiz, raiz / "context")
            _imprimir(resultado)
    except (SeifCtxErro, AdaptadorIndisponivel, OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc


@protocolo_app.command("sincronizar")
def protocolo_sincronizar(
    de: Path = typer.Option(..., "--de", exists=True, file_okay=False,
                            help="Clone do repositório do contrato do protocolo (só leitura)"),
    sim: bool = typer.Option(False, "--sim", help="Confirma mudança de versão ou de sha256 do manifesto"),
    projeto: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Gera <projeto>/protocolo.yaml do manifesto de conformidade e mostra o diff (exige OPERATOR_TOKEN)."""
    import difflib

    import yaml

    from langchain_seif.protocolo import (
        ARQUIVO,
        SEED,
        ProtocoloInvalido,
        gerar_de_contrato,
        gravar_contrato,
        texto_do_contrato,
    )

    raiz = _abrir_ou_falhar(projeto)
    _exigir_operador("gerar protocolo.yaml")
    try:
        novo_dados = gerar_de_contrato(de)
    except (OSError, ValueError, ProtocoloInvalido) as exc:
        raise typer.BadParameter(f"contrato ilegível: {exc}") from exc
    novo = texto_do_contrato(novo_dados)
    alvo = raiz / ARQUIVO
    atual = alvo.read_text(encoding="utf-8") if alvo.is_file() else SEED.read_text(encoding="utf-8")
    if alvo.is_file() and atual == novo:
        _imprimir({"arquivo": ARQUIVO, "mudou": False})
        return
    diff = "".join(difflib.unified_diff(atual.splitlines(True), novo.splitlines(True),
                                        fromfile=ARQUIVO if alvo.is_file() else "seed/protocolo.yaml",
                                        tofile=ARQUIVO))
    typer.echo(diff or "(igual ao do pacote)", err=True)
    if alvo.is_file():
        anterior = yaml.safe_load(atual) or {}
        mudanca = (anterior.get("versao") != novo_dados["versao"]
                   or (anterior.get("fonte") or {}).get("manifesto_sha256") != novo_dados["fonte"]["manifesto_sha256"])
        if mudanca and not sim and not typer.confirm("A versão ou o sha256 do manifesto mudou. Gravar?", default=False):
            raise typer.Exit(1)
    try:
        gravar_contrato(raiz, novo)
    except ProtocoloInvalido as exc:
        raise typer.BadParameter(str(exc)) from exc
    _imprimir({"arquivo": ARQUIVO, "mudou": True, "commit": novo_dados["fonte"].get("commit"),
               "superficies": len(novo_dados["superficies"])})


@seed_app.command("gerar")
def seed_gerar(
    base: Path | None = typer.Option(None, "--base", exists=True, file_okay=False,
                                     help="Seed com efeitos.yaml auditado para reaproveitar as classificações"),
    sem_mcp: bool = typer.Option(False, "--sem-mcp", help="Não consulta tools/list dos servidores MCP"),
    forcar: bool = typer.Option(False, "--forcar", help="Substitui fontes/seif existente"),
    aceitar_base_diferente: bool = typer.Option(
        False, "--aceitar-base-diferente",
        help="Reaplica classificações auditadas noutro commit do seif-cli (padrão: ficam write)"),
    projeto: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Gera <projeto>/fontes/seif a partir do binário seif instalado (tudo em quarentena)."""
    from langchain_seif.seed_gerar import SeedIndisponivel, gerar_seed

    raiz = _abrir_ou_falhar(projeto)
    try:
        resumo = gerar_seed(raiz / "fontes" / "seif", base=base, com_mcp=not sem_mcp, forcar=forcar,
                            aceitar_base_diferente=aceitar_base_diferente)
    except (SeedIndisponivel, OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _imprimir(resumo)
    typer.echo("Revise e aplique: langchain-seif projeto reconstruir; depois projeto aceitar --motivo ...", err=True)


@execucao_app.command("verificar")
def execucao_verificar(
    arquivo: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True),
    release: Path | None = typer.Option(None, "--release", help="Pasta do release da execução"),
    digest: str | None = typer.Option(None, "--digest", help="Digest esperado do release (sha256:...)"),
) -> None:
    """Confere o digest do registro e, com --release e --digest, o release, a policy e os contratos."""
    from langchain_seif.execucao import verificar_registro
    from langchain_seif.runtime import (
        ReleaseAdulterado,
        ReleaseRecusadoNaCarga,
        ReleaseSemAncora,
        RuntimeIncompativel,
        carregar,
    )

    try:
        from langchain_seif.canonico import ler_json

        registro = ler_json(arquivo.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(f"registro ilegível: {exc}") from exc
    carregado = None
    if release is not None:
        if digest is None:
            raise typer.BadParameter("--release exige --digest (a âncora do release)")
        try:
            carregado = carregar(release, digest_esperado=digest)
        except (ReleaseAdulterado, ReleaseRecusadoNaCarga, ReleaseSemAncora, RuntimeIncompativel, OSError) as exc:
            _imprimir({"ok": False, "problemas": [f"release: {exc}"]})
            raise typer.Exit(1) from exc
    problemas = verificar_registro(registro, release=carregado) if isinstance(registro, dict) else ["não é um objeto"]
    _imprimir({"ok": not problemas, "execucao_id": registro.get("execucao_id") if isinstance(registro, dict) else None,
               "problemas": problemas})
    if problemas:
        raise typer.Exit(1)


@composicao_app.command("exportar")
def composicao_exportar(
    equipe_id: int = typer.Option(..., "--equipe"),
    objetivo: str | None = typer.Option(None, "--objetivo"),
    saida: Path = typer.Option(Path("context-compose.yaml"), "--saida"),
    planejar: bool = typer.Option(False, "--planejar", help="Roda seif compose plan --json (leitura)"),
    projeto: Path | None = typer.Option(None, "--projeto"),
) -> None:
    """Exporta o context-compose.yaml da equipe a partir de composicao em projeto.yaml."""
    from langchain_seif.composicao_contexto import ComposicaoInvalida, documento, exportar
    from langchain_seif.composicao_contexto import planejar as plano
    from langchain_seif.database import criar_sessao_local
    from langchain_seif.models import Equipe
    from langchain_seif.seif_cli import SeifIndisponivel

    raiz = _abrir_ou_falhar(projeto)
    with criar_sessao_local()() as sessao:
        equipe = sessao.get(Equipe, equipe_id)
        if equipe is None:
            raise typer.BadParameter(f"Equipe id={equipe_id} inexistente")
        alvo = next((o for a in equipe.agentes for o in a.objetivos if o.nome == objetivo), None) if objetivo else None
        if objetivo and alvo is None:
            raise typer.BadParameter(f"Objetivo '{objetivo}' fora da equipe")
        try:
            caminho = exportar(raiz, equipe, saida, alvo)
            resultado: dict[str, Any] = {"arquivo": str(caminho)}
            if planejar:
                resultado["plano"] = plano(raiz, documento(raiz, equipe, alvo))
        except (ComposicaoInvalida, SeifIndisponivel, PermissionError, OSError) as exc:
            raise typer.BadParameter(str(exc)) from exc
    _imprimir(resultado)


@template_app.command("import")
def template_import(
    origem: Path = typer.Argument(..., help="Diretório do template externo (lido como bytes inertes)"),
    source: str = typer.Option(..., "--source", help="Origem/proveniência do template"),
    license_name: str = typer.Option(..., "--license", help="Identificador da licença declarada"),
    out: Path | None = typer.Option(None, "--out", help="Arquivo JSON de saída (recusa sobrescrita e symlink)"),
) -> None:
    """Importa um template externo como candidato inerte (nunca executa scripts)."""
    from langchain_seif.framework_assets import CandidatoInvalido, importar_template_candidato

    try:
        candidato = importar_template_candidato(origem, source=source, license=license_name)
    except (CandidatoInvalido, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc

    if out is None:
        _imprimir(candidato)
        return

    if out.is_symlink() or out.exists():
        typer.echo(f"arquivo de saída já existe ou é symlink: {out}", err=True)
        raise typer.Exit(1)
    payload = (json.dumps(candidato, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
    except FileExistsError as exc:
        typer.echo(f"arquivo de saída já existe: {out}", err=True)
        raise typer.Exit(1) from exc
    except OSError as exc:
        raise typer.BadParameter(str(exc)) from exc
    _imprimir({
        "arquivo": str(out),
        "schema": candidato["schema"],
        "state": candidato["state"],
        "source": candidato["source"],
        "license": candidato["license"],
        "digest": candidato["digest"],
        "files": len(candidato["files"]),
        "execution": candidato["execution"],
        "activation": candidato["activation"],
    })


if __name__ == "__main__":
    app()
