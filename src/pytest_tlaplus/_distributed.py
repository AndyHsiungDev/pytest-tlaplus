"""Optional xdist transport. Only the controller evaluates the combined run."""

import secrets
from dataclasses import dataclass, field

import pytest

from . import _session


@dataclass(eq=False)
class _Workers:
    pending: set[str] = field(default_factory=set)
    payloads: list[str] = field(default_factory=list)
    lost: list[str] = field(default_factory=list)

    @pytest.hookimpl(optionalhook=True)
    def pytest_configure_node(self, node):
        self.pending.add(node.gateway.id)
        node.workerinput["pytest_tlaplus_key"] = key(node.config)

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node, error):
        worker = node.gateway.id
        if worker not in self.pending:
            return
        self.pending.remove(worker)
        payload = getattr(node, "workeroutput", {}).get("pytest_tlaplus")
        if error or not isinstance(payload, str):
            self.lost.append(worker)
        else:
            self.payloads.append(payload)


_workers = pytest.StashKey[_Workers]()
_key = pytest.StashKey[bytes]()


def configure(config: pytest.Config) -> None:
    if is_worker(config):
        config.stash[_key] = config.workerinput["pytest_tlaplus_key"]
    else:
        config.stash[_key] = secrets.token_bytes(32)
        workers = config.stash[_workers] = _Workers()
        config.pluginmanager.register(workers, "pytest_tlaplus_transport")


def is_worker(config: pytest.Config) -> bool:
    return hasattr(config, "workerinput")


def is_controller(config: pytest.Config) -> bool:
    return config.pluginmanager.hasplugin("dsession")


def key(config: pytest.Config) -> bytes:
    return config.stash[_key]


def publish(config: pytest.Config, run: _session.Run) -> None:
    config.workeroutput["pytest_tlaplus"] = _session.encode(run)


def receive(config: pytest.Config) -> _session.Run:
    workers = config.stash[_workers]
    return _session.merge(workers.payloads, lost=sorted([*workers.pending, *workers.lost]))
