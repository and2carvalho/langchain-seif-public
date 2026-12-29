"""Integração ``x-n8n`` (S20): destino de execução n8n, só como proposta.

Exporta um workflow ``<consumer>.n8n-workflow.json`` por consumer: um nó Webhook e um nó HTTP
Request **sem URL e sem credencial** (o operador preenche no n8n; credenciais ficam no n8n). O
envelope comum vai em ``meta["langchain-seif"]``. A forma de ``nodes`` e ``connections`` segue o
formato de exportação do n8n que o implementador conhece, mas **não foi importada num n8n real**;
o workflow é rascunho. HTTP 2xx de um webhook prova só "aceito", nunca "executado". Importa de
volta como proposta: lê o envelope em ``meta``, faz o inventário dos nós e avisa sobre nós que
executam código ou comandos; ``active`` e nós desconhecidos são ignorados. Sem ``meta``, recusa.

Registro pelo operador: ``INTEGRACOES_PERMITIDAS=["langchain_seif.adaptadores.destino_n8n:N8n"]``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from langchain_seif import destinos as _d
from langchain_seif.adaptadores.destino_base import AdaptadorDestino
from langchain_seif.adaptadores.destino_trinity import arquivos_com_sufixo

SUFIXO = ".n8n-workflow.json"
NO_WEBHOOK = "n8n-nodes-base.webhook"
NO_HTTP = "n8n-nodes-base.httpRequest"
NOS_CONHECIDOS = frozenset({NO_WEBHOOK, NO_HTTP})
NOS_DE_RISCO = frozenset({
    "n8n-nodes-base.executeCommand", "n8n-nodes-base.code", "n8n-nodes-base.function",
    "n8n-nodes-base.functionItem", "n8n-nodes-base.ssh", "n8n-nodes-base.readWriteFile",
})
CHAVE_META = "langchain-seif"
CAMPOS_DO_WORKFLOW = frozenset({"name", "nodes", "connections", "settings", "meta"})


class N8n(AdaptadorDestino):
    nome = "n8n"

    def _renderizar(self, consumer: str, envelope: dict[str, Any]) -> dict[str, str]:
        arquivo = _d.nome_de_arquivo(consumer)
        gancho, chamada = "Webhook", "Chamar langchain-seif"
        workflow = {
            "name": f"langchain-seif {consumer}",
            "nodes": [
                {"parameters": {"httpMethod": "POST", "path": arquivo, "responseMode": "onReceived"},
                 "id": f"{arquivo}-webhook", "name": gancho, "type": NO_WEBHOOK, "typeVersion": 2,
                 "position": [0, 0],
                 "notes": "Aceita a chamada. Resposta 2xx prova só que o n8n aceitou."},
                {"parameters": {"method": "POST", "url": ""},
                 "id": f"{arquivo}-chamada", "name": chamada, "type": NO_HTTP, "typeVersion": 4,
                 "position": [320, 0],
                 "notes": "Preencher no n8n: endpoint do langchain-seif e credencial (ficam no n8n)."},
            ],
            "connections": {gancho: {"main": [[{"node": chamada, "type": "main", "index": 0}]]}},
            "settings": {},
            "meta": {CHAVE_META: envelope},
        }
        return {f"{arquivo}{SUFIXO}": json.dumps(workflow, ensure_ascii=False, indent=2, sort_keys=True) + "\n"}

    def _ler(self, origem: Path) -> list[dict[str, Any]]:
        lidos = []
        for arquivo in arquivos_com_sufixo(origem, SUFIXO):
            dados = _d.ler_entrada(arquivo)
            workflow = _d.ler_json(arquivo)
            _d.conferir_sem_segredos(workflow, f"workflow/{arquivo.name}")
            meta = workflow.get("meta")
            envelope = meta.get(CHAVE_META) if isinstance(meta, dict) else None
            if not isinstance(envelope, dict):
                raise _d.DestinoRecusado(f"workflow sem meta[{CHAVE_META!r}]: {arquivo.name}")
            lido = self._de_envelope(envelope, dados)
            nos = [n for n in workflow.get("nodes") or [] if isinstance(n, dict)]
            tipos = sorted({str(n.get("type")) for n in nos})
            lido["ignorados"] += [f"n8n:no:{t}" for t in tipos if t not in NOS_CONHECIDOS]
            lido["ignorados"] += [f"n8n:campo:{c}" for c in sorted(set(workflow) - CAMPOS_DO_WORKFLOW)]
            lido["avisos"] += [f"workflow {arquivo.name} tem nó que executa código ou comando: {t}"
                               for t in tipos if t in NOS_DE_RISCO]
            if workflow.get("active"):
                lido["avisos"].append(f"workflow {arquivo.name} está ativo no destino: ativação é decisão do destino")
            lido["bruto"] = workflow
            lidos.append(lido)
        return lidos
