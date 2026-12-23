"""Marketing text without a database: what goes where, what is stopped, how slides look."""

import io

import pytest
from PIL import Image

from src.marketing.channels import CHANNELS, slots, tracked
from src.marketing.checks import check
from src.marketing.models import ContentRun, Format
from src.marketing.slides import SIZE, THEMES, SlideError, render
from src.marketing.text import first_draft, read_carousel

COMPANY = {
    "name": "Example Robotics", "product": "painting drones", "sectors": ["drones", "Painting"],
    "claims": ["Weighs 9 kg"],
}  # fmt: skip


def brief(**values):
    start = {"id": 7, "topic": "Painting silos", "message": None, "points": [], "link": None,
             "call_to_action": None}  # fmt: skip
    return ContentRun(**(start | values))


def look(text, fmt=Format.POST, channel="linkedin", facts=(), links=()):
    return check(text, fmt=fmt, channel=channel, facts=list(facts), links=list(links))


def fact(text, kind="company", checked=True):
    return {"text": text, "checked": checked, "kind": kind}


def test_each_format_goes_only_where_it_is_taken():
    made = slots(["post", "article", "post"], ["linkedin", "blog", "youtube"])
    assert made == [(Format.POST, "linkedin"), (Format.ARTICLE, "blog")]


def test_links_say_which_post_a_visit_came_from():
    assert tracked("https://a.example/p?x=1#top", "x", 7) == (
        "https://a.example/p?x=1&utm_source=x&utm_medium=content&utm_campaign=content-7#top"
    )


@pytest.mark.parametrize(
    "words, why",
    [
        ("We guarantee results", "promise"),
        ("Zero accidents on every site", "promise"),
        ("Our certified drone", "verified fact"),
        ("Our customers love it", "verified fact"),
        ("Hello [Say what you do]", "Fill in"),
        ("x" * 3001, "takes 3000"),
        ("  ", "no text"),
    ],
)
def test_some_words_stop_a_text(words, why):
    assert why in " ".join(look(words).problems)


def test_a_verified_claim_allows_what_it_says_and_a_denial_claims_nothing():
    assert look("Our certified drone", facts=[fact("Certified by the maker")]).problems == []
    assert look("Our certified drone", facts=[fact("Certified", checked=False)]).problems
    # Someone else's certificate is not ours.
    assert look("Our certified drone", facts=[fact("Certified ropes", kind="point")]).problems
    assert look("We are not certified yet").problems == []
    assert look("Not cheap. Our certified drone").problems


def test_figures_and_links_need_a_source():
    text = "Scene 1\nSaves 40% of 1,200 hours. See https://b.example/x."
    found = look(text, facts=[fact("1200 hours", kind="point")])
    assert found.problems == []
    assert found.warnings == [
        "No checked source for these figures: 40", "Check this link: https://b.example/x",
    ]  # fmt: skip
    assert look("Model X4 and HD2K").warnings == []
    assert look("See https://b.example/x", links=["https://b.example/x/"]).warnings == []


def test_raising_money_in_public_needs_a_lawyer():
    assert "lawyer" in look("We are raising a seed round").warnings[0]


@pytest.mark.parametrize("channel", CHANNELS)
def test_first_drafts_fit_and_use_only_what_was_given(channel):
    run = brief(
        message="Ropes put people at risk.",
        points=[{"text": f"Point number {'abc'[n]} " + "word " * 60} for n in range(3)],
        link="https://a.example",
    )
    for fmt in CHANNELS[channel].formats:
        text = first_draft(run, fmt, channel, COMPANY)
        found = look(text, fmt, channel, [fact("Weighs 9 kg")], [tracked(run.link, channel, 7)])
        assert found.problems == [], text
        assert found.warnings == [], text


def test_a_draft_from_a_topic_alone_must_be_filled_in():
    for channel, fmt in (("x", "post"), ("blog", "article"), ("instagram", "carousel")):
        text = first_draft(brief(), Format(fmt), channel, COMPANY)
        assert any("Fill in" in p for p in look(text, Format(fmt), channel).problems)


def test_a_carousel_is_read_from_its_text():
    slides, caption = read_carousel(
        "## One\nPlain\n\n## 9 kg\n- light\n- small\n\nCaption:\nHello\n#Drones"
    )
    assert slides == [
        {"heading": "One", "items": [], "text": "Plain"},
        {"heading": "9 kg", "items": ["light", "small"], "text": ""},
    ]
    assert caption == "Hello\n#Drones"


@pytest.mark.parametrize("theme", THEMES)
def test_slides_are_drawn_the_same_way_each_time(theme):
    slides, _ = read_carousel("## Cover\nText\n## 9 kg\n- a\n## Ask us\nToday\nCaption:\nHi")
    made = render(slides, theme=theme, brand="Example", link="https://a.example/x?utm=1")
    assert len(made) == 3
    assert all(Image.open(io.BytesIO(page)).size == SIZE for page in made)
    assert made == render(slides, theme=theme, brand="Example", link="https://a.example/x?utm=1")
    assert made != render(slides, theme=theme, brand="Example", stamp="DRAFT")


def test_a_slide_with_too_much_on_it_is_refused():
    slides = [{"heading": "A", "items": [], "text": "word " * 900}] * 2
    with pytest.raises(SlideError, match="Slide 1"):
        render(slides, theme="signal", brand="")
