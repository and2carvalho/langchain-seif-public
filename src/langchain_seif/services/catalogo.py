"""Camada de serviço do catálogo e das equipes.

Implementa as regras de serviço do modelo de dados que o banco não impõe por si só:

2. Se ``comando.sub_grupo_id`` existe, o sub-grupo pertence à ``categoria_id`` do comando.
5. ``fluxo`` e ``depende`` não formam ciclo, salvo laço declarado.

Todas as funcoes recebem uma sessao SQLAlchemy aberta e lancam
``ValueError`` (ou ``LookupError``) quando uma regra é violada. A camada de
API traduz essas excecoes em respostas HTTP 409/404/422.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from langchain_seif.models import (
    Categoria,
    Comando,
    Fonte,
    Relacao,
    SubGrupo,
)

# ---------------------------------------------------------------------------
# Erros de servico
# ---------------------------------------------------------------------------


class ServicoError(ValueError):
    """Erro de regra de servico (viola uma invariante de negocio)."""


class NaoEncontrado(LookupError):
    """Recurso não existe no banco."""


class NaoAutorizado(Exception):
    """Erro de autenticação/autorização (token de operador inválido ou ausente)."""

    def __init__(self, mensagem: str = "Token de operador inválido ou ausente"):
        self.mensagem = mensagem
        super().__init__(mensagem)


class ErroImportacaoFonte(Exception):
    """Falha ao conectar/importar tools de uma fonte externa."""


# ---------------------------------------------------------------------------
# Categoria
# ---------------------------------------------------------------------------


def criar_categoria(
    sessao: Session, *, nome: str, super_grupo: str, cor: str | None = None
) -> Categoria:
    """Cria uma categoria.

    Regra: ``(super_grupo, nome)`` é unico (também imposto pelo banco).
    """
    existente = (
        sessao.query(Categoria)
        .filter_by(nome=nome, super_grupo=super_grupo)
        .first()
    )
    if existente is not None:
        raise ServicoError(
            f"Categoria '{nome}' ja existe no super-grupo '{super_grupo}'."
        )
    categoria = Categoria(nome=nome, super_grupo=super_grupo, cor=cor)
    sessao.add(categoria)
    sessao.flush()
    sessao.commit()
    return categoria


def listar_categorias(
    sessao: Session,
    super_grupo: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Categoria]:
    query = sessao.query(Categoria)
    if super_grupo is not None:
        query = query.filter_by(super_grupo=super_grupo)
    return query.order_by(Categoria.id).offset(offset).limit(limit).all()


def contar_categorias(
    sessao: Session, super_grupo: str | None = None
) -> int:
    query = sessao.query(Categoria)
    if super_grupo is not None:
        query = query.filter_by(super_grupo=super_grupo)
    return query.count()


def obter_categoria(sessao: Session, categoria_id: int) -> Categoria:
    categoria = sessao.get(Categoria, categoria_id)
    if categoria is None:
        raise NaoEncontrado(f"Categoria id={categoria_id} nao existe.")
    return categoria


# ---------------------------------------------------------------------------
# SubGrupo
# ---------------------------------------------------------------------------


def criar_subgrupo(
    sessao: Session, *, nome: str, categoria_id: int
) -> SubGrupo:
    """Cria um sub-grupo.

    Regra 2: o sub-grupo deve pertencer à categoria informada (FK imposta pelo
    banco; aqui conferimos explicitamente para dar mensagem clara).
    """
    categoria = sessao.get(Categoria, categoria_id)
    if categoria is None:
        raise NaoEncontrado(f"Categoria id={categoria_id} nao existe.")
    existente = (
        sessao.query(SubGrupo)
        .filter_by(nome=nome, categoria_id=categoria_id)
        .first()
    )
    if existente is not None:
        raise ServicoError(
            f"Sub-grupo '{nome}' ja existe na categoria id={categoria_id}."
        )
    subgrupo = SubGrupo(nome=nome, categoria_id=categoria_id)
    sessao.add(subgrupo)
    sessao.flush()
    sessao.commit()
    return subgrupo


def listar_subgrupos(
    sessao: Session,
    categoria_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[SubGrupo]:
    query = sessao.query(SubGrupo)
    if categoria_id is not None:
        query = query.filter_by(categoria_id=categoria_id)
    return query.order_by(SubGrupo.id).offset(offset).limit(limit).all()


def contar_subgrupos(sessao: Session, categoria_id: int | None = None) -> int:
    query = sessao.query(SubGrupo)
    if categoria_id is not None:
        query = query.filter_by(categoria_id=categoria_id)
    return query.count()


def obter_subgrupo(sessao: Session, subgrupo_id: int) -> SubGrupo:
    subgrupo = sessao.get(SubGrupo, subgrupo_id)
    if subgrupo is None:
        raise NaoEncontrado(f"Sub-grupo id={subgrupo_id} nao existe.")
    return subgrupo


# ---------------------------------------------------------------------------
# Comando
# ---------------------------------------------------------------------------


def criar_comando(
    sessao: Session,
    *,
    nome: str,
    categoria_id: int,
    sub_grupo_id: int | None = None,
    **campos: object,
) -> Comando:
    """Cria um comando.

    Regra 2: se ``sub_grupo_id`` é informado, o sub-grupo deve pertencer à
    ``categoria_id`` do comando.
    """
    categoria = sessao.get(Categoria, categoria_id)
    if categoria is None:
        raise NaoEncontrado(f"Categoria id={categoria_id} nao existe.")

    if sub_grupo_id is not None:
        subgrupo = sessao.get(SubGrupo, sub_grupo_id)
        if subgrupo is None:
            raise NaoEncontrado(f"Sub-grupo id={sub_grupo_id} nao existe.")
        if subgrupo.categoria_id != categoria_id:
            raise ServicoError(
                "O sub-grupo nao pertence à categoria do comando "
                f"(sub-grupo id={sub_grupo_id} pertence à categoria "
                f"id={subgrupo.categoria_id}, comando categoria id={categoria_id})."
            )

    existente = (
        sessao.query(Comando)
        .filter_by(categoria_id=categoria_id, nome=nome)
        .first()
    )
    if existente is not None:
        raise ServicoError(
            f"Comando '{nome}' ja existe na categoria id={categoria_id}."
        )

    # Remove campos que ja foram passados explicitamente para evitar duplicacao.
    campos.pop("nome", None)
    campos.pop("categoria_id", None)
    campos.pop("sub_grupo_id", None)

    comando = Comando(
        nome=nome,
        categoria_id=categoria_id,
        sub_grupo_id=sub_grupo_id,
        **campos,
    )
    sessao.add(comando)
    sessao.flush()
    sessao.commit()
    return comando


def listar_comandos(
    sessao: Session,
    categoria_id: int | None = None,
    sub_grupo_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Comando]:
    query = sessao.query(Comando)
    if categoria_id is not None:
        query = query.filter_by(categoria_id=categoria_id)
    if sub_grupo_id is not None:
        query = query.filter_by(sub_grupo_id=sub_grupo_id)
    return query.order_by(Comando.id).offset(offset).limit(limit).all()


def contar_comandos(
    sessao: Session,
    categoria_id: int | None = None,
    sub_grupo_id: int | None = None,
) -> int:
    query = sessao.query(Comando)
    if categoria_id is not None:
        query = query.filter_by(categoria_id=categoria_id)
    if sub_grupo_id is not None:
        query = query.filter_by(sub_grupo_id=sub_grupo_id)
    return query.count()


def obter_comando(sessao: Session, comando_id: int) -> Comando:
    comando = sessao.get(Comando, comando_id)
    if comando is None:
        raise NaoEncontrado(f"Comando id={comando_id} nao existe.")
    return comando


def atualizar_comando(
    sessao: Session, comando_id: int, **campos: object
) -> Comando:
    comando = obter_comando(sessao, comando_id)
    if "sub_grupo_id" in campos and campos["sub_grupo_id"] is not None:
        subgrupo = sessao.get(SubGrupo, campos["sub_grupo_id"])
        if subgrupo is None:
            raise NaoEncontrado(f"Sub-grupo id={campos['sub_grupo_id']} nao existe.")
        if subgrupo.categoria_id != comando.categoria_id:
            raise ServicoError(
                "O sub-grupo nao pertence à categoria do comando."
            )
    for chave, valor in campos.items():
        setattr(comando, chave, valor)
    sessao.flush()
    sessao.commit()
    return comando


# ---------------------------------------------------------------------------
# Relacao
# ---------------------------------------------------------------------------


def _tem_caminho(
    sessao: Session, origem_id: int, destino_id: int, visitado: set[int] | None = None
) -> bool:
    """Verifica se existe caminho direto ou indireto de ``origem_id`` para
    ``destino_id`` usando arestas do tipo ``fluxo`` ou ``depende``."""
    if visitado is None:
        visitado = set()
    if origem_id in visitado:
        return False
    visitado.add(origem_id)
    arestas = (
        sessao.query(Relacao)
        .filter_by(origem_id=origem_id)
        .filter(Relacao.tipo.in_(("fluxo", "depende")))
        .all()
    )
    for aresta in arestas:
        if aresta.destino_id == destino_id:
            return True
        if _tem_caminho(sessao, aresta.destino_id, destino_id, visitado):
            return True
    return False


def criar_relacao(
    sessao: Session,
    *,
    origem_id: int,
    destino_id: int,
    tipo: str,
    label: str | None = None,
) -> Relacao:
    """Cria uma relação entre dois comandos.

    Regra 5: ``fluxo`` e ``depende`` não podem formar ciclo (salvo laço
    declarado, que ainda não é modelado — por isso qualquer ciclo é rejeitado).
    """
    from langchain_seif.grafo_tipos import validar_tipo_relacao

    try:
        validar_tipo_relacao(tipo)
    except ValueError as exc:
        raise ServicoError(str(exc)) from exc
    origem = sessao.get(Comando, origem_id)
    if origem is None:
        raise NaoEncontrado(f"Comando origem id={origem_id} nao existe.")
    destino = sessao.get(Comando, destino_id)
    if destino is None:
        raise NaoEncontrado(f"Comando destino id={destino_id} nao existe.")
    if origem_id == destino_id:
        raise ServicoError("Origem e destino não podem ser o mesmo comando.")

    existente = (
        sessao.query(Relacao)
        .filter_by(origem_id=origem_id, destino_id=destino_id, tipo=tipo)
        .first()
    )
    if existente is not None:
        raise ServicoError(
            f"Relacao '{tipo}' de id={origem_id} para id={destino_id} ja existe."
        )

    if tipo in ("fluxo", "depende") and _tem_caminho(
        sessao, destino_id, origem_id
    ):
        raise ServicoError(
            f"Criar '{tipo}' de id={origem_id} para id={destino_id} formaria um ciclo."
        )

    relacao = Relacao(
        origem_id=origem_id, destino_id=destino_id, tipo=tipo, label=label
    )
    sessao.add(relacao)
    sessao.flush()
    sessao.commit()
    return relacao


def listar_relacoes(sessao: Session, limit: int = 50, offset: int = 0) -> list[Relacao]:
    return sessao.query(Relacao).order_by(Relacao.id).offset(offset).limit(limit).all()


def contar_relacoes(sessao: Session) -> int:
    return sessao.query(Relacao).count()


# ---------------------------------------------------------------------------
# Equipe
# ---------------------------------------------------------------------------


def criar_equipe(
    sessao: Session, *, nome: str, descricao: str = "", **campos: object
) -> object:
    """Cria uma equipe.

    Regra: ``nome`` é unico.
    """
    from langchain_seif.models import Equipe

    existente = sessao.query(Equipe).filter_by(nome=nome).first()
    if existente is not None:
        raise ServicoError(f"Equipe '{nome}' ja existe.")
    equipe = Equipe(nome=nome, descricao=descricao, **campos)
    sessao.add(equipe)
    sessao.flush()
    sessao.commit()
    return equipe


def listar_equipes(sessao: Session, limit: int = 50, offset: int = 0) -> list[object]:
    from langchain_seif.models import Equipe

    return sessao.query(Equipe).order_by(Equipe.id).offset(offset).limit(limit).all()


def contar_equipes(sessao: Session) -> int:
    from langchain_seif.models import Equipe

    return sessao.query(Equipe).count()


def obter_equipe(sessao: Session, equipe_id: int) -> object:
    from langchain_seif.models import Equipe

    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise NaoEncontrado(f"Equipe id={equipe_id} nao existe.")
    return equipe


def atualizar_equipe(sessao: Session, equipe_id: int, **campos: object) -> object:
    from langchain_seif.models import Equipe

    equipe = obter_equipe(sessao, equipe_id)
    if "nome" in campos and campos["nome"] is not None:
        existente = sessao.query(Equipe).filter_by(nome=campos["nome"]).first()
        if existente is not None and existente.id != equipe_id:
            raise ServicoError(f"Equipe '{campos['nome']}' ja existe.")
    for chave, valor in campos.items():
        if valor is not None:
            setattr(equipe, chave, valor)
    sessao.flush()
    sessao.commit()
    return equipe


def associar_comando_equipe(
    sessao: Session, equipe_id: int, comando_id: int
) -> None:
    """Associa um comando a uma equipe (tabela de associação ``equipe_comando``)."""
    from langchain_seif.models import Comando, Equipe, equipe_comando

    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise NaoEncontrado(f"Equipe id={equipe_id} nao existe.")
    comando = sessao.get(Comando, comando_id)
    if comando is None:
        raise NaoEncontrado(f"Comando id={comando_id} nao existe.")

    ja_associado = (
        sessao.query(equipe_comando)
        .filter_by(equipe_id=equipe_id, comando_id=comando_id)
        .first()
    )
    if ja_associado is not None:
        raise ServicoError(
            f"Comando id={comando_id} já está associado à equipe id={equipe_id}."
        )

    sessao.execute(
        equipe_comando.insert().values(equipe_id=equipe_id, comando_id=comando_id)
    )
    sessao.flush()
    sessao.commit()


def desassociar_comando_equipe(sessao: Session, equipe_id: int, comando_id: int) -> None:
    """Remove a associação comando-equipe."""
    from langchain_seif.models import equipe_comando

    resultado = sessao.execute(
        equipe_comando.delete().where(
            equipe_comando.c.equipe_id == equipe_id,
            equipe_comando.c.comando_id == comando_id,
        )
    )
    sessao.flush()
    sessao.commit()
    if resultado.rowcount == 0:
        raise ServicoError(
            f"Comando id={comando_id} não está associado à equipe id={equipe_id}."
        )


# ---------------------------------------------------------------------------
# GrupoPersonalizado
# ---------------------------------------------------------------------------


def criar_grupo_personalizado(
    sessao: Session, *, nome: str, equipe_id: int, cor: str | None = None
) -> object:
    from langchain_seif.models import Equipe, GrupoPersonalizado

    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise NaoEncontrado(f"Equipe id={equipe_id} nao existe.")
    existente = (
        sessao.query(GrupoPersonalizado)
        .filter_by(equipe_id=equipe_id, nome=nome)
        .first()
    )
    if existente is not None:
        raise ServicoError(
            f"Grupo '{nome}' ja existe na equipe id={equipe_id}."
        )
    grupo = GrupoPersonalizado(nome=nome, cor=cor, equipe_id=equipe_id)
    sessao.add(grupo)
    sessao.flush()
    sessao.commit()
    return grupo


def listar_grupos(
    sessao: Session,
    equipe_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[object]:
    from langchain_seif.models import GrupoPersonalizado

    query = sessao.query(GrupoPersonalizado)
    if equipe_id is not None:
        query = query.filter_by(equipe_id=equipe_id)  
    return query.order_by(GrupoPersonalizado.id).offset(offset).limit(limit).all()


def contar_grupos(sessao: Session, equipe_id: int | None = None) -> int:
    from langchain_seif.models import GrupoPersonalizado

    query = sessao.query(GrupoPersonalizado)
    if equipe_id is not None:
        query = query.filter_by(equipe_id=equipe_id)  
    return query.count()




# ---------------------------------------------------------------------------
# Fonte (antiga ServidorMCP; S5.1)
# ---------------------------------------------------------------------------


def criar_fonte(
    sessao: Session,
    *,
    nome: str,
    tipo: str = "mcp-stdio",
    transporte: str | None = None,
    binario: str | None = None,
    comando: str | None = None,
    args: list[str] | None = None,
    url: str | None = None,
    config: dict | None = None,
    confianca: str = "terceiro",
    estado: str = "quarentena",
    env_refs: list[str] | None = None,
) -> Fonte:
    from langchain_seif.config import validar_comando_fonte_permitido, variaveis_sistema_proibidas

    binario_efetivo = binario if binario is not None else comando
    transporte_efetivo = transporte or ("http" if tipo == "mcp-http" else "stdio")
    if tipo in ("mcp-stdio", "cli"):
        validar_comando_fonte_permitido(tipo, binario_efetivo, args)
    if confianca != "proprio" and env_refs:
        proibidas = variaveis_sistema_proibidas()
        for var in env_refs:
            if var in proibidas:
                raise ServicoError(
                    f"Variável do sistema '{var}' não é permitida em env_refs de fonte terceira."
                )

    existente = sessao.query(Fonte).filter_by(nome=nome).first()
    if existente is not None:
        raise ServicoError(f"Fonte '{nome}' ja existe.")
    fonte = Fonte(
        nome=nome,
        tipo=tipo,
        transporte=transporte_efetivo,
        binario=binario_efetivo,
        comando=binario_efetivo,
        args=args or [],
        url=url,
        config=config or {},
        confianca=confianca,
        estado=estado,
        env_refs=env_refs or [],
    )
    sessao.add(fonte)
    sessao.flush()
    sessao.commit()
    return fonte


def listar_fontes(
    sessao: Session, limit: int = 50, offset: int = 0
) -> list[Fonte]:
    return (
        sessao.query(Fonte)
        .order_by(Fonte.id)
        .offset(offset)
        .limit(limit)
        .all()
    )


def contar_fontes(sessao: Session) -> int:
    return sessao.query(Fonte).count()


def obter_fonte(sessao: Session, fonte_id: int) -> Fonte:
    fonte = sessao.get(Fonte, fonte_id)
    if fonte is None:
        raise NaoEncontrado(f"Fonte id={fonte_id} nao existe.")
    return fonte


def atualizar_fonte(
    sessao: Session, fonte_id: int, **campos: object
) -> Fonte:
    from langchain_seif.config import validar_comando_fonte_permitido, variaveis_sistema_proibidas

    fonte = obter_fonte(sessao, fonte_id)
    tipo_efetivo = str(campos.get("tipo") or fonte.tipo)
    if "binario" in campos and campos["binario"] is not None:
        binario_efetivo: object = campos["binario"]
    elif "comando" in campos and campos["comando"] is not None:
        binario_efetivo = campos["comando"]
    else:
        binario_efetivo = fonte.binario or fonte.comando

    args_efetivos = (
        campos["args"] if "args" in campos and campos["args"] is not None else fonte.args
    )
    if tipo_efetivo in ("mcp-stdio", "cli"):
        validar_comando_fonte_permitido(
            tipo_efetivo,
            str(binario_efetivo) if binario_efetivo is not None else None,
            list(args_efetivos) if isinstance(args_efetivos, (list, tuple)) else None,
        )

    confianca_efetiva = str(campos.get("confianca") or fonte.confianca)
    env_refs_efetivas = (
        campos["env_refs"]
        if "env_refs" in campos and campos["env_refs"] is not None
        else fonte.env_refs
    )
    if confianca_efetiva != "proprio" and isinstance(env_refs_efetivas, (list, tuple)):
        proibidas = variaveis_sistema_proibidas()
        for var in env_refs_efetivas:
            if var in proibidas:
                raise ServicoError(
                    f"Variável do sistema '{var}' não é permitida em env_refs de fonte terceira."
                )

    for chave, valor in campos.items():
        if valor is not None:
            setattr(fonte, chave, valor)
    if "binario" in campos and campos["binario"] is not None:
        fonte.comando = str(campos["binario"])
    elif "comando" in campos and campos["comando"] is not None:
        fonte.binario = str(campos["comando"])
    if tipo_efetivo == "mcp-http" and "transporte" not in campos:
        fonte.transporte = "http"

    sessao.flush()
    sessao.commit()
    return fonte


# ---------------------------------------------------------------------------
# Comando: classificação de efeito e liberação (Regra 9)
# ---------------------------------------------------------------------------


def classificar_comando(
    sessao: Session,
    comando_id: int,
    *,
    efeito: str | None = None,
    efeito_classificado: bool | None = None,
    liberacao: str | None = None,
    aprovacao: str | None = None,
    saida_nao_confiavel: bool | None = None,
    motivo: str | None = None,
    revisor: str | None = None,
) -> Comando:
    """Atualiza classificação de efeito e liberação de um comando.

    Regra 9: só vai a 'liberado' com efeito_classificado=True.
    Regra S4: aprovacao='nenhuma' exige motivo explícito.
    """
    from pathlib import Path

    from langchain_seif.config import get_settings
    from langchain_seif.services.fontes import FONTES_DIR, registrar_classificacao_em_manifesto

    comando = obter_comando(sessao, comando_id)

    if aprovacao == "nenhuma" and not (motivo and motivo.strip()):
        raise ServicoError("aprovacao='nenhuma' exige motivo explícito")

    if efeito is not None:
        comando.efeito = efeito
    if efeito_classificado is not None:
        comando.efeito_classificado = efeito_classificado
    if aprovacao is not None:
        comando.aprovacao = aprovacao
    if saida_nao_confiavel is not None:
        comando.saida_nao_confiavel = saida_nao_confiavel
    if liberacao is not None:
        if liberacao == "liberado" and not comando.efeito_classificado:
            raise ServicoError("Regra 9: liberacao='liberado' exige efeito_classificado=true")
        comando.liberacao = liberacao
    if comando.liberacao == "liberado" and not comando.efeito_classificado:
        comando.liberacao = "quarentena"

    sessao.flush()

    # Grava de volta em fontes/<id>/efeitos.yaml quando aplicável
    fontes_dir = Path(get_settings().FONTES_DIR)
    if not fontes_dir.is_absolute():
        from langchain_seif.projects import get_project_root

        raiz_projeto = get_project_root()
        if raiz_projeto is not None:
            fontes_dir = raiz_projeto / fontes_dir
    if comando.efeito_classificado and (
        comando.fonte is not None or fontes_dir != FONTES_DIR
    ):
        registrar_classificacao_em_manifesto(
            comando,
            efeito=efeito,
            aprovacao=aprovacao,
            motivo=motivo,
            revisor=revisor,
            fontes_dir=fontes_dir,
        )
    # A rota autenticada sela o arquivo e o aceite antes do commit final da sessão.
    return comando


# ---------------------------------------------------------------------------
# Resolução de credencial da equipe (Demanda 7, S3.1 item 3)
# ---------------------------------------------------------------------------


def resolver_credencial(equipe: object) -> dict[str, str]:
    """Resolve as credenciais da equipe para uso em subprocesso.

    Ordem de prioridade:
    1. token_ref da equipe (se for env: ou file:)
    2. Variável de ambiente SEIF_ENGINE_TOKEN (via settings, carrega .env)
    3. Sessão do seif login (não implementado aqui)

    Retorna dict com variáveis de ambiente para o subprocesso.
    Nunca expõe o valor do token diretamente.
    """
    import os
    import stat
    from pathlib import Path

    from langchain_seif.config import get_settings

    settings = get_settings()
    env = {}

    # engine_url
    if getattr(equipe, "engine_url", None):
        env["SEIF_ENGINE_URL"] = equipe.engine_url

    # workspace_id -> SEIF_WORKSPACE_ID (não SEIF_WORKSPACE que é o caminho do nexus)
    if getattr(equipe, "workspace_id", None):
        env["SEIF_WORKSPACE_ID"] = equipe.workspace_id

    # token_ref: pode ser env:VAR ou file:path
    token_ref = getattr(equipe, "token_ref", None)
    if token_ref:
        if token_ref.startswith("env:"):
            var_name = token_ref[4:]
            from langchain_seif.config import token_ref_env_permitidas

            # Defesa em profundidade: o valor pode vir de um banco anterior à lista permitida.
            if var_name not in token_ref_env_permitidas():
                raise ServicoError(f"token_ref env:{var_name} fora da lista permitida de variáveis")
            # Usa settings que carrega .env, não os.environ direto
            valor = getattr(settings, var_name, None) or os.environ.get(var_name)
            if hasattr(valor, "get_secret_value"):  # SEIF_ENGINE_TOKEN é SecretStr nas settings
                valor = valor.get_secret_value()
            if valor:
                env["SEIF_ENGINE_TOKEN"] = valor
            else:
                raise ServicoError(f"Variável de ambiente '{var_name}' não definida para token_ref")
        elif token_ref.startswith("file:"):
            file_path = token_ref[5:]
            path = Path(file_path).expanduser().resolve()

            # Segurança: restringe a diretórios permitidos (home do usuário ou /etc/seif)
            allowed_dirs = [
                Path.home() / ".seif",
                Path("/etc/seif"),
                Path.cwd() / "secrets",  # para testes locais
            ]
            try:
                # Verifica se o caminho está dentro de um diretório permitido
                if not any(path.is_relative_to(d) for d in allowed_dirs if d.exists()):
                    raise ServicoError(
                        f"Caminho de token não permitido: '{file_path}'. "
                        f"Diretórios permitidos: ~/.seif/, /etc/seif/, ./secrets/"
                    )

                # Verifica permissões 0600 (apenas dono lê/escreve)
                st = path.stat()
                if stat.S_IMODE(st.st_mode) != 0o600:
                    raise ServicoError(
                        f"Arquivo de token '{file_path}' deve ter permissões 0600 "
                        f"(atual: {oct(stat.S_IMODE(st.st_mode))})"
                    )

                with open(path) as f:
                    token = f.read().strip()
                if token:
                    env["SEIF_ENGINE_TOKEN"] = token
            except OSError as e:
                raise ServicoError(f"Erro ao ler token do arquivo '{file_path}': {e}")
        else:
            # Não deveria chegar aqui porque o schema valida, mas por segurança
            raise ServicoError("token_ref deve ser env:VAR ou file:path")

    # Fallback: SEIF_ENGINE_TOKEN do settings (carrega .env)
    if "SEIF_ENGINE_TOKEN" not in env and settings.SEIF_ENGINE_TOKEN:
        env["SEIF_ENGINE_TOKEN"] = settings.SEIF_ENGINE_TOKEN.get_secret_value()

    return env


# ---------------------------------------------------------------------------
# Paginação
# ---------------------------------------------------------------------------


def paginar(
    total: int, limit: int, offset: int
) -> dict[str, int | list[int] | None]:
    """Calcula metadados de paginação."""
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    paginas = max(1, -(-total // limit)) if total else 1
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "paginas": paginas,
    }
