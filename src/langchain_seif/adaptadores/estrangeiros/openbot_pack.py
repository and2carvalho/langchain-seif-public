"""Importador do pacote ``seif.openbot-pack.v1`` (workstation ↔ OpenBot), só proposta.

Lê o pacote como pasta, ZIP ou JSON (``{"format", "files"}``, como o motor de origem o devolve)
e propõe, por agente do **manifesto** (``openbot-pack.json``): o arquivo de instruções
(``agents/<id>/AGENT.md``) como contexto do consumer, as capacidades e áreas apenas como
rótulos declarados, e os fluxos e rotinas apenas como descrição.

Decisões de segurança:

- O manifesto é a única autoridade sobre quais agentes existem; pasta de agente fora dele não
  vira nada. ``folder`` precisa ser exatamente ``agents/<id>``.
- ``abilities`` não concede tool nem liberação. Rotinas entram **desabilitadas**.
- O conhecimento de ``shared/`` não vai para nenhum consumer (o pacote não diz quem lê o quê);
  ``_comum`` não é usado, para não quebrar o isolamento entre papéis.
- Só o pacote do nosso formato: a exportação simples do OpenBot (formato não documentado) é recusada.
- Limites do formato: 200 arquivos, 10 MiB no total, 1 MiB por arquivo; caminho inseguro,
  link simbólico, entrada cifrada ou duplicada (também por caixa) recusam o pacote inteiro.
"""

from __future__ import annotations

import os
import re
import stat
import unicodedata
import zipfile
import zlib
from pathlib import Path
from typing import Any

from langchain_seif.adaptadores.estrangeiros.comum import (
    LIMITE_TEXTO,
    Coletor,
    FormatoEstrangeiroInvalido,
    carregar_json,
    consumer_valido,
    destinos_existentes,
    digest_conjunto,
    exigir_origem_sem_link,
    gravar_proposta,
    id_valido,
    ler_arquivo_regular,
    montar_proposta,
    rotulo,
    sha256_bytes,
    texto_curto,
    varrer_documento,
    verificar_texto,
)
from langchain_seif.contexto import secoes_markdown

FORMATO = "seif.openbot-pack.v1"
MANIFESTO = "openbot-pack.json"
OBJETIVO = "trabalho"
MAX_ARQUIVOS = 200
MAX_TOTAL = 10 * 1024 * 1024
MAX_ARQUIVO = 1024 * 1024
MAX_PACOTE = MAX_TOTAL + 2 * 1024 * 1024
MAX_PROFUNDIDADE = 8
MAX_ENTRADAS = 1000
LIMITES = {"agents": 100, "flows": 200, "routines": 200, "abilities": 50, "areas": 100}
_SEGMENTO = re.compile(r"\w[\w. -]*")
_UNIDADE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}")
_ROTULO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/ -]{0,99}")
_HORA = re.compile(r"(?:[01]?\d|2[0-3]):[0-5]\d")
_ID_PROJETO = re.compile(r"cp-[a-z0-9-]{1,60}")
_DATA = re.compile(r"\d{4}-\d{2}-\d{2}T[\d:.]{5,16}Z")
_DIAS = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
_ACESSOS = {"always in hand": "sempre", "in hand when relevant": "quando_relevante",
            "opened on demand": "sob_demanda"}
_COMPARTILHADO = re.compile(r"shared/(?:knowledge|policies)/.+\.md")


# --------------------------------------------------------------------------- leitura


def _oculto(chave: str) -> bool:
    return any(p.startswith(".") or p == "__MACOSX" for p in chave.split("/"))


def _validar_caminho(chave: Any) -> None:
    if (not isinstance(chave, str) or not chave or len(chave) > 200 or "\0" in chave or "\\" in chave
            or chave.startswith("/") or re.match(r"[A-Za-z]:", chave)):
        raise FormatoEstrangeiroInvalido("CAMINHO_INSEGURO", f"caminho recusado: {rotulo(chave)}")
    partes = chave.split("/")
    if len(partes) > MAX_PROFUNDIDADE or any(p in {"", ".", ".."} for p in partes):
        raise FormatoEstrangeiroInvalido("CAMINHO_INSEGURO", f"caminho recusado: {rotulo(chave)}")
    if not _oculto(chave) and not all(_SEGMENTO.fullmatch(p) for p in partes):
        raise FormatoEstrangeiroInvalido("CAMINHO_INSEGURO", f"caminho recusado: {rotulo(chave)}")


class _Acumulador:
    """Aplica os limites do pacote enquanto os arquivos entram."""

    def __init__(self) -> None:
        self.arquivos: dict[str, bytes] = {}
        self.ocultos: list[str] = []
        self.total = 0
        self._equivalentes: set[str] = set()

    def adicionar(self, chave: Any, tamanho_declarado: int | None = None) -> bool:
        """``True`` se o conteúdo deve ser lido; ``False`` para oculto (não é lido)."""
        _validar_caminho(chave)
        equivalente = unicodedata.normalize("NFC", chave).casefold()
        if equivalente in self._equivalentes:
            raise FormatoEstrangeiroInvalido("CAMINHO_INSEGURO", f"caminhos equivalentes: {rotulo(chave)}")
        self._equivalentes.add(equivalente)
        if len(self._equivalentes) > MAX_ARQUIVOS:
            raise FormatoEstrangeiroInvalido("LIMITE_EXCEDIDO", f"mais de {MAX_ARQUIVOS} arquivos")
        if _oculto(chave):
            self.ocultos.append(chave)
            return False
        if tamanho_declarado is not None:
            self._somar(tamanho_declarado)
        return True

    def _somar(self, tamanho: int) -> None:
        if tamanho > MAX_ARQUIVO:
            raise FormatoEstrangeiroInvalido("LIMITE_EXCEDIDO", "arquivo acima de 1 MiB")
        self.total += tamanho
        if self.total > MAX_TOTAL:
            raise FormatoEstrangeiroInvalido("LIMITE_EXCEDIDO", "pacote acima de 10 MiB")

    def guardar(self, chave: str, dados: bytes, *, ja_contado: bool = False) -> None:
        if not ja_contado:
            self._somar(len(dados))
        self.arquivos[chave] = dados


def _ler_pasta(origem: Path, acc: _Acumulador) -> None:
    def interromper(exc: OSError) -> None:
        raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", "pasta ilegível") from exc

    entradas = 0
    for pasta, diretorios, nomes, descritor in os.fwalk(origem, onerror=interromper):
        relativa = Path(pasta).relative_to(origem)
        entradas += len(diretorios) + len(nomes)
        if len(relativa.parts) >= MAX_PROFUNDIDADE or entradas > MAX_ENTRADAS:
            raise FormatoEstrangeiroInvalido("LIMITE_EXCEDIDO", "pasta profunda ou grande demais")
        for nome in (*diretorios, *nomes):
            modo = os.stat(nome, dir_fd=descritor, follow_symlinks=False).st_mode
            if stat.S_ISLNK(modo):
                raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", "link simbólico no pacote")
            if not (stat.S_ISREG(modo) or stat.S_ISDIR(modo)):
                raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", "arquivo especial no pacote")
        for oculto in (d for d in diretorios if d.startswith(".") or d == "__MACOSX"):
            acc.adicionar((relativa / oculto).as_posix())
        diretorios[:] = [d for d in diretorios if not d.startswith(".") and d != "__MACOSX"]
        for nome in nomes:
            chave = (relativa / nome).as_posix()
            if acc.adicionar(chave):
                acc.guardar(chave, ler_arquivo_regular(nome, MAX_ARQUIVO, diretorio=descritor))


def _ler_zip(arquivo: Path, acc: _Acumulador) -> None:
    if arquivo.stat().st_size > MAX_PACOTE:
        raise FormatoEstrangeiroInvalido("LIMITE_EXCEDIDO", "ZIP grande demais")
    try:
        with zipfile.ZipFile(arquivo) as pacote:
            entradas = pacote.infolist()
            if len(entradas) > MAX_ENTRADAS:
                raise FormatoEstrangeiroInvalido("LIMITE_EXCEDIDO", "entradas demais no ZIP")
            for entrada in entradas:
                if entrada.is_dir():
                    continue
                tipo = stat.S_IFMT(entrada.external_attr >> 16)
                if tipo not in {0, stat.S_IFREG}:
                    raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", "link ou arquivo especial no ZIP")
                if entrada.flag_bits & 0x1:
                    raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", "entrada cifrada no ZIP")
                if not acc.adicionar(entrada.filename, entrada.file_size):
                    continue
                with pacote.open(entrada) as fluxo:
                    dados = fluxo.read(MAX_ARQUIVO + 1)
                if len(dados) != entrada.file_size:
                    raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", "tamanho do ZIP diverge do declarado")
                acc.guardar(entrada.filename, dados, ja_contado=True)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError) as exc:
        raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", "ZIP corrompido ou não suportado") from exc


def _ler_json(arquivo: Path, acc: _Acumulador) -> None:
    documento = carregar_json(ler_arquivo_regular(arquivo, MAX_PACOTE), arquivo.name)
    if isinstance(documento, dict) and isinstance(documento.get("pack"), dict):
        documento = documento["pack"]
    arquivos = documento.get("files") if isinstance(documento, dict) else None
    if not isinstance(arquivos, dict):
        raise FormatoEstrangeiroInvalido("FORMATO_DESCONHECIDO", "JSON sem 'files'")
    for chave, texto in arquivos.items():
        if not isinstance(texto, str):
            raise FormatoEstrangeiroInvalido("ESTRUTURA_INVALIDA", f"conteúdo não textual: {rotulo(chave)}")
        try:
            dados = texto.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise FormatoEstrangeiroInvalido("TEXTO_INVALIDO", f"surrogate solto em {rotulo(chave)}") from exc
        if acc.adicionar(chave, len(dados)):
            acc.guardar(chave, dados, ja_contado=True)


def _comeca_como_zip(caminho: Path) -> bool:
    with caminho.open("rb") as arquivo:
        return arquivo.read(2) == b"PK"


def _carregar(origem: Path | str) -> tuple[dict[str, bytes], list[str], str]:
    caminho = exigir_origem_sem_link(origem)
    acc = _Acumulador()
    if caminho.is_dir():
        forma = "pasta"
        _ler_pasta(caminho, acc)
    elif caminho.is_file() and (zipfile.is_zipfile(caminho) or _comeca_como_zip(caminho)):
        forma = "zip"
        _ler_zip(caminho, acc)
    elif caminho.is_file():
        forma = "json"
        _ler_json(caminho, acc)
    else:
        raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", "origem não é pasta nem arquivo")
    return acc.arquivos, acc.ocultos, forma


# --------------------------------------------------------------------------- análise


def _texto(arquivos: dict[str, bytes], chave: str, coletor: Coletor, *, obrigatorio: bool = True) -> str | None:
    dados = arquivos.get(chave)
    if dados is None:
        return None
    try:
        return dados.decode("utf-8")
    except UnicodeDecodeError as exc:
        if obrigatorio:
            raise FormatoEstrangeiroInvalido("TEXTO_INVALIDO", f"{chave} não é UTF-8") from exc
        coletor.fora_do_formato("arquivo", chave, "binario_ou_nao_utf8")
        return None


def _lista(manifesto: dict[str, Any], chave: str) -> list[Any]:
    valor = manifesto.get(chave)
    if valor is None:
        return []
    if not isinstance(valor, list):
        raise FormatoEstrangeiroInvalido("ESTRUTURA_INVALIDA", f"'{chave}' deve ser uma lista")
    if len(valor) > LIMITES[chave]:
        raise FormatoEstrangeiroInvalido("LIMITE_EXCEDIDO", f"'{chave}' tem mais de {LIMITES[chave]} itens")
    return valor


def _rotulos(valor: Any, limite: int, onde: str, coletor: Coletor) -> list[str]:
    if valor is None:
        return []
    if not isinstance(valor, list) or len(valor) > limite:
        coletor.aviso(f"{onde}: lista inválida ou grande demais; ignorada")
        return []
    saida = []
    for item in valor:
        if isinstance(item, str) and _ROTULO.fullmatch(item):
            saida.append(item)
        else:
            coletor.perda("rotulo_invalido_descartado", onde, "informativa")
    return saida


def _areas(valor: Any, onde: str, coletor: Coletor) -> list[dict[str, Any]]:
    if valor is None:
        return []
    if not isinstance(valor, list) or len(valor) > LIMITES["areas"]:
        coletor.aviso(f"{onde}: lista de áreas inválida ou grande demais; ignorada")
        return []
    saida = []
    for item in valor:
        if not isinstance(item, dict) or not id_valido(item.get("id")):
            coletor.perda("area_com_id_invalido_descartada", onde)
            continue
        acesso = item.get("access")
        saida.append({"id": item["id"], "nome": texto_curto(item.get("name"), 120),
                      "acesso": _ACESSOS.get(acesso) if isinstance(acesso, str) else None,
                      "tipo": texto_curto(item.get("kind"), 40)})
    return saida


def _agente(
    bruto: Any, arquivos: dict[str, bytes], vistos: set[str], coletor: Coletor,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    identificador = bruto.get("id") if isinstance(bruto, dict) else None
    if not isinstance(bruto, dict) or not consumer_valido(identificador):
        coletor.recusar("agente", identificador, "ID_FORA_DO_FORMATO_DO_MOTOR")
        return None
    if identificador in vistos:
        raise FormatoEstrangeiroInvalido("ESTRUTURA_INVALIDA", f"agente duplicado: {rotulo(identificador)}")
    vistos.add(identificador)
    pasta = f"agents/{identificador}"
    if bruto.get("folder") != pasta:
        coletor.recusar("agente", identificador, "PASTA_FORA_DE_AGENTS", "folder deve ser exatamente agents/<id>")
        return None
    instrucoes = _texto(arquivos, f"{pasta}/AGENT.md", coletor)
    if instrucoes is None or not instrucoes.strip():
        coletor.recusar("agente", identificador, "SEM_INSTRUCOES")
        return None
    if len(instrucoes) > LIMITE_TEXTO:
        coletor.recusar("agente", identificador, "TEXTO_GRANDE_DEMAIS")
        return None
    contexto: dict[str, Any] = {}
    bruto_ctx = _texto(arquivos, f"{pasta}/context.json", coletor)
    if bruto_ctx is not None:
        contexto = carregar_json(bruto_ctx, f"{pasta}/context.json")
        if not isinstance(contexto, dict) or contexto.get("member") != identificador:
            coletor.recusar("agente", identificador, "CONTEXTO_DE_OUTRO_MEMBRO")
            return None
    coletor.sinalizar(f"{pasta}/AGENT.md", verificar_texto(instrucoes, f"{pasta}/AGENT.md"))
    externo = bruto.get("openbotAgent") or contexto.get("openbotAgent")
    if externo is not None and not (isinstance(externo, str) and _UNIDADE.fullmatch(externo)):
        coletor.aviso(f"{identificador}: referência openbotAgent inválida; descartada")
        externo = None
    destino = f"context/{identificador}/{OBJETIVO}/00-instrucoes.md"
    consumer = {
        "id": identificador, "nome": texto_curto(bruto.get("title"), 80), "papel": texto_curto(bruto.get("role"), 240),
        "referencia_externa": {"openbot_agent": externo},
        # Rótulos declarados pela origem: não concedem tool, liberação nem autoridade alguma.
        "capacidades_declaradas": [
            {"rotulo": r, "concede": False}
            for r in _rotulos(contexto.get("abilities"), LIMITES["abilities"], f"{pasta}/context.json:abilities", coletor)
        ],
        "areas_declaradas": _areas(contexto.get("areas"), f"{pasta}/context.json:areas", coletor),
        "objetivos": [{"id": OBJETIVO, "arquivos": [destino]}],
    }
    arquivo = {"destino": destino, "sha256": sha256_bytes(instrucoes.encode("utf-8")), "conteudo": instrucoes,
               "confianca": "terceiro"}
    return consumer, arquivo


def _tem_ciclo(arestas: list[tuple[str, str]]) -> bool:
    vizinhos: dict[str, list[str]] = {}
    for origem, destino in arestas:
        vizinhos.setdefault(origem, []).append(destino)
    estado: dict[str, int] = {}
    for inicio in vizinhos:
        pilha = [(inicio, iter(vizinhos.get(inicio, [])))]
        while pilha:
            no, filhos = pilha[-1]
            estado.setdefault(no, 1)
            for filho in filhos:
                if estado.get(filho) == 1:
                    return True
                if filho not in estado:
                    pilha.append((filho, iter(vizinhos.get(filho, []))))
                    break
            else:
                estado[no] = 2
                pilha.pop()
    return False


def _fluxos(manifesto: dict[str, Any], membros: set[str], coletor: Coletor) -> list[dict[str, Any]]:
    saida, arestas = [], []
    for bruto in _lista(manifesto, "flows"):
        origem, destino = (bruto.get("from"), bruto.get("to")) if isinstance(bruto, dict) else (None, None)
        resumo = texto_curto(bruto.get("brief"), 2001) if isinstance(bruto, dict) else ""
        if not (isinstance(origem, str) and isinstance(destino, str) and origem in membros and destino in membros):
            coletor.recusar("fluxo", f"{origem}->{destino}", "MEMBRO_DESCONHECIDO")
        elif origem == destino or len(resumo) > 2000:
            coletor.recusar("fluxo", f"{origem}->{destino}", "AUTORREFERENCIA_OU_TEXTO_GRANDE_DEMAIS")
        else:
            saida.append({"de": origem, "para": destino, "cada": "item" if bruto.get("each") == "item" else "resultado",
                          "resumo": resumo})
            arestas.append((origem, destino))
    if _tem_ciclo(arestas):
        coletor.aviso("os fluxos descritos formam um ciclo; nada foi criado, mas revise antes de recriá-los")
    if saida:
        coletor.perda("fluxo_so_descritivo", "flows", "informativa",
                      "o nosso fluxo (fluxos/*.yaml) exige capacidade por passo; nenhum foi inventado")
    return saida


def _rotinas(manifesto: dict[str, Any], membros: set[str], coletor: Coletor) -> list[dict[str, Any]]:
    saida = []
    for posicao, bruto in enumerate(_lista(manifesto, "routines"), 1):
        membro = bruto.get("member") if isinstance(bruto, dict) else None
        resumo = texto_curto(bruto.get("brief"), 2001) if isinstance(bruto, dict) else ""
        if not (isinstance(membro, str) and membro in membros) or len(resumo) > 2000:
            coletor.recusar("rotina", membro, "MEMBRO_DESCONHECIDO_OU_TEXTO_GRANDE_DEMAIS")
            continue
        hora, dias = bruto.get("at"), bruto.get("days")
        saida.append({
            "id": f"rotina-{posicao}", "nome": texto_curto(bruto.get("name"), 80), "membro": membro,
            "hora": hora if isinstance(hora, str) and _HORA.fullmatch(hora) else None,
            "dias": [d for d in dias if isinstance(d, str) and d in _DIAS] if isinstance(dias, list) else [],
            "resumo": resumo, "habilitada_na_origem": bruto.get("enabled") is not False, "habilitada": False,
        })
    if saida:
        coletor.perda("rotina_nunca_habilitada", "routines", "reduz_contexto",
                      "agendar trabalho é efeito: a rotina fica descrita e desabilitada até o operador decidir")
    return saida


def _compartilhado(arquivos: dict[str, bytes], coletor: Coletor) -> list[dict[str, Any]]:
    saida = []
    for chave in sorted(arquivos):
        if not _COMPARTILHADO.fullmatch(chave):
            continue
        texto = _texto(arquivos, chave, coletor, obrigatorio=False)
        if texto is None:
            continue
        saida.append({"caminho": chave, "sha256": sha256_bytes(arquivos[chave]), "tamanho": len(arquivos[chave]),
                      "secoes": secoes_markdown(texto)[:50], "trecho": texto[:500],
                      "destino_sugerido": None, "estado": "nao_importado",
                      "acao": "decidir qual consumer lê este arquivo e copiá-lo à mão"})
    if saida:
        coletor.perda("conhecimento_sem_dono", "shared", "reduz_contexto",
                      "o pacote não diz quais arquivos cada área contém; nenhum vai para _comum (isolamento)")
    return saida


def _classificar_restante(arquivos: dict[str, bytes], agentes: set[str], listados: set[str], coletor: Coletor) -> None:
    for chave in sorted(arquivos):
        partes = chave.split("/")
        if chave in {MANIFESTO, "README.md"} or _COMPARTILHADO.fullmatch(chave):
            continue
        if partes[0] == "agents" and len(partes) >= 2:
            if partes[1] not in listados:
                motivo = "agente_fora_do_manifesto"
            elif partes[1] not in agentes:
                motivo = "agente_recusado"
            elif len(partes) == 3 and partes[2] in {"AGENT.md", "context.json"}:
                continue
            else:
                motivo = "arquivo_extra_do_agente"
        else:
            motivo = "fora_do_formato_do_pacote"
        coletor.fora_do_formato("arquivo", chave, motivo)


def propor_de_openbot_pack(origem: Path | str, *, raiz: Path | str | None = None) -> dict[str, Any]:
    """Proposta a partir de um pacote ``seif.openbot-pack.v1`` (pasta, ZIP ou JSON).

    Com ``raiz``, grava a proposta em ``.langchain-seif/propostas/`` e informa o caminho em
    ``arquivo``; a origem nunca é alterada e nada mais é escrito.
    """
    arquivos, ocultos, forma = _carregar(origem)
    coletor = Coletor()
    for chave in ocultos:
        coletor.fora_do_formato("arquivo", chave, "oculto_nao_lido")
    for chave in sorted(arquivos):
        texto = _texto(arquivos, chave, coletor, obrigatorio=chave == MANIFESTO)
        if texto is None:
            continue
        coletor.sinalizar(chave, verificar_texto(texto, chave))
        if chave.endswith(".json"):
            try:
                varrer_documento(carregar_json(texto, chave), coletor, f"${chave}")
            except FormatoEstrangeiroInvalido as exc:
                if exc.codigo != "ESTRUTURA_INVALIDA" or chave == MANIFESTO or chave.endswith("/context.json"):
                    raise
                coletor.fora_do_formato("arquivo", chave, "json_invalido")
    if MANIFESTO not in arquivos:
        raise FormatoEstrangeiroInvalido(
            "FORMATO_DESCONHECIDO",
            f"{MANIFESTO} ausente: só o pacote {FORMATO} é aceito (a exportação simples do OpenBot não é documentada)")
    manifesto = carregar_json(arquivos[MANIFESTO], MANIFESTO)
    if not isinstance(manifesto, dict) or manifesto.get("format") != FORMATO:
        raise FormatoEstrangeiroInvalido("FORMATO_DESCONHECIDO", f"esperado format {FORMATO}")
    try:
        return _propor(manifesto, arquivos, forma, coletor, raiz)
    except FormatoEstrangeiroInvalido:
        raise
    except (TypeError, AttributeError, KeyError, ValueError, RecursionError) as exc:
        raise FormatoEstrangeiroInvalido("ESTRUTURA_INVALIDA", f"formato inesperado: {type(exc).__name__}") from exc


def _propor(
    manifesto: dict[str, Any], arquivos: dict[str, bytes], forma: str, coletor: Coletor, raiz: Path | str | None,
) -> dict[str, Any]:
    vistos: set[str] = set()
    consumers, sugeridos = [], []
    for bruto in _lista(manifesto, "agents"):
        achado = _agente(bruto, arquivos, vistos, coletor)
        if achado:
            consumers.append(achado[0])
            sugeridos.append(achado[1])
    if not consumers:
        raise FormatoEstrangeiroInvalido("PACOTE_SEM_AGENTES", "nenhum agente do manifesto pôde ser proposto")
    membros = {c["id"] for c in consumers}
    _classificar_restante(arquivos, membros, vistos, coletor)
    equipe = manifesto.get("team") if isinstance(manifesto.get("team"), dict) else {}
    projeto = manifesto.get("project") if isinstance(manifesto.get("project"), dict) else {}
    lider = equipe.get("lead")
    nome = texto_curto(equipe.get("name"), 80) or texto_curto(projeto.get("name"), 100)
    projeto_id = projeto.get("id")
    exportado = manifesto.get("exportedAt")
    origem_info = {
        "formato": FORMATO, "nome": nome, "forma": forma, "arquivos": len(arquivos),
        "projeto_id": projeto_id if isinstance(projeto_id, str) and _ID_PROJETO.fullmatch(projeto_id) else None,
        "exportado_em": exportado if isinstance(exportado, str) and _DATA.fullmatch(exportado) else None,
        "digest": digest_conjunto(arquivos),
    }
    proposta = montar_proposta(
        origem=origem_info, coletor=coletor,
        conteudo={
            "equipe": {"nome": nome, "lider": lider if isinstance(lider, str) and lider in membros else None},
            "consumers": consumers, "arquivos_sugeridos": sugeridos,
            "conhecimento_compartilhado": _compartilhado(arquivos, coletor),
            "fluxos_descritos": _fluxos(manifesto, membros, coletor),
            "rotinas_descritas": _rotinas(manifesto, membros, coletor),
        },
        proximo_passo=(
            "Revisar sinais, recusados e perdas; criar os consumers; copiar as instruções sugeridas para "
            "context/; decidir quem lê o conhecimento compartilhado; registrar o aceite do operador."
        ),
    )
    if raiz is not None:
        base = Path(raiz).resolve()
        proposta["conflitos_de_destino"] = destinos_existentes(proposta, base)
        proposta["arquivo"] = gravar_proposta(base, proposta, "openbot-pack", nome or "pacote")
    return proposta

