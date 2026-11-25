import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from scripts import e23_privacy


@pytest.mark.asyncio
async def test_journal_commits_before_db_erasure_and_replays_after_failure(tmp_path: Path) -> None:
    user = uuid4()
    path = tmp_path / "erasures.sqlite3"
    stream = e23_privacy.initialize(path)

    async def unavailable(ids: tuple[UUID, ...], *, expire: bool) -> dict[str, int]:
        assert not expire
        assert ids == (user,)
        assert e23_privacy.snapshot(path, stream=stream, through=1) == (user,)
        raise RuntimeError("unavailable")

    with pytest.raises(RuntimeError, match="unavailable"):
        await e23_privacy.erase(path, user, unavailable)

    async def restored(ids: tuple[UUID, ...], *, expire: bool) -> dict[str, int]:
        assert expire
        assert ids == (user,)
        return {"events": 1}

    assert await e23_privacy.replay(path, stream, 1, restored) == {"events": 1}


def test_journal_rejects_wrong_checkpoint_missing_and_public_paths(tmp_path: Path) -> None:
    path = tmp_path / "erasures.sqlite3"
    stream = e23_privacy.initialize(path)
    assert e23_privacy.snapshot(path, stream=stream, through=0) == ()
    with pytest.raises(ValueError):
        e23_privacy.snapshot(path, stream=uuid4(), through=0)
    with pytest.raises(ValueError):
        e23_privacy.snapshot(path, stream=stream, through=1)
    with pytest.raises(ValueError):
        e23_privacy.snapshot(tmp_path / "missing", stream=stream, through=0)
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(ValueError):
        e23_privacy.snapshot(link, stream=stream, through=0)
    path.chmod(0o644)
    with pytest.raises(ValueError):
        e23_privacy.snapshot(path, stream=stream, through=0)


def test_managed_backup_rotation_only_applies_to_expired_private_dumps(tmp_path: Path) -> None:
    old = tmp_path / "e23-20261026T120000Z.dump"
    fresh = tmp_path / "e23-20261026T120001Z.dump"
    for file in (old, fresh):
        file.touch(mode=0o600)
    now = datetime(2026, 11, 25, 12, tzinfo=UTC)
    assert e23_privacy.prune_backups(tmp_path, now=now) == 1
    assert old.exists()
    foreign = tmp_path / "foreign.dump"
    foreign.symlink_to(old)
    with pytest.raises(ValueError):
        e23_privacy.prune_backups(tmp_path, now=now, apply=True)
    assert old.exists()
    foreign.unlink()
    assert e23_privacy.prune_backups(tmp_path, now=now, apply=True) == 1
    assert not old.exists()
    assert fresh.exists()


def test_backup_validation_uses_locked_directory_after_path_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spool, renamed = tmp_path / "spool", tmp_path / "moved"
    spool.mkdir(mode=0o700)
    name = "e23-20261026T120000Z.dump"
    unrelated = tmp_path / "outside"
    unrelated.touch(mode=0o600)
    (spool / name).symlink_to(unrelated)
    listdir = os.listdir

    def replace_path(fd: int) -> list[str]:
        spool.rename(renamed)
        spool.mkdir(mode=0o700)
        (spool / name).touch(mode=0o600)
        return listdir(fd)

    monkeypatch.setattr(os, "listdir", replace_path)
    with pytest.raises(ValueError, match="private"):
        e23_privacy.prune_backups(spool, now=datetime(2026, 11, 25, 12, tzinfo=UTC), apply=True)
    assert (renamed / name).is_symlink()
    assert (spool / name).is_file()
    assert unrelated.is_file()
