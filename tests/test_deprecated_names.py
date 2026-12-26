"""The public Python names in use before 0.1.0 keep working, with a warning.

The list below is the complete difference between the public names of the French code
base (commit 6a4746f) and those of the English one.
"""

from __future__ import annotations

import inspect
import signal
import socket
import warnings
from pathlib import Path
from typing import Any

import pytest

from boilerack import _deprecation, config, lifecycle, transaction_wiring
from boilerack.adapters.evidence_sink import FileEvidenceSink
from boilerack.clock import SystemClock


@pytest.mark.parametrize(
    "old,new",
    [
        ("SIGNALS_SURVEILLES", "WATCHED_SIGNALS"),
        ("CODE_ARRET_NORMAL", "CODE_NORMAL_STOP"),
        ("CODE_INTERRUPTION", "CODE_INTERRUPTED"),
        ("resultat_logique", "logical_result"),
    ],
)
def test_former_module_names_resolve(old: str, new: str) -> None:
    with pytest.warns(DeprecationWarning, match=new):
        assert getattr(lifecycle, old) is getattr(lifecycle, new)


def test_unknown_module_name_is_still_an_attribute_error() -> None:
    with pytest.raises(AttributeError, match="does_not_exist"):
        getattr(lifecycle, "does_not_exist")


def test_load_config_accepts_the_former_keyword(tmp_path: Path) -> None:
    path = tmp_path / "boilerack.toml"
    path.write_text('[mqtt]\nhost = "b"\n[vclient]\nexecutable = "v"\n', encoding="utf-8")
    former: Any = config.load_config
    with pytest.warns(DeprecationWarning, match="'path'"):
        assert former(chemin=path) == config.load_config(path)


def test_evidence_sink_accepts_the_former_keyword(tmp_path: Path) -> None:
    former: Any = FileEvidenceSink
    with pytest.warns(DeprecationWarning, match="'directory'"):
        former(repertoire=tmp_path, clock=object())


def test_signal_classes_accept_the_former_keyword() -> None:
    former_scope: Any = lifecycle.SignalScope
    former_stop: Any = lifecycle.SignalStop
    receiver, emitter = socket.socketpair()
    with receiver, emitter:
        receiver.setblocking(False)
        with pytest.warns(DeprecationWarning):
            former_scope(surveilles=(signal.SIGTERM,))
        with pytest.warns(DeprecationWarning):
            stop = former_stop(receiver, surveilles=(signal.SIGTERM,))
        emitter.send(bytes([signal.SIGINT]))
        assert not stop.is_set()
        with pytest.warns(DeprecationWarning):
            assert stop.signaux_ignores == stop.ignored_signals == (signal.SIGINT,)


def test_run_lifecycle_accepts_the_former_keyword(monkeypatch: pytest.MonkeyPatch) -> None:
    received: list[Any] = []

    class _Stop(Exception):
        pass

    def scope(watched: Any) -> Any:
        received.append(watched)
        raise _Stop

    monkeypatch.setattr(lifecycle, "SignalScope", scope)
    former: Any = lifecycle.run_lifecycle
    with pytest.warns(DeprecationWarning), pytest.raises(_Stop):
        former(object(), surveilles=(signal.SIGTERM,))
    assert received == [(signal.SIGTERM,)]


def test_transaction_surface_keeps_its_former_methods(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    surface = object.__new__(transaction_wiring.TransactionSurface)
    calls: list[str] = []
    monkeypatch.setattr(
        transaction_wiring.TransactionSurface, "admit_one", lambda _: calls.append("a") or True
    )
    monkeypatch.setattr(
        transaction_wiring.TransactionSurface, "execute_one", lambda _: calls.append("e")
    )
    with pytest.warns(DeprecationWarning):
        assert surface.admettre_un() is True
    with pytest.warns(DeprecationWarning):
        surface.executer_un()
    assert calls == ["a", "e"]


def test_both_names_at_once_is_refused() -> None:
    @_deprecation.renamed_parameter("ancien", "new")
    def function(new: int) -> int:
        return new

    former: Any = function
    with pytest.raises(TypeError, match="former name"):
        former(new=1, ancien=2)


def test_the_current_names_never_warn(tmp_path: Path) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        lifecycle.SignalScope(watched=(signal.SIGTERM,))
        FileEvidenceSink(directory=tmp_path, clock=SystemClock())
    assert list(inspect.signature(config.load_config).parameters) == ["path"]
