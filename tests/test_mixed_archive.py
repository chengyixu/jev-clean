"""One archive inside a mixed folder is its own file. The folder is not."""

from test_whole_disk_scope import Model

from jev_clean.application.resources import investigate_resources
from jev_clean.domain.policy import MIXED_ARCHIVE_ISSUE


def test_mixed_folder_offers_the_archive_file_and_blocks_the_directory(tmp_path):
    scope = tmp_path / "scope"
    folder = scope / "staging"
    folder.mkdir(parents=True)
    (folder / "notes.txt").write_bytes(b"keep")
    archive = folder / "toolchain.tar.gz"
    archive.write_bytes(b"bytes")
    result = investigate_resources(
        tmp_path, Model(), "clean", roots=[scope], state_dir=tmp_path / "state", open_paths=set()
    )
    by_path = {item.path: item for item in result.candidates}
    assert str(archive) in by_path
    assert by_path[str(archive)].unit == "file"
    assert by_path[str(archive)].selectable
    assert str(folder) in by_path
    assert not by_path[str(folder)].selectable
    assert by_path[str(folder)].execution_issue == MIXED_ARCHIVE_ISSUE
    assert (folder / "notes.txt").exists()


def test_a_directory_of_only_archives_stays_one_resource(tmp_path):
    scope = tmp_path / "scope"
    folder = scope / "archives"
    folder.mkdir(parents=True)
    (folder / "one.gz").write_bytes(b"a")
    (folder / "two.bz2").write_bytes(b"b")
    result = investigate_resources(
        tmp_path, Model(), "clean", roots=[scope], state_dir=tmp_path / "state", open_paths=set()
    )
    assert [item.path for item in result.candidates] == [str(folder)]
    assert result.candidates[0].selectable
