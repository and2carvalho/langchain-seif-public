from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from langchain_seif.seif_cli import (
    explicar_config_assets,
    percepcao_sala,
    resolver_config_assets,
)


def test_consumidores_config_assets_e_room_perception(tmp_path: Path) -> None:
    chamadas: list[tuple[list[str], list[str], Path | None]] = []

    def fake_exec(verbo: list[str], args: list[str], **kwargs):
        chamadas.append((verbo, args, kwargs.get("cwd")))
        return {"ok": True}

    with patch("langchain_seif.seif_cli.executar_seif", side_effect=fake_exec):
        assert resolver_config_assets(tmp_path) == {"ok": True}
        assert explicar_config_assets(tmp_path) == {"ok": True}
        assert percepcao_sala(tmp_path, principal="editor") == {"ok": True}

    assert chamadas[0][0] == ["config", "resolve"]
    assert chamadas[0][1] == ["--assets"]
    assert chamadas[1][0] == ["config", "explain"]
    assert chamadas[1][1] == ["--assets"]
    assert chamadas[2][0] == ["room", "perception"]
    assert "--principal" in chamadas[2][1]
