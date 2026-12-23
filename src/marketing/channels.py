"""What each platform accepts, and how a text for it is written.

Ported from the content pipeline of VyomQuant Growth OS (``llm.PLATFORM_SPECS``,
``media.PLATFORM_SPECS``, ``qr.tracked_url``), without its crypto rules. The
limits are the platforms' own and change: a refusal on the platform means an
entry here is out of date.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode

from src.marketing.models import Format


@dataclass(frozen=True)
class Channel:
    key: str
    label: str
    limit: int
    #: What to write, for the language model and for the person.
    how: str
    formats: tuple[Format, ...] = (Format.POST,)
    tags: int = 3


_CAROUSEL = (Format.POST, Format.CAROUSEL)
_ALL = (
    Channel("linkedin", "LinkedIn", 3000,
            "One post under 1300 characters in the first person, short paragraphs, one lesson or "
            "observation, and a question at the end. No hype.", _CAROUSEL),
    Channel("x", "X", 280, "One post with one concrete point.", tags=2),
    Channel("facebook", "Facebook", 5000, "One page post under 600 characters.", _CAROUSEL),
    Channel("instagram", "Instagram", 2200,
            "A caption whose first line makes the point. It needs an image or a carousel.",
            _CAROUSEL, tags=5),
    Channel("threads", "Threads", 500, "One conversational post."),
    Channel("telegram", "Telegram channel", 4096, "One update under 900 characters.", tags=0),
    Channel("whatsapp", "WhatsApp channel", 4096, "One update under 500 characters.", tags=0),
    Channel("google_business", "Google Business Profile", 1500,
            "One plain update with one call to action.", tags=0),
    Channel("youtube", "YouTube", 12_000,
            "A script of two to four minutes: a clear opening, one idea per scene, what is on "
            "screen, and what is said.", (Format.VIDEO_SCRIPT,)),
    Channel("youtube_short", "YouTube Short or Reel", 4000,
            "A script of 45 to 60 seconds: the point in the first two seconds, then four to six "
            "scenes with what is on screen and what is said.", (Format.VIDEO_SCRIPT,)),
    Channel("blog", "Company blog", 20_000,
            "An article of 600 to 900 words in Markdown: a real problem, how it is dealt with "
            "today, honest limits, and what comes next.", (Format.ARTICLE,), tags=0),
    Channel("medium", "Medium", 20_000,
            "An article of 600 to 900 words in Markdown, saying who wrote it.",
            (Format.ARTICLE,), tags=0),
)  # fmt: skip
CHANNELS: dict[str, Channel] = {c.key: c for c in _ALL}

_SLIDES = (
    "Four to eight slides. The first makes the point, each of the next has one idea in at most "
    "25 words, and the last says what to do. The caption is under 600 characters."
)


def how(channel: str, fmt: Format) -> str:
    """How to write this format for this platform."""
    return _SLIDES if fmt == Format.CAROUSEL else CHANNELS[channel].how


ANGLES: dict[str, str] = {
    "educational": "Teach one useful idea with a concrete example.",
    "problem": "Describe one problem the audience has, and what it costs them.",
    "how_it_works": "Explain step by step how something is done.",
    "comparison": "Compare two ways of doing something fairly, with the drawbacks of both.",
    "myth": "Correct a common misunderstanding, with a clear explanation.",
    "founder": "What we tried, why, and what we learned. Honest and specific.",
    "product": "One thing the product does, and who it is for. Only verified claims.",
    "news": "Something that has happened at the company, with its date.",
}

#: The most outputs one brief may ask for.
MAX_OUTPUTS = 24


def slots(formats: list[str], channels: list[str]) -> list[tuple[Format, str]]:
    """One output for each chosen format on each chosen platform that takes it."""
    wanted = [Format(f) for f in dict.fromkeys(formats)]
    return [
        (fmt, key)
        for key in dict.fromkeys(channels)
        for fmt in CHANNELS[key].formats
        if fmt in wanted
    ]


def tracked(link: str, channel: str, run_id: int) -> str:
    """The link with tags, so website statistics show which post a visit came from."""
    base, hash_, fragment = link.partition("#")
    tags = urlencode(
        {"utm_source": channel, "utm_medium": "content", "utm_campaign": f"content-{run_id}"}
    )
    return f"{base}{'&' if '?' in base else '?'}{tags}{hash_}{fragment}"
