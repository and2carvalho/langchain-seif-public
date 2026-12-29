from __future__ import annotations

from pathlib import Path

from langchain_seif.aceites import registrar_aceite
from langchain_seif.identidade import id_lcs
from langchain_seif.principais import (
    ARQUIVO_PRINCIPAIS,
    criar_principal,
    ler_configuracao,
    resolver_escopo,
)
from langchain_seif.services.catalogo import criar_equipe
from langchain_seif.services.composicao import criar_agente


def test_principal_independente_tem_grants_explicitos_e_aceite_local(sessao, projeto_isolado: Path):
    equipe_a = criar_equipe(sessao, nome="equipe-a")
    equipe_b = criar_equipe(sessao, nome="equipe-b")
    equipe_c = criar_equipe(sessao, nome="equipe-c")
    criar_agente(sessao, equipe_id=equipe_a.id, nome="ana", modelo="fake")
    criar_agente(sessao, equipe_id=equipe_b.id, nome="bia", modelo="fake")
    criar_agente(sessao, equipe_id=equipe_c.id, nome="cai", modelo="fake")

    equipe_a_id = id_lcs("fixture", "equipe", "equipe-a")
    equipe_b_id = id_lcs("fixture", "equipe", "equipe-b")
    agente_a_id = id_lcs("fixture", "agente", "equipe-a", "ana")
    principal = criar_principal(
        sessao,
        raiz=projeto_isolado,
        nome="guru",
        modelo="coordenador-local",
        objetivo="coordenar",
        grants=[
            {"id": equipe_a_id, "efeitos": ["leitura", "delegacao"]},
            {"id": equipe_b_id, "efeitos": ["leitura"]},
            {"id": agente_a_id, "efeitos": ["leitura", "delegacao"]},
        ],
    )
    sessao.commit()

    assert principal.id == "lcs:fixture/principal/guru"
    assert not hasattr(principal, "equipe_id")
    assert (projeto_isolado / ARQUIVO_PRINCIPAIS).is_file()
    assert resolver_escopo(sessao, principal.id, raiz=projeto_isolado)["indisponivel"]

    registrar_aceite(
        projeto_isolado, [ARQUIVO_PRINCIPAIS], quem="teste", motivo="aceite explícito", sessao=sessao
    )
    escopo = resolver_escopo(sessao, principal.id, raiz=projeto_isolado)
    assert {item["id"] for item in escopo["autorizado"]} == {equipe_a_id, equipe_b_id, agente_a_id}
    assert {item["id"] for item in escopo["autorizado"]} != {
        id_lcs("fixture", "equipe", "equipe-c")
    }

    negado = resolver_escopo(
        sessao, principal.id,
        solicitados=[{"id": id_lcs("fixture", "equipe", "equipe-c"), "efeitos": ["leitura"]}],
        raiz=projeto_isolado,
    )
    assert negado["negado"][0]["status"] == "denied"
    assert "grant_ausente" in negado["negado"][0]["origem"]
    assert "token" not in (projeto_isolado / ARQUIVO_PRINCIPAIS).read_text().lower()
    assert len(ler_configuracao(projeto_isolado)["principais"]) == 1


def test_principal_nao_inclui_equipe_por_listagem(sessao, projeto_isolado: Path):
    equipe = criar_equipe(sessao, nome="visivel-no-banco")
    principal = criar_principal(
        sessao, raiz=projeto_isolado, nome="vazio", modelo="fake", grants=[]
    )
    escopo = resolver_escopo(sessao, principal.id, raiz=projeto_isolado)
    assert escopo["solicitado"] == []
    assert escopo["autorizado"] == []
    assert equipe.nome == "visivel-no-banco"
