"""Owner prune is a real cleanup action. It does not add bytes to the file total."""

from test_whole_disk_scope import Model

from jev_clean.application.resources import investigate_resources
from jev_clean.infrastructure import owner_tools


def test_owner_actions_live_in_advisories_not_default_file_plan(tmp_path, monkeypatch):
    root = tmp_path / "scope"
    cache = root / "cache"
    cache.mkdir(parents=True)
    (cache / "artifact.bin").write_bytes(b"synthetic")
    monkeypatch.setattr(
        owner_tools,
        "owner_observations",
        lambda: [
            {
                "owner": "uv",
                "path": str(cache),
                "state": "verified owner fact",
                "active": False,
                "argv": ["/installed/uv", "cache", "prune"],
            }
        ],
    )
    result = investigate_resources(
        tmp_path, Model(), "clean", roots=[root], state_dir=tmp_path / "state", open_paths=set()
    )
    owners = [c for c in result.candidates if c.operation == "owner_prune"]
    assert len(owners) == 1 and owners[0].selectable and owners[0].owner_tool == "uv"
    assert len(result.stats["owner_advisories"]) == 1
    assert result.stats["owner_advisories"][0]["owner"] == "uv"
    assert result.stats["approved_candidate_bytes"] == 0
    assert result.stats["approved"] == 0
