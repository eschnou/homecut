"""The library end to end on a generated folder: small copies, measuring, takes,
describing (mock), marks, undo."""

from __future__ import annotations

import pytest
from conftest import needs_ffmpeg

from homecut import analysis, scoring
from homecut.models import Asset, Describe, Look, Mark
from homecut.ops import OpError

pytestmark = needs_ffmpeg


async def made(studio, footage) -> str:
    pid = studio.create_project("Trip", str(footage)).film.id
    await studio.jobs.wait_idle(60)
    return pid


def named(studio, pid) -> dict:
    return {a.name: a for a in studio.library(pid)}


async def test_a_new_film_is_scanned_and_measured(studio, footage):
    pid = await made(studio, footage)
    assert [j.status for j in studio.jobs.list()] == ["done"] * 4, [(j.kind, j.error) for j in studio.jobs.list()]
    view = studio.view(pid)
    assert (view.stats.total, view.stats.photos, view.stats.days) == (10, 8, ["2026-06-13", "2026-06-14"])
    steps = {s.step: s for s in view.stats.steps}
    assert steps["previews"].done == steps["previews"].total == 10
    assert steps["look"].done == 10 and steps["speech"].total == 1 and steps["describe"].done == 0

    a = named(studio, pid)
    project_dir = studio.project_dir(pid)
    for item in a.values():
        assert not item.errors, (item.name, item.errors)
        assert (project_dir / item.media.thumb).is_file() and (project_dir / item.media.preview).is_file()
    clip = a["PXL_20260614_100000000.mp4"]
    assert (project_dir / clip.media.proxy).is_file() and (project_dir / clip.media.sheet).is_file()
    assert clip.look.steadiness == "fixed", "a test card does not move"
    assert a["PXL_20260613_120000000.jpg"].look.sharpness > 0
    # The folder itself was only read.
    assert sorted(p.name for p in footage.iterdir() if not p.name.startswith(".")) == sorted(
        [*a, "notes.txt"])


async def test_two_takes_make_a_group_and_the_sharp_one_wins(studio, footage):
    a = named(studio, await made(studio, footage))
    sharp, soft = a["PXL_20260613_081000000.jpg"], a["PXL_20260613_081004000.jpg"]
    assert sharp.group and sharp.group == soft.group and sharp.group_size == 2
    assert sharp.group_best and not soft.group_best
    assert sharp.score > soft.score
    assert ("another take of the same picture (2 in all)", -25) in [tuple(p) for p in soft.score_parts]
    assert a["PXL_20260613_120000000.jpg"].group is None and a["PXL_20260613_120000000.jpg"].group_best


async def test_describe_skips_what_will_not_be_shown(studio, footage):
    pid = await made(studio, footage)
    studio.analyse(pid, ["describe"])
    await studio.jobs.wait_idle(60)
    a = named(studio, pid)
    assert a["PXL_20260613_081000000.jpg"].describe.caption
    assert a["PXL_20260613_081004000.jpg"].describe is None, "the weaker take is not worth the model's time"
    assert a["IMG_0007.MOV"].describe is None, "a Live Photo's clip is described through its photo"
    status = next(s for s in studio.view(pid).stats.steps if s.step == "describe")
    assert status.done == status.total == 8 and status.failed == 0
    # Asked for by name, even the weaker take is described.
    studio.analyse(pid, ["describe"], ids=[a["PXL_20260613_081004000.jpg"].id])
    await studio.jobs.wait_idle(60)
    assert named(studio, pid)["PXL_20260613_081004000.jpg"].describe is not None


async def test_marks_undo_and_persistence(studio, footage, settings):
    pid = await made(studio, footage)
    a = named(studio, pid)
    keep, drop = a["PXL_20260613_120000000.jpg"].id, a["20260613_183000.jpg"].id
    studio.apply_op(pid, "mark", {"ids": [keep], "pick": "keep", "note": "the good one"})
    studio.apply_op(pid, "mark", {"ids": [drop], "pick": "drop"})
    a = {x.id: x for x in studio.library(pid)}
    assert (a[keep].pick, a[keep].score, a[keep].note) == ("keep", 100, "the good one")
    assert (a[drop].pick, a[drop].score) == ("drop", 0)

    assert studio.undo(pid).can_redo
    assert {x.id: x for x in studio.library(pid)}[drop].pick is None
    studio.redo(pid)
    studio.apply_op(pid, "mark", {"ids": [keep], "pick": "none"})
    assert {x.id: x for x in studio.library(pid)}[keep].note == "the good one", "clearing the pick keeps the note"

    with pytest.raises(OpError):
        studio.apply_op(pid, "mark", {"ids": ["nope"], "pick": "keep"})

    # Everything is on disk: another process sees the same film.
    from homecut.pipeline import Studio

    await studio.stop()
    again = Studio(settings)
    b = {x.id: x for x in again.library(pid)}
    assert b[drop].pick == "drop" and b[keep].media and b[keep].look
    assert (again.project_dir(pid) / "film.yaml").is_file() and (again.project_dir(pid) / "library.json").is_file()


async def test_a_second_run_does_nothing(studio, footage):
    pid = await made(studio, footage)
    before = {a.id: a.media.thumb for a in studio.library(pid)}
    jobs = studio.analyse(pid, ["scan", "previews", "look"])
    await studio.jobs.wait_idle(60)
    assert all(studio.jobs.get(j.id).message in ("Nothing to do",) or j.kind == "scan" for j in jobs), [
        (j.kind, studio.jobs.get(j.id).message) for j in jobs]
    assert before == {a.id: a.media.thumb for a in studio.library(pid)}


def photo(i: int, at: str, dhash: str, sharpness: float, **kw) -> Asset:
    return Asset(id=f"a{i}", label=f"P{i:03d}", kind="photo", path=f"/{i}.jpg", name=f"{i}.jpg", source="s",
                 taken_at=at, time_precision="second", look=Look(brightness=120, dhash=dhash, sharpness=sharpness), **kw)


def test_grouping_rules():
    same, near, far = "ffff0000ffff0000", "ffff0000ffff00ff", "0123456789abcdef"
    items = [
        photo(1, "2026-06-13T10:00:00", same, 500),
        photo(2, "2026-06-13T10:00:10", near, 900),        # 8 bits away, 10 s later: a second take
        photo(3, "2026-06-13T10:00:20", far, 900),         # another picture
        photo(4, "2026-06-13T10:30:00", "ffff0000ffffff00", 900),  # looks alike, half an hour later: not a take
        photo(5, "2026-06-14T18:00:00", same, 300, edited=True),  # the same picture saved again, any time
    ]
    analysis.group_photos(items)
    g = {a.id: a for a in items}
    assert g["a1"].group and g["a1"].group == g["a2"].group == g["a5"].group
    assert g["a3"].group is None and g["a4"].group is None
    assert [a.id for a in items if a.group and a.group_best] == ["a2"]


def test_score_is_a_sum_anyone_can_read():
    a = photo(1, "2026-06-13T10:00:00", "0" * 16, 800)
    total, parts = scoring.score(a, None, 800)
    assert total == sum(p for _, p in parts) and parts[0][1] == 50, "not described: taken as average"
    a.describe = Describe(caption="x", interest=5, people=3, issues=["blurry"])
    total, parts = scoring.score(a, None, 800)
    assert total == 88 + 5 - 8 == sum(p for _, p in parts)
    assert scoring.score(a, Mark(pick="drop"), 800)[0] == 0
    assert scoring.score(a, Mark(pick="keep"), 800)[0] == 100


class Flaky:
    """A model that answers twice, then has no memory left."""

    def __init__(self) -> None:
        self.calls = 0

    async def describe(self, asset, project_dir, language=""):
        from homecut.media import ModelUnavailable

        self.calls += 1
        if self.calls > 2:
            raise ModelUnavailable("The language model has no memory left to work with.")
        return Describe(caption=f"Seen {asset.name}", interest=3)


async def test_a_model_that_gives_up_stops_the_job_and_blames_no_item(studio, footage):
    pid = await made(studio, footage)
    studio.describer = Flaky()
    job = studio.analyse(pid, ["describe"])[0]
    await studio.jobs.wait_idle(60)
    job = studio.jobs.get(job.id)
    assert job.status == "failed" and "no memory left" in job.error
    assert studio.describer.calls == 3, "it stops at the first refusal instead of trying every item"
    items = studio.library(pid)
    assert sum(1 for a in items if a.describe) == 2 and not any("describe" in a.errors for a in items)
    # Run again with a model that works: it carries on with the rest only.
    from homecut.describe import MockDescriber

    studio.describer = MockDescriber()
    studio.analyse(pid, ["describe"])
    await studio.jobs.wait_idle(60)
    captions = [a.describe.caption for a in studio.library(pid) if a.describe]
    assert len(captions) == 8 and sum(c.startswith("Seen") for c in captions) == 2
