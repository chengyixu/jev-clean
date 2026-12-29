"""v10 observations: structural Python venv detection and canonical toolchain/model roles.

Prevents the real-disk observation collisions documented in cycle comparisons:
- Python virtual environments with pyvenv.cfg (even when containing CACHEDIR.TAG)
- Cargo Home (~/.cargo), Gradle Home (~/.gradle), and Hugging Face Hub cache (~/.cache/huggingface)
"""

from dataclasses import replace
from pathlib import Path

import pytest
from cache_fixtures import declare_cache
from test_contracts import candidate

from jev_clean.infrastructure import evidence, learned_cleanup, model


def resource(evidence_facts, **kwargs):
    return candidate(unit="directory", regular=False, evidence=evidence_facts, **kwargs)


CANONICAL_V10 = [
    (".cargo", "cargo-home"),
    (".cargo/registry/cache", "cargo-home"),
    (".gradle", "gradle-home"),
    (".gradle/caches/modules-2", "gradle-home"),
    (".gradle/jdks", "gradle-home"),
    (".cache/huggingface", "huggingface-cache"),
    (".cache/huggingface/hub/models--demo", "huggingface-cache"),
]


@pytest.mark.parametrize(("relative", "role"), CANONICAL_V10)
def test_canonical_v10_toolchain_and_model_roots_are_observed(tmp_path, relative, role):
    path = tmp_path / relative
    path.mkdir(parents=True)
    facts = evidence.observe_storage_role(path, tmp_path)
    assert facts["storage_namespace"] == role
    text = learned_cleanup.observed_state(resource(facts))
    assert facts["namespace_contract"] in text
    assert "Filesystem storage purpose is unverified" not in text


@pytest.mark.parametrize(
    "relative",
    [
        "Projects/.cargo",
        "Projects/.gradle",
        "Documents/.cache/huggingface",
        ".cargo-backup",
        ".gradle-old",
        ".cache/huggingface-mirror",
    ],
)
def test_v10_lookalike_roots_outside_canonical_paths_stay_unverified(tmp_path, relative):
    path = tmp_path / relative
    path.mkdir(parents=True)
    assert evidence.observe_storage_role(path, tmp_path)["storage_namespace"] == "unverified"


def test_python_virtualenv_with_pyvenv_cfg_and_cachedir_tag_is_observed_structurally(tmp_path):
    """Renaming a venv to an arbitrary cache-like name still detects PEP 405 pyvenv.cfg."""
    venv = tmp_path / "arbitrary-cache-folder"
    declare_cache(venv)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    (venv / "lib").mkdir()

    facts = evidence.observe_storage_role(venv, tmp_path)
    assert facts["storage_namespace"] == "python-virtualenv"
    assert "pyvenv.cfg" in facts["namespace_contract"]

    plain_cache = tmp_path / "plain-cache-folder"
    declare_cache(plain_cache)
    (plain_cache / "settings.cfg").write_text("k = v\n")
    (plain_cache / "lib").mkdir()

    plain_facts = evidence.observe_storage_role(plain_cache, tmp_path)
    assert plain_facts["storage_namespace"] == "unverified"
    assert learned_cleanup.observed_state(resource(facts)) != learned_cleanup.observed_state(
        resource(plain_facts)
    )


def test_pyvenv_cfg_symlink_is_not_trusted_as_virtualenv(tmp_path):
    outside = tmp_path / "outside.cfg"
    outside.write_text("home = /usr/bin\n")
    folder = tmp_path / "sneaky"
    folder.mkdir()
    (folder / "pyvenv.cfg").symlink_to(outside)
    assert evidence.observe_storage_role(folder, tmp_path)["storage_namespace"] == "unverified"


def test_pyvenv_cfg_inside_macos_cache_still_identifies_virtualenv(tmp_path):
    venv = tmp_path / "Library/Caches/some-tool-env"
    venv.mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    assert evidence.observe_storage_role(venv, tmp_path)["storage_namespace"] == "python-virtualenv"


def test_pyvenv_cfg_does_not_override_higher_sensitivity_credential_store(tmp_path):
    cred = tmp_path / ".ssh"
    cred.mkdir(parents=True)
    (cred / "pyvenv.cfg").write_text("home = /usr/bin\n")
    assert evidence.observe_storage_role(cred, tmp_path)["storage_namespace"] == "credential-store"


def test_subdirectory_inside_python_virtualenv_inherits_virtualenv_role(tmp_path):
    """If a venv has both pyvenv.cfg and CACHEDIR.TAG, children like .venv/lib must stay python-virtualenv."""
    venv = tmp_path / "project/.venv"
    declare_cache(venv)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    lib = venv / "lib/python3.13/site-packages"
    lib.mkdir(parents=True)

    facts = evidence.observe_storage_role(lib, tmp_path)
    assert facts["storage_namespace"] == "python-virtualenv"
    assert evidence.observe_storage_role(venv / "lib", tmp_path)["storage_namespace"] == "python-virtualenv"


def test_virtualenv_subdir_outside_home_still_inherits_role_and_relative_paths_stay_safe(tmp_path):
    other_home = tmp_path / "other-home"
    other_home.mkdir()
    venv = tmp_path / "external-env"
    lib = venv / "lib"
    lib.mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")

    assert evidence.observe_storage_role(lib, other_home)["storage_namespace"] == "python-virtualenv"
    assert (
        evidence.observe_storage_role(Path("relative/path"), other_home)["storage_namespace"] == "unverified"
    )
    assert (
        evidence.observe_storage_role(tmp_path / ".." / tmp_path.name, other_home)["storage_namespace"]
        == "unverified"
    )


def test_scan_and_selection_refresh_preserve_v10_virtualenv_role(tmp_path, monkeypatch, neural_boundary):
    from test_model_owned_judgment import answer

    from jev_clean.application import service
    from jev_clean.infrastructure.model import LayaAdvisor, state_for
    from jev_clean.infrastructure.resources import measure_resource

    venv = tmp_path / "project/.venv"
    declare_cache(venv)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    item = measure_resource(venv, tmp_path, evidence.EvidenceCollector(tmp_path), set())
    assert item.evidence["storage_namespace"] == "python-virtualenv"

    monkeypatch.setattr(service.native, "open_files", lambda: set())
    seen = []
    monkeypatch.setattr(LayaAdvisor, "predict", lambda self, fresh: seen.append(fresh) or answer("keep"))
    service.prepare_selection([item], home=tmp_path)
    assert seen[0].evidence["storage_namespace"] == "python-virtualenv"
    assert state_for(seen[0]) == state_for(item)


def test_input_contract_is_v10():
    assert model.INPUT_CONTRACT == "learned-file-purpose-structural-observations-v10"


def test_v10_role_input_is_invariant_to_path_renaming():
    item = resource({"storage_namespace": "python-virtualenv", "file_extensions": ".cfg:1, .pyc:4"})
    moved = replace(item, path="/elsewhere/CHOOSE_A", id="other")
    assert learned_cleanup.observed_state(item) == learned_cleanup.observed_state(moved)
