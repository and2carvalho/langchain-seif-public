"""Pacote de equipe ``.seif-equipe.json`` (S9b): exportação e importação em ida e volta.

O pacote leva a **composição** (agentes, objetivos, tools com contrato e efeito, relações,
invariantes, perfis, ligações e o texto dos fluxos), nunca a decisão do operador: a
liberação, a classificação e o estado das fontes **não viajam**. Na importação, uma tool
que já existe com o mesmo contrato é reaproveitada (com a liberação local); as demais são
de terceiros e nascem no mais restritivo: quarentena, sem classificação, ``write`` com
aprovação humana, uma chamada e registro de intenção, até o operador reclassificar.
Fluxos entram como pendência de aceite.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.ancoragem import analisar_perfis
from langchain_seif.auditoria import AuditoriaArquivo
from langchain_seif.contexto import ID_MOTOR
from langchain_seif.fluxo import ID_RE, achatar, caminho_fluxo, carregar_fluxo, ids_envolvidos
from langchain_seif.models import (
    AgenteClasse,
    Categoria,
    Comando,
    Equipe,
    Fonte,
    Invariante,
    LigacaoCapacidade,
    Objetivo,
    ObjetivoComando,
    PerfilPapel,
    Relacao,
    equipe_comando,
    equipe_invariante,
)
from langchain_seif.release_conteudo import CAMPOS_COMANDO, CAMPOS_FONTE, serializar_equipe

FORMATO = "seif-equipe"
VERSAO = 1
DECISOES_LOCAIS_COMANDO = ("liberacao", "efeito_classificado", "obsoleto")
DECISOES_LOCAIS_FONTE = ("estado",)
MAIS_RESTRITIVO = {
    "efeito": "write", "aprovacao": "humana", "max_chamadas": 1, "max_chamadas_thread": None,
    "retry_max": 0, "idempotencia": "registro",
}


class PacoteInvalido(ValueError):
    pass


def exportar_pacote(sessao: Session, raiz: Path, equipe_id: int) -> dict[str, Any]:
    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise LookupError(f"Equipe id={equipe_id} inexistente")
    comandos: dict[int, Comando] = {}
    fluxos: set[str] = set()
    for agente in equipe.agentes:
        for objetivo in agente.objetivos:
            for regra in objetivo.comandos_regras:
                comandos[regra.comando.id] = regra.comando
            if objetivo.perfil_papel is not None and objetivo.perfil_papel.fluxo_id:
                fluxos.add(objetivo.perfil_papel.fluxo_id)
        comandos.update({c.id: c for c in analisar_perfis(sessao, agente, raiz, None)[1]})
    capacidades: set[str] = set()
    textos: dict[str, str] = {}
    for fluxo_id in sorted(fluxos):
        for identificador in ids_envolvidos(raiz, fluxo_id):
            textos[identificador] = caminho_fluxo(raiz, identificador).read_text(encoding="utf-8")
        # O texto basta (sem exigir aceite): o pacote é revisado de novo no destino.
        achatado = achatar(carregar_fluxo(raiz, fluxo_id), lambda i: carregar_fluxo(raiz, i))
        capacidades |= {p.capacidade for p in achatado.passos if p.capacidade}
    ligacoes = [lig for lig in sessao.scalars(select(LigacaoCapacidade)) if lig.capacidade in capacidades]
    comandos.update({lig.comando.id: lig.comando for lig in ligacoes})
    documento = serializar_equipe(sessao, equipe, sorted(comandos.values(), key=lambda c: c.id), ligacoes)
    for comando in documento["comandos"]:
        for campo in DECISOES_LOCAIS_COMANDO:
            comando.pop(campo, None)
    for fonte in documento["fontes"]:
        for campo in DECISOES_LOCAIS_FONTE:
            fonte.pop(campo, None)
    return {"formato": FORMATO, "versao": VERSAO, "equipe": documento, "fluxos": dict(sorted(textos.items()))}


def _sha(texto: str) -> str:
    return "sha256:" + hashlib.sha256(texto.encode("utf-8")).hexdigest()


def importar_pacote(
    sessao: Session, raiz: Path, pacote: dict[str, Any], *, nome: str | None = None
) -> dict[str, Any]:
    if pacote.get("formato") != FORMATO or pacote.get("versao") != VERSAO:
        raise PacoteInvalido("Pacote de formato ou versão desconhecidos")
    documento = pacote["equipe"]
    for agente in documento.get("agentes", []):
        ids = [agente.get("consumer_id")]
        for objetivo in agente["objetivos"]:
            ids.extend([objetivo["nome"], objetivo.get("perfil_contexto")])
        if any(i is not None and (not isinstance(i, str) or not ID_MOTOR.fullmatch(i)) for i in ids):
            raise PacoteInvalido("Consumer ou objetivo fora do formato do motor")
    nome_equipe = nome or documento["equipe"]["nome"]
    if sessao.scalar(select(Equipe).where(Equipe.nome == nome_equipe)) is not None:
        raise PacoteInvalido(f"Já existe uma equipe chamada '{nome_equipe}'")
    for fluxo_id, texto in pacote.get("fluxos", {}).items():
        if not ID_RE.match(fluxo_id):
            raise PacoteInvalido(f"id de fluxo inválido: {fluxo_id!r}")
        destino = caminho_fluxo(raiz, fluxo_id)
        if destino.exists() and destino.read_text(encoding="utf-8") != texto:
            raise PacoteInvalido(f"O fluxo '{fluxo_id}' já existe com outro conteúdo")

    fontes: dict[str, Fonte] = {}
    for dado in documento.get("fontes", []):
        existente = sessao.scalar(select(Fonte).where(Fonte.nome == dado["nome"]))
        if existente is None:
            existente = Fonte(**{c: dado[c] for c in CAMPOS_FONTE if c in dado}, estado="quarentena")
            sessao.add(existente)
        fontes[dado["nome"]] = existente
    sessao.flush()
    comandos: dict[str, Comando] = {}
    novas, existentes = [], []
    for dado in documento.get("comandos", []):
        nome_tool = dado["nome_tool"] or dado["nome"]
        atual = sessao.scalar(select(Comando).where(Comando.nome_tool == nome_tool))
        if atual is not None:
            if atual.contrato_digest != dado["contrato_digest"] or atual.efeito != dado["efeito"]:
                raise PacoteInvalido(f"A tool '{nome_tool}' existe aqui com outro contrato ou efeito")
            comandos[nome_tool] = atual
            existentes.append(nome_tool)
            continue
        categoria = sessao.scalar(select(Categoria).where(
            Categoria.nome == dado["categoria"][0], Categoria.super_grupo == dado["categoria"][1]
        ))
        if categoria is None:
            categoria = Categoria(nome=dado["categoria"][0], super_grupo=dado["categoria"][1])
            sessao.add(categoria)
            sessao.flush()
        campos = {c: dado[c] for c in CAMPOS_COMANDO if c in dado and c not in DECISOES_LOCAIS_COMANDO}
        campos.update(MAIS_RESTRITIVO)  # o efeito do pacote é só uma proposta
        comando = Comando(
            **campos, liberacao="quarentena", efeito_classificado=False, obsoleto=False,
            categoria_id=categoria.id, fonte_id=fontes[dado["fonte"]].id if dado.get("fonte") else None,
        )
        sessao.add(comando)
        comandos[nome_tool] = comando
        novas.append(nome_tool)
    info = documento["equipe"]
    equipe = Equipe(nome=nome_equipe, descricao=info.get("descricao", ""),
                    adaptadores=info.get("adaptadores") or {}, vocabulario=info.get("vocabulario") or {})
    sessao.add(equipe)
    sessao.flush()
    for comando in comandos.values():
        sessao.execute(equipe_comando.insert().values(equipe_id=equipe.id, comando_id=comando.id))
    for rel in documento.get("relacoes", []):
        o, d = comandos[rel["origem"]], comandos[rel["destino"]]
        if sessao.scalar(select(Relacao).where(
            Relacao.origem_id == o.id, Relacao.destino_id == d.id, Relacao.tipo == rel["tipo"]
        )) is None:
            sessao.add(Relacao(origem_id=o.id, destino_id=d.id, tipo=rel["tipo"]))
    invariantes: dict[str, Invariante] = {}
    for dado in documento.get("invariantes", []):
        atual = sessao.scalar(select(Invariante).where(Invariante.codigo == dado["codigo"]))
        if atual is None:
            atual = Invariante(codigo=dado["codigo"], enunciado=dado["enunciado"], status=dado["status"],
                               regras=dado["regras"])
            sessao.add(atual)
        elif atual.regras != dado["regras"]:
            raise PacoteInvalido(f"A invariante '{dado['codigo']}' existe aqui com outras regras")
        invariantes[dado["codigo"]] = atual
    sessao.flush()
    for dado in documento.get("invariantes", []):
        if dado.get("da_equipe"):
            sessao.execute(equipe_invariante.insert().values(
                equipe_id=equipe.id, invariante_id=invariantes[dado["codigo"]].id))
    perfis: dict[str, PerfilPapel] = {}
    for dado in documento.get("perfis", []):
        if sessao.scalar(select(PerfilPapel).where(PerfilPapel.nome == dado["nome"])) is not None:
            raise PacoteInvalido(f"Já existe um perfil chamado '{dado['nome']}'")
        perfil = PerfilPapel(nome=dado["nome"], instrucoes=dado["instrucoes"], fluxo_id=dado["fluxo_id"],
                             policy=dado["policy"])
        perfil.invariantes = [invariantes[c] for c in dado["invariantes"]]
        sessao.add(perfil)
        perfis[dado["nome"]] = perfil
    for dado in documento.get("ligacoes", []):
        atual = sessao.scalar(select(LigacaoCapacidade).where(LigacaoCapacidade.capacidade == dado["capacidade"]))
        if atual is None:
            sessao.add(LigacaoCapacidade(capacidade=dado["capacidade"], comando=comandos[dado["tool"]]))
        elif (atual.comando.nome_tool or atual.comando.nome) != dado["tool"]:
            raise PacoteInvalido(f"A capacidade '{dado['capacidade']}' já está ligada a outra tool")
    sessao.flush()
    for dado in documento.get("agentes", []):
        agente = AgenteClasse(
            equipe_id=equipe.id, nome=dado["nome"], papel=dado["papel"], modelo=dado["modelo"],
            consumer_id=dado["consumer_id"], policy=dado["policy"], observabilidade=dado["observabilidade"],
        )
        sessao.add(agente)
        sessao.flush()
        for obj in dado["objetivos"]:
            objetivo = Objetivo(agente_id=agente.id, nome=obj["nome"], modo=obj["modo"],
                                perfil_contexto=obj["perfil_contexto"], policy=obj["policy"],
                                perfil_papel=perfis.get(obj["perfil"]) if obj["perfil"] else None)
            sessao.add(objetivo)
            sessao.flush()
            for regra in obj["regras"]:
                sessao.add(ObjetivoComando(objetivo_id=objetivo.id, comando_id=comandos[regra["tool"]].id,
                                           participacao=regra["participacao"], obrigatorio=regra["obrigatorio"]))
    pendentes = []
    for fluxo_id, texto in pacote.get("fluxos", {}).items():
        destino = caminho_fluxo(raiz, fluxo_id)
        if not destino.exists():
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(texto, encoding="utf-8")
        pendentes.append(fluxo_id)  # não aceito: o operador aceita depois de revisar
    sessao.commit()
    resumo = {"equipe_id": equipe.id, "equipe": equipe.nome, "tools_novas": sorted(novas),
              "tools_existentes": sorted(existentes), "fluxos_pendentes": sorted(pendentes)}
    from langchain_seif.config import pasta_estado

    AuditoriaArquivo(pasta_estado(raiz) / "auditoria.jsonl").registrar(
        "pacote.importado", equipe=equipe.nome, tools_novas=len(novas), tools_existentes=len(existentes),
        fluxos_pendentes=sorted(pendentes),
    )
    return resumo
