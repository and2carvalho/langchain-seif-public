"""Cria projetos a partir de arquivos de modelo, com decisões pendentes de aceite."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import yaml
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from langchain_seif.aceites import arquivos_de_seguranca, arquivos_pendentes
from langchain_seif.config import validar_comando_fonte_permitido
from langchain_seif.contexto import _SEGREDOS
from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
from langchain_seif.fluxo import ID_RE, carregar_fluxo
from langchain_seif.models import AceiteArquivo, Fonte
from langchain_seif.projects import get_project_root, novo_projeto, set_active_project
from langchain_seif.services.pacote import importar_pacote

FORMATO = "langchain-seif.modelo.v1"
EQUIPE = "equipe.seif-equipe.json"
_MAX_ARQUIVOS = 256
_MAX_ARQUIVO = 1024 * 1024
_MAX_MODELO = 8 * 1024 * 1024
_MAX_PACOTE = 12 * 1024 * 1024
_ARQUIVO = re.compile(r"[\w-][\w.-]*\Z")
_FONTE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}\Z")
_SEGREDO_CAMPO = re.compile(
    r"""(?ix)
    (?:^|[\s{,])["']?(?:[\w-]*[_-])?
    (?:api[_-]?key|[\w-]*token|password|passwd|senha|secret|segredo|authorization)
    ["']?\s*[:=]\s*["']?[^\s"'\[\]{},;#]{1,}
    |
    \b[a-z][a-z0-9+.-]*://[^\s/@:]+:[^\s/@]+@
    |
    --(?:token(?:-file)?|password|api-key)(?:$|[=\s]|["']\s*,\s*["'])
    """
)
_SEGREDO_CHAVE = re.compile(
    r"(?i)(?:[\w-]*[_-])?(?:api[_-]?key|[\w-]*token|password|passwd|senha|"
    r"private[_-]?key|secret|segredo|authorization)\Z"
)
_FONTES_SEIF = {
    "seif": ("mcp-stdio", ["mcp", "serve"]),
    "seif-cli": ("cli", []),
    "seif-context": ("mcp-stdio", ["ctx", "mcp", "--project", "context"]),
}


def _arquivo_modelo(caminho: str) -> bool:
    partes = caminho.split("/")
    if len(partes) > 16 or not all(
        _ARQUIVO.fullmatch(p) or (p == ".espacial.yaml" and partes[0] == "context") for p in partes
    ):
        return False
    if caminho in {"projeto.yaml", "liberacoes.yaml", EQUIPE, "grafos/tipos.yaml"}:
        return True
    if partes[0] == "fontes":
        return (
            len(partes) == 3 and _FONTE.fullmatch(partes[1]) is not None
            and partes[2] in {"fonte.yaml", "efeitos.yaml"}
        )
    if partes[0] == "fluxos":
        return len(partes) == 2 and caminho.endswith(".yaml")
    if partes[0] == "skills":
        return caminho == "skills/fontes.yaml" or (len(partes) == 3 and partes[2] == "SKILL.md")
    return partes[0] == "context" and len(partes) >= 2 and Path(caminho).suffix in {
        ".md", ".txt", ".yaml", ".yml", ".json",
    }


def _json_objeto(texto: str) -> dict[str, Any]:
    def sem_duplicatas(pares: list[tuple[str, Any]]) -> dict[str, Any]:
        resultado = dict(pares)
        if len(resultado) != len(pares):
            raise ValueError("Chave duplicada no JSON do modelo.")
        return resultado

    try:
        dados = json.loads(texto, object_pairs_hook=sem_duplicatas)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("JSON do modelo inválido.") from exc
    if not isinstance(dados, dict):
        raise TypeError("O JSON do modelo deve ser um objeto.")
    return dados


def _yaml_objeto(texto: str, nome: str) -> dict[str, Any]:
    try:
        dados = yaml.safe_load(texto)
    except (yaml.YAMLError, RecursionError) as exc:
        raise ValueError(f"YAML inválido em {nome}.") from exc
    if not isinstance(dados, dict):
        raise TypeError(f"{nome} deve conter um objeto YAML.")
    return dados


def _tem_segredo(texto: str) -> bool:
    return bool(_SEGREDOS.search(texto) or _SEGREDO_CAMPO.search(texto))


def _conferir_segredos(caminho: str, texto: str) -> None:
    if _tem_segredo(texto):
        raise ValueError(f"Possível segredo no arquivo {caminho}.")
    if Path(caminho).suffix not in {".json", ".yaml", ".yml"}:
        return
    try:
        pilha = [yaml.safe_load(texto)] if Path(caminho).suffix != ".json" else [json.loads(texto)]
    except (ValueError, yaml.YAMLError, RecursionError) as exc:
        raise ValueError(f"Arquivo estruturado inválido no modelo: {caminho}.") from exc
    vistos = set()
    while pilha:
        valor = pilha.pop()
        if id(valor) in vistos:
            continue
        vistos.add(id(valor))
        if isinstance(valor, dict):
            for chave, item in valor.items():
                if _SEGREDO_CHAVE.fullmatch(str(chave)) and item:
                    raise ValueError(f"Possível segredo no arquivo {caminho}.")
                pilha.append(item)
        elif isinstance(valor, list):
            pilha.extend(valor)
        elif isinstance(valor, str) and _tem_segredo(valor):
            raise ValueError(f"Possível segredo no arquivo {caminho}.")


def _ler_regular(caminho: str | Path, limite: int, *, diretorio: int | None = None) -> bytes:
    descritor = os.open(caminho, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=diretorio)
    with os.fdopen(descritor, "rb") as arquivo:
        dados = os.fstat(arquivo.fileno())
        if not stat.S_ISREG(dados.st_mode):
            raise ValueError("O modelo aceita somente arquivos regulares.")
        bruto = arquivo.read(limite + 1)
        if len(bruto) > limite:
            raise ValueError("O conteúdo do modelo excede o limite de tamanho.")
        return bruto


def _ler_pasta(origem: Path) -> dict[str, str]:
    def interromper(exc: OSError) -> None:
        raise exc

    arquivos = {}
    total = 0
    for pasta, diretorios, nomes, descritor in os.fwalk(origem, onerror=interromper):
        if len(Path(pasta).relative_to(origem).parts) >= 16:
            raise ValueError("O modelo excede o limite de profundidade de pastas.")
        for nome in (*diretorios, *nomes):
            if stat.S_ISLNK(os.stat(nome, dir_fd=descritor, follow_symlinks=False).st_mode):
                raise ValueError("Links simbólicos não são permitidos no modelo.")
        for nome in nomes:
            relativo = (Path(pasta) / nome).relative_to(origem).as_posix()
            if not _arquivo_modelo(relativo):
                raise ValueError("O modelo contém um arquivo fora dos caminhos permitidos.")
            if len(arquivos) >= _MAX_ARQUIVOS:
                raise ValueError("O modelo excede o limite de quantidade de arquivos.")
            bruto = _ler_regular(nome, min(_MAX_ARQUIVO, _MAX_MODELO - total), diretorio=descritor)
            total += len(bruto)
            arquivos[relativo] = bruto.decode("utf-8")
    return arquivos


def _ler_modelo(origem: Path, digest_esperado: str | None) -> dict[str, str]:
    if origem.is_symlink():
        raise ValueError("O modelo deve ser um arquivo ou pasta sem links simbólicos.")
    if origem.is_dir():
        if digest_esperado is not None:
            raise ValueError("--digest-esperado se aplica a um pacote de modelo.")
        arquivos = _ler_pasta(origem)
    else:
        if digest_esperado is None or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest_esperado):
            raise ValueError("Informe --digest-esperado sha256:<64 hex> para um pacote de modelo.")
        if not origem.is_file():
            raise ValueError("O pacote de modelo deve ser um arquivo regular.")
        bruto = _ler_regular(origem, _MAX_PACOTE)
        if "sha256:" + hashlib.sha256(bruto).hexdigest() != digest_esperado:
            raise ValueError("Digest do pacote de modelo divergente.")
        pacote = _json_objeto(bruto.decode("utf-8"))
        arquivos = pacote.get("arquivos")
        if pacote.get("formato") != FORMATO or not isinstance(arquivos, dict):
            raise ValueError("Formato de pacote de modelo desconhecido.")

    if len(arquivos) > _MAX_ARQUIVOS:
        raise ValueError("O modelo excede o limite de quantidade de arquivos.")
    chaves = set()
    total = 0
    for caminho, texto in arquivos.items():
        if not _arquivo_modelo(caminho) or not isinstance(texto, str):
            raise ValueError("O modelo contém um arquivo fora dos caminhos permitidos.")
        chave = caminho.casefold()
        if chave in chaves:
            raise ValueError("O modelo contém caminhos equivalentes.")
        chaves.add(chave)
        tamanho = len(texto.encode("utf-8"))
        total += tamanho
        if tamanho > _MAX_ARQUIVO or total > _MAX_MODELO:
            raise ValueError("O conteúdo do modelo excede o limite de tamanho.")
        _conferir_segredos(caminho, texto)
    return arquivos


def _validar_fonte(dados: dict[str, Any], nome: str) -> None:
    if not _FONTE.fullmatch(nome):
        raise ValueError("Nome de fonte inválido no modelo.")
    tipo = dados.get("tipo")
    binario = dados.get("binario") or dados.get("comando")
    args = dados.get("args", [])
    if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
        raise ValueError("Argumentos de fonte inválidos no modelo.")
    if tipo == "cli+mcp-stdio" and nome == "seif" and binario == "seif" and not args:
        for tipo, args in _FONTES_SEIF.values():
            validar_comando_fonte_permitido(tipo, binario, args)
        return
    if tipo not in {"cli", "mcp-stdio"} or dados.get("transporte", "stdio") != "stdio" or dados.get("url"):
        raise ValueError("A fonte do modelo precisa de um binário e argumentos na lista permitida.")
    if not isinstance(binario, str) or dados.get("comando") not in {None, binario}:
        raise ValueError("Binário de fonte inválido no modelo.")
    if nome in _FONTES_SEIF and (binario != "seif" or (tipo, args) != _FONTES_SEIF[nome]):
        raise ValueError("A fonte SEIF no modelo diverge da configuração local.")
    validar_comando_fonte_permitido(tipo, binario, args)
    if tipo == "cli":
        comandos = dados.get("comandos", []) or (dados.get("config") or {}).get("comandos", [])
        for item in comandos:
            verbo = item.get("cli_verbo") or item.get("nome") or item.get("nome_tool")
            if not isinstance(verbo, str) or not verbo.strip():
                raise ValueError("Verbo de fonte inválido no modelo.")
            validar_comando_fonte_permitido(tipo, binario, args, verbo=verbo)


def _aplicar(raiz: Path, arquivos: dict[str, str], equipe: dict | None) -> list[dict[str, str | None]]:
    importados = set()
    fontes: dict[str, dict] = {}
    for relativo, texto in arquivos.items():
        if relativo in {"projeto.yaml", EQUIPE}:
            continue
        partes = relativo.split("/")
        if partes[0] == "fontes" and partes[2] == "fonte.yaml":
            fonte = partes[1]
            dados = _yaml_objeto(texto, relativo)
            if dados.get("id", fonte) != fonte:
                raise ValueError("O id da fonte diverge da pasta no modelo.")
            _validar_fonte(dados, fonte)
            if fonte in _FONTES_SEIF:
                continue
            campos = {"id", "tipo", "binario", "comando", "args", "comandos"}
            dados = {campo: dado for campo, dado in dados.items() if campo in campos}
            texto = yaml.safe_dump(dados, allow_unicode=True)
            fontes[fonte] = dados
        caminho = raiz / relativo
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(texto, encoding="utf-8")
        importados.add(relativo)

    with criar_sessao_local()() as sessao:
        if equipe is not None:
            documento = equipe["equipe"]
            por_nome = {}
            for fonte in documento.get("fontes", []):
                nome = fonte["nome"]
                _validar_fonte(fonte, nome)
                fonte.update(confianca="terceiro", env_refs=[], estado="quarentena")
                if nome in fontes or nome in por_nome:
                    raise ValueError("Uma mesma fonte foi declarada mais de uma vez no modelo.")
                por_nome[nome] = fonte
            for comando in documento.get("comandos", []):
                if comando.get("executor") == "cli":
                    fonte = por_nome.get(comando.get("fonte"))
                    verbo = comando.get("cli_verbo")
                    if fonte is None or fonte["tipo"] != "cli" or not isinstance(verbo, str) or not verbo.strip():
                        raise ValueError("Comando CLI sem uma fonte e verbo autorizados no pacote de equipe.")
                    validar_comando_fonte_permitido(
                        "cli", fonte.get("binario") or fonte.get("comando"), fonte.get("args", []), verbo=verbo,
                    )
            for identificador, texto in equipe.get("fluxos", {}).items():
                if not ID_RE.fullmatch(identificador) or not isinstance(texto, str):
                    raise ValueError("Fluxo inválido no pacote de equipe.")
                relativo = f"fluxos/{identificador}.yaml"
                importados.add(relativo)
                # Um fluxo de mesmo id no scaffold cede lugar ao do modelo.
                caminho = raiz / relativo
                if relativo not in arquivos:
                    caminho.unlink(missing_ok=True)
            importar_pacote(sessao, raiz, equipe)
        for nome, fonte in fontes.items():
            binario = fonte.get("binario") or fonte.get("comando")
            sessao.add(Fonte(
                nome=nome, tipo=fonte["tipo"], transporte="stdio", comando=binario, binario=binario,
                args=fonte.get("args", []), confianca="terceiro", env_refs=[], estado="quarentena",
            ))
        for relativo in importados:
            caminho = Path(relativo)
            if caminho.parent == Path("fluxos"):
                carregar_fluxo(raiz, caminho.stem)
        nomes = importados.intersection(arquivos_de_seguranca(raiz, sessao))
        if nomes:
            sessao.execute(delete(AceiteArquivo).where(AceiteArquivo.arquivo.in_(nomes)))
        sessao.commit()
        return arquivos_pendentes(raiz, sessao)


def novo_de_modelo(
    destino: Path, origem: Path, *, nome: str | None, digest_esperado: str | None, sem_seif: bool,
) -> dict[str, Any]:
    arquivos = _ler_modelo(origem.expanduser(), digest_esperado)
    manifesto = _yaml_objeto(arquivos.get("projeto.yaml", ""), "projeto.yaml")
    if manifesto.get("formato_versao") != 1:
        raise ValueError("Versão de projeto no modelo desconhecida.")
    nome = nome if nome is not None else manifesto.get("nome")
    if not isinstance(nome, str) or not nome.strip():
        raise ValueError("Informe o nome do novo projeto.")
    equipe = _json_objeto(arquivos[EQUIPE]) if EQUIPE in arquivos else None
    if destino.is_symlink() or (destino.exists() and (not destino.is_dir() or any(destino.iterdir()))):
        raise ValueError("O destino do modelo precisa ser uma pasta ausente ou vazia.")
    destino = destino.resolve()
    destino.parent.mkdir(parents=True, exist_ok=True)
    anterior = get_project_root()
    with TemporaryDirectory(prefix=".langchain-seif-modelo-", dir=destino.parent) as pasta:
        raiz = Path(pasta) / "projeto"
        try:
            resultado = novo_projeto(raiz, nome=nome, sem_seif=sem_seif, liberar="nada")
            pendencias = _aplicar(raiz, arquivos, equipe)
        except (AttributeError, KeyError, IntegrityError) as exc:
            raise ValueError("Estrutura do modelo inválida.") from exc
        finally:
            fechar_engines_projeto(str(raiz))
            set_active_project(anterior)
        raiz.rename(destino)
    set_active_project(destino)
    return {**resultado, "caminho": str(destino), "pendente_de_aceite": pendencias}
