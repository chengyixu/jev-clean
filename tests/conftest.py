"""The external neural boundary is substituted only in hermetic tests, never in production/demo."""

from pathlib import Path

import pytest

from jev_clean.domain.models import Decision
from jev_clean.infrastructure import model
from jev_clean.infrastructure.model import LayaAdvisor


@pytest.fixture(autouse=True)
def no_learned_adapter_network(monkeypatch):
    """Hermetic tests never download the learned adapter; tests that need one substitute this boundary."""

    def offline(output):
        raise OSError("network disabled in hermetic tests")

    monkeypatch.setattr(model, "download_cleanup_adapter", offline)


@pytest.fixture(autouse=True)
def isolate_host_home(monkeypatch, tmp_path_factory):
    """Every test, and every CLI subprocess it starts, gets its own HOME: never the account's state or run lock."""
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


@pytest.fixture(autouse=True)
def isolate_host_application_manifests(monkeypatch):
    """Synthetic HOME manifests stay real; never enumerate the host's installed apps."""
    glob = Path.glob

    def fixture_glob(path, pattern, *args, **kwargs):
        if path == Path("/Applications"):
            return iter(())
        return glob(path, pattern, *args, **kwargs)

    monkeypatch.setattr(Path, "glob", fixture_glob)


@pytest.fixture(autouse=True)
def isolate_host_memory_pressure(monkeypatch):
    """Hermetic scans see normal kernel pressure; pacing tests substitute their own readings."""
    from jev_clean.infrastructure import native

    monkeypatch.setattr(native, "memory_pressure", lambda: 1)


@pytest.fixture(autouse=True)
def isolate_host_system_probes_and_owners(monkeypatch):
    """Prevent hermetic tests from spawning 15s host-wide lsof/log/diskutil or host npm/pnpm/go/uv CLIs.

    Tests that exercise `native.open_files` or `owner_tools` directly monkeypatch `native.run`
    or pass explicit `executables={...}`, which continue to run the real production logic.
    """
    from jev_clean.infrastructure import native, owner_tools

    real_run = native.run
    host_wide_probes = {"/usr/sbin/lsof", "/usr/bin/lsof", "/usr/bin/log", "/usr/sbin/diskutil"}

    def hermetic_run(argv: list[str], timeout: float = 30) -> tuple[int, str, str]:
        target = argv[2] if len(argv) > 2 and argv[0] == "/usr/bin/sudo" and argv[1] == "-n" else argv[0]
        if target in host_wide_probes:
            return 0, "", ""
        return real_run(argv, timeout=timeout)

    real_installed_owners = owner_tools.installed_owners
    real_installed_toolchains = owner_tools.installed_toolchains

    def hermetic_installed_owners(executables=None):
        if executables is None:
            return {}
        return real_installed_owners(executables)

    def hermetic_installed_toolchains(executables=None):
        if executables is None:
            return {}
        return real_installed_toolchains(executables)

    monkeypatch.setattr(native, "run", hermetic_run)
    monkeypatch.setattr(owner_tools, "installed_owners", hermetic_installed_owners)
    monkeypatch.setattr(owner_tools, "installed_toolchains", hermetic_installed_toolchains)


def prediction(choice="remove"):
    return Decision(
        choice,
        {k: 0.96 if k == choice else 0.02 for k in ("remove", "review", "keep")},
        "test neural boundary",
        1.2,
    )


@pytest.fixture
def neural_boundary(monkeypatch):
    monkeypatch.setattr(LayaAdvisor, "load", lambda self: None)
    monkeypatch.setattr(
        LayaAdvisor,
        "choose_directory",
        lambda self, nodes, mode: Decision(
            "n0", {f"n{i}": 1.0 if i == 0 else 0.0 for i in range(len(nodes))}, "test neural boundary", 1.0
        ),
    )
    monkeypatch.setattr(
        LayaAdvisor,
        "inspect",
        lambda self, node, mode: Decision(
            "inspect", {"inspect": 0.9, "skip": 0.1}, "test neural boundary", 1.0
        ),
    )
    monkeypatch.setattr(
        LayaAdvisor,
        "classify",
        lambda self, node: Decision(
            "cache", {"cache": 0.8, "logs": 0.1, "data": 0.05, "unknown": 0.05}, "test neural boundary", 1.1
        ),
    )
    monkeypatch.setattr(LayaAdvisor, "predict", lambda self, item: prediction())
