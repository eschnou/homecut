"""The editor: a model that researches the library and proposes a cut (scripted here)."""

from __future__ import annotations

from test_story import item, needs_ffmpeg, trip

from homecut import moments, story
from homecut.agent import editor
from homecut.agent.testing import ScriptedLLM, tool_call
from homecut.models import Brief, Film


def at(i: int, day: int, clock: str) -> object:
    v = item(i, "photo", day, 0, 70)
    v.taken_at = f"2026-06-{day:02d}T{clock}:00"
    return v


def test_moments_follow_pauses_and_days():
    views = [at(i, 13, c) for i, c in enumerate(("10:00", "10:03", "10:07", "11:40", "11:42", "21:40"))]
    views += [at(10, 14, "10:00")]
    found = moments.find(views)
    assert [len(m.items) for m in found] == [3, 2, 1, 1] and [m.id for m in found][:2] == ["M01", "M02"]
    assert found[0].day == found[2].day != found[3].day


def test_a_plan_becomes_a_cut_or_says_what_is_wrong():
    views = trip()
    film = Film(id="t", brief=Brief(duration_s=60, material="mix_photos"))
    pool = sorted(story.candidates(views, "any"), key=lambda v: -v.score)
    labels = [v.label for v in pool]
    made, problems, remarks = story.compose(film, views, [
        {"name": "Arriving", "title": "The trip", "items": labels[:9]},
        {"name": "The rest", "items": labels[9:16]},
    ])
    assert not problems, problems
    assert any("Not where they happened" in r for r in remarks)  # the best first is not the order of the days
    in_time = sorted(labels[:16], key=lambda label: next(v.taken_at for v in pool if v.label == label))
    _, _, remarks = story.compose(film, views, [{"name": "All", "items": [in_time[-1], *in_time[:-1]]}])
    assert not any("happened" in r for r in remarks)  # a film may open on a picture from later
    assert [s.title for s in made.sections] == ["Arriving", "The rest"]
    assert made.sections[0].shots[0].title == "The trip" and made.sections[1].shots[0].title is None
    assert abs(made.duration("picture") - 60) <= 60 * story.LENGTH_SLACK

    _, problems, _ = story.compose(film, views, [{"name": "One", "items": [labels[0], "P999", labels[0]]}])
    text = " ".join(problems)
    assert "no item P999" in text and "already in" in text and "add about" in text
    _, problems, _ = story.compose(film, views, [{"name": "All", "items": labels}])
    assert any("take out about" in p for p in problems)


async def test_the_editor_looks_then_proposes_and_corrects():
    views = trip()
    film = Film(id="t", title="Trip", brief=Brief(duration_s=60, material="mix_photos"))
    pool = sorted(story.candidates(views, "any"), key=lambda v: -v.score)
    labels = [v.label for v in pool]
    plan = {"title": "Our trip", "idea": "Two days.", "chapters": [
        {"name": "Day one", "title": "Our trip", "why": "It opens.", "items": labels[:9]},
        {"name": "Day two", "why": "It ends.", "items": labels[9:16]}]}
    too_long = {**plan, "chapters": [{"name": "Everything", "items": labels}]}
    llm = ScriptedLLM([
        {"thinking": "Let me look.", "tool_calls": [tool_call("open_moments", {"ids": ["M01", "M99"]}),
                                                    tool_call("search", {"words": "nothing-like-this"})]},
        {"tool_calls": [tool_call("propose_cut", too_long)]},
        {"tool_calls": [tool_call("propose_cut", plan)]},  # holds, but not in the order of the days: held back once
        {"tool_calls": [tool_call("propose_cut", plan)]},  # said again: meant
        {"text": "A film of two days."},
    ])
    seen: list[dict] = []
    out = await editor.propose(film, views, llm, on_event=seen.append)
    assert out.accepted and out.note == "A film of two days." and out.rounds == 5
    assert [t["name"] for t in out.tools] == ["open_moments", "search", "propose_cut", "propose_cut", "propose_cut"]
    assert [t["ok"] for t in out.tools] == [True, True, False, False, True]
    assert any("Not where they happened" in r for r in out.remarks)
    assert out.story is not None and len(out.story.sections) == 2 and out.chapters[0]["why"] == "It opens."
    first = llm.requests[0]["messages"]
    assert "M01" in first[1]["content"] and "about 1 minutes" in first[1]["content"]
    answers = [m["content"] for m in llm.requests[1]["messages"] if m["role"] == "tool"]
    assert "score" in answers[0] and "no such moment" in answers[0]
    refused = [m["content"] for m in llm.requests[2]["messages"] if m["role"] == "tool"][-1]
    assert "take out about" in refused
    held = [m["content"] for m in llm.requests[3]["messages"] if m["role"] == "tool"][-1]
    assert "It holds, but it can be better" in held and "Not where they happened" in held
    assert first[1]["content"].count("in the film") >= 2  # the map shows each moment's best items
    assert any(e["event"] == "tool" for e in seen) and any(e["event"] == "thinking" for e in seen)


async def test_an_editor_that_never_gets_it_right_still_hands_over_its_best():
    views = trip()
    film = Film(id="t", brief=Brief(duration_s=60))
    bad = {"title": "x", "idea": "y", "chapters": [{"name": "One", "items": ["P999"]}]}
    llm = ScriptedLLM([{"tool_calls": [tool_call("propose_cut", bad)]}] * editor.MAX_PROPOSALS + [{"text": "Sorry."}])
    out = await editor.propose(film, views, llm)
    assert not out.accepted and out.problems and out.note == "Sorry."


@needs_ffmpeg
async def test_the_editor_cuts_the_film_as_a_job(studio, footage):
    pid = studio.create_project("Trip", str(footage)).film.id
    await studio.jobs.wait_idle(60)
    studio.apply_op(pid, "update_brief", {"duration_s": 10, "shape": "story", "about": "More of day two.",
                                          "settled": True})
    pool = sorted(story.candidates(studio.library(pid), "any"), key=lambda v: (v.taken_at or "", v.label))
    labels = [v.label for v in pool]
    plan = {"title": "Trip", "idea": "Two days away.", "chapters": [
        {"name": "Setting off", "title": "Trip", "why": "It opens.", "items": labels[:2]},
        {"name": "The last morning", "why": "It ends.", "items": labels[2:4]}]}
    studio.editor_llm = ScriptedLLM([{"tool_calls": [tool_call("propose_cut", plan)]}, {"text": "Done."}])
    job = studio.edit_story(pid)
    assert job.kind == "cut"
    await studio.jobs.wait_idle(30)
    assert job.status == "done", job.error
    made = studio.view(pid).film.story
    assert made.idea == "Two days away." and [s.title for s in made.sections] == ["Setting off", "The last morning"]
    assert made.sections[0].note == "It opens." and made.sections[0].shots[0].title == "Trip"
    assert "More of day two." in studio.editor_llm.requests[0]["messages"][1]["content"]
    assert studio.undo(pid).film.story is None or not studio.view(pid).film.story.sections  # one step to undo

    # A plan that never holds leaves the film alone and says why.
    bad = {"title": "x", "idea": "y", "chapters": [{"name": "One", "items": ["P999"]}]}
    studio.editor_llm = ScriptedLLM([{"tool_calls": [tool_call("propose_cut", bad)]}] * editor.MAX_PROPOSALS
                                    + [{"text": "Sorry."}])
    job = studio.edit_story(pid)
    await studio.jobs.wait_idle(30)
    assert job.status == "failed" and "did not reach a cut" in job.error and "P999" in job.error
