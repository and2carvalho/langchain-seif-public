"""``ChainGuard``: limita os saltos de delegação entre consumers (S8a)."""

from __future__ import annotations

LIMITE_PADRAO = 6


class ChainGuard:
    """Conta saltos por ``chain_id``. ``limite`` é o máximo de saltos permitidos.

    O salto seguinte ao limite é recusado: o agente para e o chamador registra. Uma
    mensagem humana reinicia a cadeia (``reiniciar``).
    """

    def __init__(self, limite: int = LIMITE_PADRAO, contagens: dict[str, int] | None = None):
        if limite < 1:
            raise ValueError("limite de saltos deve ser >= 1")
        self.limite = limite
        self._contagens: dict[str, int] = dict(contagens or {})

    def registrar_salto(self, chain_id: str) -> bool:
        """Conta o salto e devolve ``True`` se ainda estava dentro do limite."""
        proximo = self._contagens.get(chain_id, 0) + 1
        if proximo > self.limite:
            return False
        self._contagens[chain_id] = proximo
        return True

    def reiniciar(self, chain_id: str) -> None:
        self._contagens.pop(chain_id, None)

    def contagem(self, chain_id: str) -> int:
        return self._contagens.get(chain_id, 0)

    def estado(self) -> dict[str, int]:
        return dict(self._contagens)
