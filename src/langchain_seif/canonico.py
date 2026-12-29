"""JSON canônico RFC 8785 com o perfil de inteiros seguros do release."""

import hashlib
import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

INTEIRO_MAXIMO = 2**53 - 1


def _ordenar(valor: Any) -> Any:
    if valor is None or isinstance(valor, (bool, str)):
        return valor
    if isinstance(valor, int) and abs(valor) <= INTEIRO_MAXIMO:
        return valor
    if isinstance(valor, (list, tuple)):
        return [_ordenar(item) for item in valor]
    if isinstance(valor, dict) and all(isinstance(k, str) for k in valor):
        return {k: _ordenar(valor[k]) for k in sorted(valor, key=lambda s: s.encode("utf-16-be"))}
    raise ValueError("JCS exige JSON com chaves textuais e números inteiros seguros")


def canonico(valor: Any) -> bytes:
    return json.dumps(_ordenar(valor), ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def ler_json(texto: str) -> Any:
    def objeto(pares):
        resultado = {}
        for chave, valor in pares:
            if chave in resultado:
                raise ValueError(f"chave JSON duplicada: {chave}")
            resultado[chave] = valor
        return resultado

    valor = json.loads(texto, object_pairs_hook=objeto)
    canonico(valor)  # valida também Unicode e o domínio numérico
    return valor


def digest_yaml(dados: bytes, origem: str | Path | None = None) -> str:
    import yaml

    class SemDuplicatas(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            pares = self.construct_pairs(node, deep=deep)
            mapa = {}
            for chave, valor in pares:
                if not isinstance(chave, str) or chave in mapa:
                    raise ValueError(f"Chave YAML inválida ou duplicada: {chave!r}")
                mapa[chave] = valor
            return mapa

    try:
        return digest_json(yaml.load(dados, Loader=SemDuplicatas))
    except (ValueError, yaml.YAMLError) as exc:
        quem = f"{origem}: " if origem is not None else ""
        raise ValueError(f"{quem}YAML fora do perfil do release (sem float, data ou chave repetida): {exc}") from exc


def digest_json(valor: Any) -> str:
    return "sha256:" + hashlib.sha256(canonico(valor)).hexdigest()


def registros_pasta(
    raiz: Path, caminhos: Iterable[Path], *, incluir: Callable[[Path], bool] = lambda _: True,
) -> list[dict[str, Any]]:
    registros = []
    if raiz.is_symlink():
        raise ValueError(f"Symlink na raiz: {raiz}")
    for caminho in caminhos:
        if caminho.is_symlink():
            raise ValueError(f"Symlink no manifesto de pasta: {caminho}")
        relativo = caminho.relative_to(raiz)
        if caminho.is_file() and incluir(relativo):
            dados = caminho.read_bytes()
            registros.append({"caminho": relativo.as_posix(), "sha256": "sha256:" + hashlib.sha256(dados).hexdigest(),
                              "tamanho": len(dados)})
    return registros


def digest_manifesto_pasta(registros: Iterable[dict[str, Any]]) -> str:
    return digest_json(sorted(registros, key=lambda r: r["caminho"].encode("utf-8")))


def digest_pasta(
    raiz: Path, caminhos: Iterable[Path] | None = None, *, incluir: Callable[[Path], bool] = lambda _: True,
) -> str:
    return digest_manifesto_pasta(registros_pasta(raiz, raiz.rglob("*") if caminhos is None else caminhos, incluir=incluir))
