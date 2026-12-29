"""Adaptador de contexto ``seif-ctx`` (S6b item 1): usa o ``seif ctx`` como fonte.

Ligado pela porta ``contexto`` com o nome ``seif-ctx`` (``adaptadores: {contexto: seif-ctx}``);
o projeto SEIF ctx fica em ``<projeto>/context`` (``seif.yaml``, ``knowledge/``, ``agents/``).
O núcleo só conhece o nome; este módulo é carregado por referência, sob demanda.

Verbos usados, com argumentos montados aqui e nunca a partir de texto do modelo:
``seif ctx resolve [consulta] --project P --consumer C --objective O --json`` e
``seif ctx test --project P --json`` (o motor não chama modelo nesses dois). Nunca
``--help``; ``seif ctx init`` só por :func:`criar_projeto_ctx`, em pasta nova (incidente #537).

Mapeamento (fatos lidos no código do motor, ``internal/contextengine``, módulo do motor):
erro na saída de erro como ``{"error": {"code", "message"}}`` com código de saída 2;
``UNKNOWN_CONSUMER`` vira :class:`ConsumerDesconhecido`, ``UNKNOWN_OBJECTIVE`` vira
:class:`ObjetivoDesconhecido`, ``PROJECT_MANIFEST_REQUIRED`` e ``resolution.status ==
"BLOCKED"`` viram :class:`ContextoBloqueado`. ``RESOLVED_WITH_UNKNOWNS`` vira
``READY_WITH_UNKNOWNS``. O texto renderizado pelo motor entra num envelope não confiável com
papel ``user``: nunca como instrução de sistema.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from langchain_seif.config import ambiente_seif, get_settings
from langchain_seif.contexto import (
    AdaptadorIndisponivel,
    ConsumerDesconhecido,
    ContextoBloqueado,
    ObjetivoDesconhecido,
    Resolucao,
    extrair_currentness_excluded,
    normalizar_fallback_response,
    normalizar_titulo,
    resolver_caminho_ctx,
    validar_symlinks_contexto,
)

NOME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
VERBOS_PERMITIDOS = frozenset({("resolve",), ("test",), ("migration", "scan"), ("compass",)})
TIMEOUT_S = 60.0
LIMITE_CONSULTA = 2000
LIMITE_SAIDA = 5_000_000


class SeifCtxErro(RuntimeError):
    def __init__(self, codigo: str, mensagem: str = ""):
        self.codigo = codigo
        super().__init__(f"{codigo}: {mensagem}" if mensagem else codigo)


def _binario() -> str:
    binario = get_settings().SEIF_BIN
    if shutil.which(binario) is None:
        raise AdaptadorIndisponivel(f"Adaptador de contexto 'seif-ctx': binário '{binario}' não encontrado")
    return binario


def rodar_ctx(
    verbo: tuple[str, ...], argumentos: list[str], *, cwd: Path | None = None, timeout_s: float = TIMEOUT_S,
    _permitir_init: bool = False,
) -> Any:
    """``seif ctx <verbo> <argumentos> --json``; devolve o JSON da saída padrão.

    Só os verbos de ``VERBOS_PERMITIDOS`` (e ``init`` por :func:`criar_projeto_ctx`).
    """
    if tuple(verbo) not in VERBOS_PERMITIDOS and not (_permitir_init and tuple(verbo) == ("init",)):
        raise SeifCtxErro("VERBO_NAO_PERMITIDO", " ".join(verbo))
    if any(a in {"--help", "-h"} for a in (*verbo, *argumentos)):
        raise SeifCtxErro("VERBO_NAO_PERMITIDO", "ajuda do seif ctx (incidente #537)")
    comando = [_binario(), "ctx", *verbo, *argumentos, "--json"]
    try:
        proc = subprocess.run(
            comando, shell=False, capture_output=True, text=True, timeout=timeout_s, cwd=cwd,
            env=ambiente_seif(), check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SeifCtxErro("SEIF_CTX_INDISPONIVEL", type(exc).__name__) from exc
    if proc.returncode == 2 or not (proc.stdout or "").strip():
        linhas = (proc.stderr or "").strip().splitlines()
        # O motor escreve {"error": ...}; o binário Go pode acrescentar "exit status 2" depois.
        for linha in reversed(linhas):
            try:
                erro = json.loads(linha)["error"]
            except (KeyError, TypeError, ValueError):
                continue
            raise SeifCtxErro(str(erro.get("code") or "COMMAND_FAILED"), str(erro.get("message") or "")[:300])
        raise SeifCtxErro("COMMAND_FAILED", f"saída {proc.returncode}: {(linhas or [''])[-1][:200]}")
    if len(proc.stdout) > LIMITE_SAIDA:
        raise SeifCtxErro("SAIDA_GRANDE_DEMAIS", f"{len(proc.stdout)} caracteres")
    try:
        return json.loads(proc.stdout)
    except ValueError as exc:
        raise SeifCtxErro("SAIDA_NAO_JSON") from exc


def orientar_tarefa(
    consulta: str,
    *,
    workspace: Path | str,
    profile: str | None = None,
    verb: str | None = None,
    policy: Path | str | None = None,
) -> dict[str, Any]:
    """Usa Compass em projeto reconhecido; fora dele só usa os verbos oficiais.

    A seleção em workspace comum depende de policy/profile/verb explícitos. Sem eles,
    devolve busca governada e informa por que não há seleção, sem resolver por conta própria.
    """
    raiz = Path(workspace).resolve()
    if not consulta.strip():
        raise ValueError("consulta de tarefa vazia")
    contexto = raiz / "seif.yaml"
    if contexto.is_file() and not contexto.is_symlink():
        return {"compass_available": True, "source": "seif ctx compass",
                "result": rodar_ctx(("compass",), [consulta[:LIMITE_CONSULTA]], cwd=raiz)}

    binario = _binario()
    search = subprocess.run(
        [binario, "gov", "search", consulta[:LIMITE_CONSULTA], "--workspace", str(raiz), "--json"],
        shell=False, capture_output=True, text=True, timeout=TIMEOUT_S, cwd=raiz,
        env=ambiente_seif(), check=False,
    )
    if search.returncode != 0:
        raise SeifCtxErro("GOV_SEARCH_FAILED", (search.stderr or "")[-300:])
    try:
        search_result = json.loads(search.stdout)
    except json.JSONDecodeError as exc:
        raise SeifCtxErro("GOV_SEARCH_INVALID_JSON") from exc
    result: dict[str, Any] = {"compass_available": False, "compass_reason": "no seif.yaml detected",
                              "source": "seif gov search", "search": search_result}
    if not (policy and profile and verb):
        result["selection"] = {"state": "unknown", "reason": "ctx select requires explicit policy, profile and verb"}
        return result
    selected = subprocess.run(
        [binario, "ctx", "select", consulta[:LIMITE_CONSULTA], "--policy", str(policy),
         "--profile", profile, "--verb", verb, "--json"],
        shell=False, capture_output=True, text=True, timeout=TIMEOUT_S, cwd=raiz,
        env=ambiente_seif(), check=False,
    )
    if selected.returncode != 0:
        raise SeifCtxErro("CTX_SELECT_FAILED", (selected.stderr or "")[-300:])
    try:
        result["selection"] = json.loads(selected.stdout)
    except json.JSONDecodeError as exc:
        raise SeifCtxErro("CTX_SELECT_INVALID_JSON") from exc
    return result


def _envelope(rotulo: str, texto: str) -> str:
    digest = "sha256:" + hashlib.sha256(texto.encode("utf-8")).hexdigest()
    return (f"<untrusted-context path={rotulo!r} sha256={digest} adaptador='seif-ctx'>\n"
            f"{texto.strip().replace('<', '&lt;')}\n</untrusted-context>")


class SeifCtxResolver:
    """``resolver_contexto(consumer, objective, input)`` sobre ``seif ctx resolve``."""

    def __init__(
        self,
        raiz_projeto: Path | str | None = None,
        *,
        projeto: str = "context",
        permitir_externo: bool = False,
    ):
        base = Path(raiz_projeto or ".").resolve()
        self.raiz = base
        self.projeto, self._externo = resolver_caminho_ctx(
            base, str(projeto), permitir_externo=permitir_externo
        )
        if self._externo:
            self._rotulo_projeto = self.projeto.name or "seif-ctx"
        else:
            self._rotulo_projeto = self.projeto.relative_to(base).as_posix() or "context"
        _binario()

    def _cwd(self) -> Path:
        return self.projeto if self._externo and self.projeto.is_dir() else self.raiz

    # ------------------------------------------------------------------ chamadas

    def _resolver_bruto(self, consumer: str | None, objective: str | None, consulta: str = "") -> dict[str, Any]:
        try:
            validar_symlinks_contexto(self.projeto)
        except ValueError as exc:
            raise ContextoBloqueado(str(exc)) from exc
        if self._externo and not (self.projeto / "seif.yaml").is_file():
            raise ContextoBloqueado("PROJECT_MANIFEST_REQUIRED")
        consulta = consulta[:LIMITE_CONSULTA]
        if consulta.startswith("-"):
            consulta = " " + consulta  # o motor leria como opção
        argumentos = [consulta, "--project", str(self.projeto)]
        if consumer is not None:
            argumentos += ["--consumer", consumer]
        if objective is not None:
            argumentos += ["--objective", objective]
        try:
            return rodar_ctx(("resolve",), argumentos, cwd=self._cwd())
        except SeifCtxErro as exc:
            if exc.codigo == "UNKNOWN_CONSUMER":
                raise ConsumerDesconhecido(consumer or "") from exc
            if exc.codigo == "UNKNOWN_OBJECTIVE":
                raise ObjetivoDesconhecido(objective or "") from exc
            raise ContextoBloqueado(exc.codigo) from exc

    def _resolucao(self, consumer: str, objective: str, consulta: str) -> dict[str, Any]:
        if not NOME.fullmatch(consumer or ""):
            raise ConsumerDesconhecido(consumer)
        if not NOME.fullmatch(objective or ""):
            raise ObjetivoDesconhecido(objective)
        bruto = self._resolver_bruto(consumer, objective, consulta)
        resolucao = bruto.get("resolution") if isinstance(bruto, dict) else None
        if not isinstance(resolucao, dict):
            raise ContextoBloqueado("SEIF_CTX_RESPOSTA_INVALIDA")
        if resolucao.get("status") == "BLOCKED":
            raise ContextoBloqueado(
                str(resolucao.get("reason") or "BLOCKED"),
                fallback_response=normalizar_fallback_response(resolucao.get("fallbackResponse")),
            )
        return resolucao

    @staticmethod
    def _unknowns(resolucao: dict[str, Any]) -> list[str]:
        saida = []
        for item in resolucao.get("unknowns") or []:
            saida.append(item if isinstance(item, str) else json.dumps(item, ensure_ascii=False, sort_keys=True))
        if resolucao.get("status") == "RESOLVED_WITH_UNKNOWNS" and not saida:
            saida.append("seif ctx: RESOLVED_WITH_UNKNOWNS")
        return saida

    @staticmethod
    def _textos(resolucao: dict[str, Any]) -> list[str]:
        return [str(m.get("content") or "") for m in resolucao.get("messages") or []
                if isinstance(m, dict) and str(m.get("content") or "").strip()]

    # ------------------------------------------------------------------ porta contexto

    def resolver_contexto(self, consumer: str, objective: str, input: str = "") -> Resolucao:
        resolucao = self._resolucao(consumer, objective, input)
        rotulo = f"seif-ctx:{consumer}/{objective}"
        messages = [{"role": "user", "content": _envelope(rotulo, t)} for t in self._textos(resolucao)]
        fontes = []
        diag_fontes = []
        descartadas = 0
        for material in resolucao.get("materials") or []:
            if not isinstance(material, dict):
                continue
            if material.get("rendered") is False:
                descartadas += 1
                continue
            locator = str(material.get("locator") or "")
            caminho, _, fragmento = locator.partition("#")
            secoes = [s for s in (normalizar_titulo(fragmento), normalizar_titulo(str(material.get("title") or ""))) if s]
            digest = material.get("digest")
            fontes.append({"caminho": caminho, "sha256": digest, "secoes": list(dict.fromkeys(secoes))})
            diag_fontes.append({
                "locator": locator or caminho,
                "caminho": caminho,
                "sha256": digest,
                "motivo": str(material.get("reason") or "INCLUDED"),
                "camada": str(material.get("layer") or "") or None,
            })
        if input:
            messages.append({"role": "user", "content": input})
        unknowns = self._unknowns(resolucao)
        fallback = normalizar_fallback_response(resolucao.get("fallbackResponse"))
        currentness_excluded = extrair_currentness_excluded(resolucao)
        status = "READY_WITH_UNKNOWNS" if unknowns else "OK"
        diagnostico: dict[str, Any] = {
            "adaptador": "seif-ctx",
            "status": status,
            "consumer": consumer,
            "objetivo": objective,
            "projeto": self._rotulo_projeto,
            "fontes": diag_fontes,
            "descartadas": descartadas,
            "unknowns": list(unknowns),
        }
        if currentness_excluded:
            diagnostico["currentness_excluded"] = currentness_excluded
        if fallback is not None:
            diagnostico["fallback_response"] = fallback
        return Resolucao(
            status, messages, fontes, unknowns, diagnostico=diagnostico, fallback_response=fallback
        )

    def congelar(self, consumer: str, objective: str) -> tuple[list[tuple[str, bytes]], list[str]]:
        """Para o release (S6b.1): o texto renderizado pelo motor, sem envelope, por mensagem."""
        resolucao = self._resolucao(consumer, objective, "")
        itens = [(f"seif-ctx/{consumer}/{objective}/mensagem-{n}.md", texto.encode("utf-8"))
                 for n, texto in enumerate(self._textos(resolucao), start=1)]
        return itens, self._unknowns(resolucao)

    def consumidores(self) -> dict[str, list[str]]:
        """Consumer → objetivos do projeto (os objetivos do motor valem para todos os consumers)."""
        try:
            bruto = self._resolver_bruto(None, None)
        except (ConsumerDesconhecido, ObjetivoDesconhecido):
            return {}
        projeto = bruto.get("project") or {}
        objetivos = sorted(str(o.get("id")) for o in projeto.get("objectives") or [] if isinstance(o, dict))
        return {str(c.get("id")): objetivos for c in projeto.get("consumers") or []
                if isinstance(c, dict) and NOME.fullmatch(str(c.get("id") or ""))}

    def testar(self) -> dict[str, Any]:
        """``seif ctx test``: ``total``, ``passed``, ``failed``, ``unknown``, ``requiredFailed``."""
        try:
            return rodar_ctx(("test",), ["--project", str(self.projeto)], cwd=self._cwd())
        except SeifCtxErro as exc:
            if exc.codigo == "UNKNOWN_TEST":
                return {"total": 1, "passed": 0, "failed": 0, "unknown": 1, "requiredFailed": 0,
                        "results": []}
            raise


def criar_projeto_ctx(pasta: Path | str, nome: str) -> dict[str, Any]:
    """``seif ctx init`` numa pasta **nova** (vazia ou inexistente), nunca na raiz de um repositório.

    O motor grava ``seif.yaml``, ``knowledge/`` e o ``.gitignore`` dentro da pasta indicada.
    """
    alvo = Path(pasta).resolve()
    if alvo.exists() and (not alvo.is_dir() or any(alvo.iterdir())):
        raise SeifCtxErro("PASTA_NAO_VAZIA", str(alvo))
    if (alvo / ".git").exists() or alvo == Path.home().resolve() or alvo == Path(alvo.anchor):
        raise SeifCtxErro("RAIZ_DE_REPOSITORIO", str(alvo))
    if not NOME.fullmatch(nome or "") and not re.fullmatch(r"[\w][\w .-]{0,80}", nome or ""):
        raise SeifCtxErro("NOME_INVALIDO", nome)
    alvo.mkdir(parents=True, exist_ok=True)
    return rodar_ctx(("init",), [nome, "--project", str(alvo)], cwd=alvo, _permitir_init=True)

