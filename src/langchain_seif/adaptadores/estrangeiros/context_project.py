"""Importador do projeto de contexto do workstation (``context-project.json``), só proposta.

Lê **um** arquivo (``seif-context-workstation.project.v1``) e propõe, por par
``consumer``/``objetivo``: o arquivo de instruções, os arquivos das fontes ``inline`` que as
camadas ligam, as camadas e fontes externas que o operador precisa trazer à mão, e os testes
de contexto (``context/tests/*.yaml``) que dá para expressar. Nada é lido além do JSON: as
pastas das fontes ``folder``/``git``/``file`` ficam como referência, nunca percorridas.

O que o nosso modelo não tem vira ``perdas`` com severidade. Quando a perda **ampliaria**
o acesso (``itemFilter``, ``requiresInput``, camada de ``provider``, modo ``on-demand``), a
camada não é proposta. Teste sem nenhuma asserção expressável é recusado: passaria vazio.
"""

from __future__ import annotations

import math
import re
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import ValidationError

from langchain_seif.adaptadores.estrangeiros.comum import (
    LIMITE_DOCUMENTO,
    LIMITE_TEXTO,
    Coletor,
    FormatoEstrangeiroInvalido,
    carregar_json,
    consumer_valido,
    destinos_existentes,
    exigir_origem_sem_link,
    gravar_proposta,
    id_valido,
    ler_arquivo_regular,
    montar_proposta,
    rotulo,
    sha256_bytes,
    texto_curto,
    varrer_documento,
)
from langchain_seif.contexto_testes import TesteContexto

SCHEMA = "seif-context-workstation.project.v1"
NOME_ARQUIVO = "context-project.json"
LIMITES = {"sources": 200, "layers": 200, "objectives": 200, "profiles": 200, "consumers": 100,
           "tests": 500, "rules": 100, "pares": 400, "globs": 50}
_PARTICIPACAO = {"auto", "include", "exclude"}
_MODOS = {"inline", "retrieve", "on-demand"}
_TIPOS_FONTE = {"folder", "git", "file", "inline"}
_GLOB = re.compile(r"[*?\[\]{}]")
_ID_PROJETO = re.compile(r"cp-[a-z0-9-]{1,60}")
_SEGMENTO = re.compile(r"[\w][\w. -]*")


def _localizar(origem: Path | str) -> Path:
    caminho = exigir_origem_sem_link(origem)
    if caminho.is_file():
        return caminho
    for candidato in (caminho / NOME_ARQUIVO, caminho / "context" / NOME_ARQUIVO):
        if candidato.is_symlink() or candidato.parent.is_symlink():
            raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", f"{NOME_ARQUIVO} ou sua pasta é um symlink")
        if candidato.is_file():
            return candidato
    raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", f"{NOME_ARQUIVO} não encontrado na pasta")


def _lista(doc: dict[str, Any], chave: str) -> list[Any]:
    valor = doc.get(chave)
    if valor is None:
        return []
    if not isinstance(valor, list):
        raise FormatoEstrangeiroInvalido("ESTRUTURA_INVALIDA", f"'{chave}' deve ser uma lista")
    if len(valor) > LIMITES[chave]:
        raise FormatoEstrangeiroInvalido("LIMITE_EXCEDIDO", f"'{chave}' tem mais de {LIMITES[chave]} itens")
    return valor


def _indexar(itens: list[Any], tipo: str, coletor: Coletor, *, consumer: bool = False) -> dict[str, dict[str, Any]]:
    indice: dict[str, dict[str, Any]] = {}
    for item in itens:
        identificador = item.get("id") if isinstance(item, dict) else None
        if not isinstance(item, dict):
            coletor.recusar(tipo, None, "ITEM_NAO_E_OBJETO")
        elif not id_valido(identificador):
            coletor.recusar(tipo, identificador, "ID_FORA_DO_FORMATO_DO_MOTOR")
        elif consumer and not consumer_valido(identificador):
            coletor.recusar(tipo, identificador, "ID_RESERVADO", "colide com context/tests/")
        elif identificador in indice:
            raise FormatoEstrangeiroInvalido("ESTRUTURA_INVALIDA", f"id duplicado em {tipo}: {rotulo(identificador)}")
        else:
            indice[identificador] = item
    return indice


def _numero(valor: Any) -> int | float | None:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    return valor if math.isfinite(valor) else None


def _inteiro(valor: Any) -> int | None:
    numero = _numero(valor)
    return int(numero) if numero is not None and numero >= 0 and float(numero).is_integer() else None


def _caminho_relativo(valor: Any) -> str | None:
    """Caminho relativo e confinado, ou ``None``. Aceita globs (``**``)."""
    if not isinstance(valor, str) or not valor or len(valor) > 200 or "\0" in valor or "\\" in valor:
        return None
    # ``:`` barra esquema (``https:``), unidade (``C:``) e ``host:caminho`` de scp/git.
    if valor.startswith(("/", "~")) or ":" in valor or "@" in valor:
        return None
    partes = PurePosixPath(valor).parts
    if not partes or any(p in {"..", "."} for p in partes):
        return None
    return valor


def _globs(valor: Any, onde: str, coletor: Coletor) -> list[str]:
    if valor is None:
        return []
    if not isinstance(valor, list) or len(valor) > LIMITES["globs"]:
        coletor.aviso(f"{onde}: lista de padrões inválida ou grande demais; ignorada")
        return []
    saida = []
    for item in valor:
        if _caminho_relativo(item) is None:
            coletor.recusar("padrao", item, "PADRAO_INSEGURO", onde)
        else:
            saida.append(item)
    return saida


def _fontes(fontes: dict[str, dict[str, Any]], coletor: Coletor) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """``(inline por id, externas)``; nada é lido do disco."""
    inline: dict[str, dict[str, Any]] = {}
    externas: list[dict[str, Any]] = []
    for identificador, fonte in fontes.items():
        tipo = fonte.get("type")
        onde = f"sources.{identificador}"
        if not isinstance(tipo, str) or tipo not in _TIPOS_FONTE:
            coletor.recusar("fonte", identificador, "TIPO_DE_FONTE_DESCONHECIDO", rotulo(tipo) or "")
            continue
        if fonte.get("connector") is not None:
            coletor.perda("conector_nao_importado", onde, "reduz_contexto",
                          "conectores e referências de segredo ficam no destino (vinculação de implantação)")
        resolucao = fonte.get("resolution")
        if resolucao == "live":
            coletor.perda("fonte_viva", onde, "reduz_contexto",
                          "a fonte é lida pelo runtime de origem; aqui nada é lido nem congelado")
        if tipo == "inline":
            bloco = fonte.get("inline") if isinstance(fonte.get("inline"), dict) else {}
            conteudo = bloco.get("content")
            if not isinstance(conteudo, str) or not conteudo.strip():
                coletor.recusar("fonte", identificador, "INLINE_SEM_CONTEUDO")
            elif len(conteudo) > LIMITE_TEXTO:
                coletor.recusar("fonte", identificador, "TEXTO_GRANDE_DEMAIS")
            else:
                inline[identificador] = {"titulo": texto_curto(bloco.get("title"), 120) or identificador,
                                         "conteudo": conteudo}
            continue
        localizador = _caminho_relativo(fonte.get("path"))
        if localizador is None or _GLOB.search(localizador):
            coletor.recusar("fonte", identificador, "LOCALIZADOR_INSEGURO",
                            "só caminho relativo ao projeto, sem '..' nem esquema")
            continue
        externas.append({
            "id": identificador, "nome": texto_curto(fonte.get("name"), 120), "tipo": tipo,
            "localizador": localizador, "resolucao": resolucao if resolucao in ("pinned", "live") else None,
            "include": _globs(fonte.get("include"), f"{onde}.include", coletor),
            "exclude": _globs(fonte.get("exclude"), f"{onde}.exclude", coletor),
            "estado": "nao_importada",
            "acao": "copiar à mão para o consumer que deve ler, depois do aceite do operador",
        })
    return inline, externas


def _teto(item: dict[str, Any]) -> int | None:
    orcamento = item.get("budget")
    return _inteiro(orcamento.get("maxTokens")) if isinstance(orcamento, dict) else None


def _ligacoes(camada: dict[str, Any]) -> list[Any]:
    ligacoes = camada.get("bindings")
    return ligacoes if isinstance(ligacoes, list) else []


def _camada_bloqueada(camada: dict[str, Any]) -> str | None:
    if camada.get("itemFilter"):
        return "ITEM_FILTER_SEM_EQUIVALENTE"
    aplica = camada.get("appliesTo")
    if isinstance(aplica, dict) and aplica.get("requiresInput"):
        return "REQUIRES_INPUT_SEM_EQUIVALENTE"
    if any(isinstance(b, dict) and "provider" in b for b in _ligacoes(camada)):
        return "PROVIDER_SEM_EQUIVALENTE"
    return None


def _ids(valor: Any) -> list[str] | None:
    if valor is None:
        return []
    return valor if isinstance(valor, list) and all(isinstance(i, str) for i in valor) else None


def _aplica(camada: dict[str, Any], consumer: str, objetivo: str) -> bool:
    """Condição de aplicação mal formada não amplia: a camada deixa de se aplicar."""
    aplica = camada.get("appliesTo")
    if aplica is None:
        return True
    if not isinstance(aplica, dict):
        return False
    objetivos, consumers = _ids(aplica.get("objectives")), _ids(aplica.get("consumers"))
    if objetivos is None or consumers is None:
        return False
    return (not objetivos or objetivo in objetivos) and (not consumers or consumer in consumers)


def _regra(regra: Any, camadas: dict[str, dict[str, Any]], onde: str, coletor: Coletor) -> dict[str, Any] | None:
    camada = regra.get("layer") if isinstance(regra, dict) else None
    if not isinstance(camada, str) or camada not in camadas:
        coletor.recusar("regra", camada, "CAMADA_DESCONHECIDA", onde)
        return None
    participacao, modo, obrigatoria = regra.get("participation", "auto"), regra.get("mode", "inline"), regra.get("required")
    valida = (
        isinstance(participacao, str) and participacao in _PARTICIPACAO
        and isinstance(modo, str) and modo in _MODOS
        and (obrigatoria is None or isinstance(obrigatoria, bool))
    )
    if not valida:
        coletor.recusar("regra", camada, "VALOR_DE_REGRA_DESCONHECIDO", onde)
        return None
    return {
        "camada": camada, "participacao": participacao, "modo": modo, "obrigatoria": obrigatoria is True,
        "prioridade": _numero(regra.get("priority")), "max_itens": _inteiro(regra.get("maxItems")),
        "max_tokens": _inteiro(regra.get("maxTokens")),
        "frescor": regra.get("currentness") if isinstance(regra.get("currentness"), dict) else None,
    }


def _arquivo(destino: str, conteudo: str, coletor: Coletor, onde: str) -> dict[str, Any] | None:
    if not conteudo.strip() or len(conteudo) > LIMITE_TEXTO:
        coletor.recusar("arquivo", destino, "TEXTO_VAZIO_OU_GRANDE_DEMAIS", onde)
        return None
    return {"destino": destino, "sha256": sha256_bytes(conteudo.encode("utf-8")), "conteudo": conteudo,
            "confianca": "terceiro"}


def _pares(
    consumers: dict[str, dict[str, Any]], objetivos: dict[str, dict[str, Any]],
    perfis: dict[str, dict[str, Any]], camadas: dict[str, dict[str, Any]], externas_ids: set[str],
    inline: dict[str, dict[str, Any]], coletor: Coletor,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    saida, arquivos = [], []
    total = 0
    for cid, consumer in consumers.items():
        vinculos = consumer.get("profiles") if isinstance(consumer.get("profiles"), dict) else {}
        padrao = consumer.get("defaultObjective")
        if isinstance(padrao, str) and padrao not in vinculos:
            vinculos = {**vinculos, padrao: consumer.get("defaultProfile")}
        render = consumer.get("render") if isinstance(consumer.get("render"), dict) else {}
        lista = []
        for oid, pid in vinculos.items():
            total += 1
            if total > LIMITES["pares"]:
                raise FormatoEstrangeiroInvalido("LIMITE_EXCEDIDO", "pares consumer/objetivo demais")
            onde = f"consumers.{cid}.{oid if id_valido(oid) else '<objetivo>'}"
            if oid not in objetivos or not isinstance(pid, str) or pid not in perfis:
                coletor.recusar("par", f"{cid}/{oid}", "OBJETIVO_OU_PERFIL_DESCONHECIDO")
                continue
            objetivo, perfil = objetivos[oid], perfis[pid]
            regras = perfil.get("rules") or []
            if not isinstance(regras, list) or len(regras) > LIMITES["rules"]:
                coletor.recusar("par", f"{cid}/{oid}", "REGRAS_INVALIDAS")
                continue
            preambulo = render.get("preamble") if isinstance(render.get("preamble"), str) else ""
            instrucao = objetivo.get("instructions") if isinstance(objetivo.get("instructions"), str) else ""
            if not (preambulo.strip() or instrucao.strip()):
                coletor.recusar("par", f"{cid}/{oid}", "SEM_INSTRUCOES")
                continue
            titulo = f"# {texto_curto(objetivo.get('name'), 120) or oid}"
            corpo = "\n\n".join(p.strip() for p in (titulo, preambulo, instrucao) if p.strip()) + "\n"
            instrucoes = _arquivo(f"context/{cid}/{oid}/00-instrucoes.md", corpo, coletor, onde)
            if instrucoes is None:
                continue
            camadas_do_par, externas_do_par, nao_mapeadas, do_par = [], [], [], [instrucoes]
            regras_ok = [r for i, raw in enumerate(regras) if (r := _regra(raw, camadas, f"{onde}.rules[{i}]", coletor))]
            # Exclusão vence: uma camada excluída em qualquer regra do perfil nunca é proposta.
            excluidas = [r["camada"] for r in regras_ok if r["participacao"] == "exclude"]
            vistas: set[str] = set()
            for regra in sorted(regras_ok, key=lambda r: -(r["prioridade"] or 0)):
                camada = camadas[regra["camada"]]
                if regra["camada"] in excluidas or not _aplica(camada, cid, oid):
                    continue
                if regra["camada"] in vistas:
                    coletor.recusar("regra", regra["camada"], "REGRA_DUPLICADA", onde)
                    continue
                vistas.add(regra["camada"])
                motivo = _camada_bloqueada(camada) or ("MODO_ON_DEMAND_SEM_EQUIVALENTE" if regra["modo"] == "on-demand" else None)
                if motivo:
                    nao_mapeadas.append({"camada": regra["camada"], "motivo": motivo})
                    coletor.perda(motivo.lower(), f"{onde}.{regra['camada']}", "reduz_contexto",
                                  "a camada não é proposta: sem o filtro ela ampliaria o acesso")
                    continue
                if regra["modo"] == "retrieve":
                    coletor.perda("modo_retrieve_vira_inline", f"{onde}.{regra['camada']}", "amplia_conteudo",
                                  "o resolvedor entrega todos os arquivos da pasta, sem ranking por relevância")
                if regra["frescor"]:
                    coletor.perda("frescor_sem_equivalente", f"{onde}.{regra['camada']}", "reduz_garantia",
                                  "conteúdo vencido seria entregue; não há validade de fonte")
                if regra["max_itens"] is not None or regra["max_tokens"] is not None:
                    coletor.perda("limite_da_camada_sem_equivalente", f"{onde}.{regra['camada']}")
                camadas_do_par.append({k: v for k, v in regra.items() if k != "frescor"})
                for binding in _ligacoes(camada):
                    fonte_id = binding.get("source") if isinstance(binding, dict) else None
                    if not isinstance(fonte_id, str):
                        coletor.recusar("ligacao", None, "LIGACAO_SEM_FONTE", onde)
                    elif fonte_id in inline:
                        ordem = len(do_par)
                        arquivo = _arquivo(
                            f"context/{cid}/{oid}/{ordem:02d}-{regra['camada']}--{fonte_id}.md",
                            f"# {inline[fonte_id]['titulo']}\n\n{inline[fonte_id]['conteudo'].strip()}\n", coletor, onde)
                        if arquivo:
                            do_par.append(arquivo)
                    elif fonte_id in externas_ids:
                        externas_do_par.append({"camada": regra["camada"], "fonte": fonte_id,
                                                "include": _globs(binding.get("include"), onde, coletor),
                                                "exclude": _globs(binding.get("exclude"), onde, coletor)})
                    else:
                        coletor.recusar("ligacao", fonte_id, "FONTE_DESCONHECIDA_OU_RECUSADA", onde)
            tetos = [t for t in (_teto(consumer), _teto(perfil)) if t]
            lista.append({
                "id": oid, "nome": texto_curto(objetivo.get("name"), 120), "perfil": pid,
                "orcamento_tokens": min(tetos) if tetos else None, "camadas": camadas_do_par,
                "camadas_excluidas": sorted(set(excluidas)), "camadas_nao_mapeadas": nao_mapeadas,
                "fontes_externas": externas_do_par,
                "arquivos": [a["destino"] for a in do_par],
            })
            arquivos.extend(do_par)
        if lista:
            saida.append({"id": cid, "nome": texto_curto(consumer.get("name"), 120),
                          "descricao": texto_curto(consumer.get("description"), 400),
                          "objetivo_padrao": padrao if isinstance(padrao, str) else None, "objetivos": lista})
            if render.get("style") not in (None, "sections") or render.get("includeProvenance") is not None:
                coletor.perda("renderizacao_sem_equivalente", f"consumers.{cid}.render")
        else:
            coletor.recusar("consumer", cid, "SEM_PAR_VALIDO")
    return saida, arquivos


def _localizadores(listas: list[Any], onde: str, coletor: Coletor) -> list[str]:
    saida = []
    for valor in listas:
        if valor is None:
            continue
        if not isinstance(valor, list) or len(valor) > LIMITES["globs"]:
            coletor.aviso(f"{onde}: lista inválida; ignorada")
            continue
        for item in valor:
            seguro = _caminho_relativo(item)
            if seguro is None or _GLOB.search(seguro):
                coletor.perda("localizador_com_glob_ou_inseguro", onde, "reduz_garantia",
                              "o teste de contexto casa por caminho literal")
            elif seguro not in saida:
                saida.append(seguro)
    return saida


def _testes(testes: list[Any], pares: set[tuple[str, str]], coletor: Coletor) -> list[dict[str, Any]]:
    saida, vistos = [], set()
    for bruto in testes:
        if not isinstance(bruto, dict) or not id_valido(bruto.get("id")):
            coletor.recusar("teste", bruto.get("id") if isinstance(bruto, dict) else None, "ID_FORA_DO_FORMATO_DO_MOTOR")
            continue
        tid, onde = bruto["id"], f"tests.{bruto['id']}"
        if tid in vistos:
            raise FormatoEstrangeiroInvalido("ESTRUTURA_INVALIDA", f"id duplicado em tests: {rotulo(tid)}")
        vistos.add(tid)
        consumer, objetivo = bruto.get("consumer"), bruto.get("objective")
        if not isinstance(consumer, str) or not isinstance(objetivo, str) or (consumer, objetivo) not in pares:
            coletor.recusar("teste", tid, "PAR_NAO_PROPOSTO")
            continue
        expect = bruto.get("expect") if isinstance(bruto.get("expect"), dict) else {}
        incluir = _localizadores([expect.get("includeItems"), bruto.get("must")], f"{onde}.includeItems", coletor)
        excluir = _localizadores([expect.get("excludeItems"), bruto.get("forbid")], f"{onde}.excludeItems", coletor)
        for chave in ("include", "exclude"):
            if expect.get(chave):
                coletor.perda("teste_por_camada_sem_equivalente", f"{onde}.expect.{chave}", "reduz_garantia",
                              "a asserção é por camada; o nosso teste é por caminho de arquivo")
        for chave in ("status", "maxTokens", "guardReview", "providers", "environment"):
            if chave in expect or chave in bruto:
                coletor.perda(f"teste_{chave}_sem_equivalente", onde, "reduz_garantia")
        if "at" in bruto:
            coletor.perda("teste_at_sem_equivalente", onde, "reduz_garantia", "o teste não fixa o instante")
        entrada = bruto.get("input") if isinstance(bruto.get("input"), dict) else {}
        if set(entrada) - {"message"}:
            coletor.perda("entrada_estruturada_sem_equivalente", onde, "reduz_garantia",
                          "só a mensagem vira 'entrada'; os demais campos (ex.: id do cliente) se perdem")
        mensagem = entrada.get("message") if isinstance(entrada.get("message"), str) else ""
        if len(mensagem) > 4000:
            coletor.recusar("teste", tid, "ENTRADA_GRANDE_DEMAIS")
            continue
        if not incluir and not excluir:
            coletor.recusar("teste", tid, "SEM_ASSERCAO_EXPRESSAVEL",
                            "um teste sem asserção por caminho passaria vazio")
            continue
        candidato = {"consumer": consumer, "objetivo": objetivo, "entrada": mensagem.strip(),
                     "deve_incluir": incluir, "nao_deve_incluir": excluir,
                     "obrigatorio": bruto.get("required") is True}
        try:
            TesteContexto.model_validate(candidato)
        except ValidationError:
            coletor.recusar("teste", tid, "TESTE_INVALIDO_NO_NOSSO_MODELO")
            continue
        saida.append({"id": tid, "arquivo": f"context/tests/{tid}.yaml", "teste": candidato,
                      "aviso": "o localizador casa por sufixo de caminho: só passa se o arquivo for copiado "
                               "com essa estrutura"})
    return saida


def propor_de_context_project(origem: Path | str, *, raiz: Path | str | None = None) -> dict[str, Any]:
    """Proposta a partir de um ``context-project.json`` (arquivo ou pasta que o contém).

    Com ``raiz``, grava a proposta em ``.langchain-seif/propostas/`` e informa o caminho em
    ``arquivo``; a origem nunca é alterada e nada mais é escrito.
    """
    arquivo = _localizar(origem)
    bruto = ler_arquivo_regular(arquivo, LIMITE_DOCUMENTO)
    doc = carregar_json(bruto, NOME_ARQUIVO)
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise FormatoEstrangeiroInvalido("FORMATO_DESCONHECIDO", f"esperado schema {SCHEMA}")
    coletor = Coletor()
    varrer_documento(doc, coletor)
    try:
        return _propor(doc, bruto, arquivo, coletor, raiz)
    except (TypeError, AttributeError, KeyError, ValueError, RecursionError) as exc:
        if isinstance(exc, FormatoEstrangeiroInvalido):
            raise
        raise FormatoEstrangeiroInvalido("ESTRUTURA_INVALIDA", f"formato inesperado: {type(exc).__name__}") from exc


def _propor(
    doc: dict[str, Any], bruto: bytes, arquivo: Path, coletor: Coletor, raiz: Path | str | None,
) -> dict[str, Any]:
    fontes_idx = _indexar(_lista(doc, "sources"), "fonte", coletor)
    camadas = _indexar(_lista(doc, "layers"), "camada", coletor)
    objetivos = _indexar(_lista(doc, "objectives"), "objetivo", coletor)
    perfis = _indexar(_lista(doc, "profiles"), "perfil", coletor)
    consumers = _indexar(_lista(doc, "consumers"), "consumer", coletor, consumer=True)
    inline, externas = _fontes(fontes_idx, coletor)
    pares_propostos, arquivos = _pares(
        consumers, objetivos, perfis, camadas, {e["id"] for e in externas}, inline, coletor)
    pares = {(c["id"], o["id"]) for c in pares_propostos for o in c["objetivos"]}
    testes = _testes(_lista(doc, "tests"), pares, coletor)
    for chave in ("environments", "providers", "gapDispositions"):
        if doc.get(chave):
            coletor.perda(f"{chave}_sem_equivalente", chave)
    projeto_id = doc.get("projectId")
    origem_info = {
        "formato": SCHEMA, "nome": texto_curto(doc.get("name"), 100),
        "projeto_id": projeto_id if isinstance(projeto_id, str) and _ID_PROJETO.fullmatch(projeto_id) else None,
        "digest": sha256_bytes(bruto), "arquivo": arquivo.name,
    }
    proposta = montar_proposta(
        origem=origem_info, coletor=coletor,
        conteudo={"consumers": pares_propostos, "arquivos_sugeridos": arquivos, "fontes_externas": externas,
                  "testes": testes},
        proximo_passo=(
            "Revisar perdas e recusados; criar os consumers e objetivos; copiar os arquivos sugeridos "
            "para context/ e as fontes externas à mão; cadastrar os testes; registrar o aceite do operador."
        ),
    )
    if raiz is not None:
        base = Path(raiz).resolve()
        proposta["conflitos_de_destino"] = destinos_existentes(proposta, base)
        proposta["arquivo"] = gravar_proposta(base, proposta, "context-project", origem_info["nome"] or arquivo.parent.name)
    return proposta
