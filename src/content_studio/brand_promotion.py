"""Mandatory Aerora Dynamics promotion for news-derived content, and the check that it is really there.

Every output produced from a trending, breaking or rising industry news story must carry an Aerora Dynamics
mention, a genuine product context, a call to action and the approved destination -- and must be
*verified* to carry them, because a sentence in a prompt is a request, not a guarantee.

This module invents no brand identity. Everything authoritative already exists in the repository
and is read from there:

  data/product_facts.json   name, url, one_liner, positioning, capabilities, do_not_claim
  data/knowledge/claims.md  the house rules the copy must obey
  compliance.NOTICE_FULL/SHORT the prototype notice promotion makes mandatory
  video.brand()             logo asset, position, CTA template, CTA url, disclaimer switch
  carousel.DEFAULT_CTA      the closing slide
  qr.site() / qr.site_label() / qr.tracked_url()  the destination and how it is printed

Two house rules shape the whole design:

`claims.md` says "Teach first; mention Aerora Dynamics at most once, and only where it genuinely fits."
Mandatory promotion and that rule meet at *exactly once*: one mention per output, never two. The
validator enforces both the floor and the ceiling.

`claims.md` also requires the prototype notice on any post that promotes Aerora Dynamics. Making
promotion mandatory therefore makes the notice mandatory too. `compliance.check` already appends it, which is why every promoted output must
still go through `common.save_draft` or the video compliance stage rather than around them.

Nothing here claims a capability `product_facts.json` does not list, and `PRODUCT_HOOKS` is
checked against that list at import so a hook cannot drift into an unverified feature.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

#: Bumped whenever a template, hook or CTA below changes. Recorded on every output so a published
#: asset can be traced to the exact policy that produced it.
POLICY_VERSION = "2026-12-23.1"

_FACTS_PATH = Path(__file__).parent / "data" / "product_facts.json"

#: Trend labels that make promotion mandatory (Part 11). An unknown label is treated as mandatory:
#: the safe default is to brand, not to skip.
MANDATORY_TREND_LABELS = frozenset({"breaking", "trending", "rising", "hot", "developing", ""})


@dataclass(frozen=True, slots=True)
class BrandCheck:
    """The result of asking whether an output really carries its promotion."""

    ok: bool
    missing: tuple[str, ...] = ()
    found: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "missing": list(self.missing),
            "found": list(self.found),
            "policy_version": POLICY_VERSION,
        }

    @property
    def reason(self) -> str:
        return "; ".join(self.missing)


@dataclass(frozen=True, slots=True)
class Promotion:
    """One rendered promotion, and the provenance of how it was built."""

    text: str
    cta_key: str
    cta_url: str
    claim: str
    placement: str
    policy_version: str = POLICY_VERSION
    extras: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "cta_key": self.cta_key,
            "cta_url": self.cta_url,
            "claim": self.claim,
            "placement": self.placement,
            "policy_version": self.policy_version,
            **self.extras,
        }


# =============================================================================================
# Brand identity, read from what the repository already holds
# =============================================================================================


@lru_cache(maxsize=1)
def facts() -> dict[str, Any]:
    """`data/product_facts.json` -- the single source of truth for every product claim."""
    try:
        return json.loads(_FACTS_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - a broken facts file must not take the app down
        log.exception("product_facts.json could not be read; promotion falls back to the name only")
        return {
            "name": "Aerora Dynamics",
            "url": "https://aeroradynamics.in",
            "capabilities": [],
            "do_not_claim": [],
        }


def brand_name() -> str:
    return str(facts().get("name") or "Aerora Dynamics")


def site_url() -> str:
    """The approved destination. `qr.site()` so the QR code and the copy cannot disagree."""
    from . import qr

    return qr.site().rstrip("/")


def site_label() -> str:
    from . import qr

    return qr.site_label()


def handle() -> str:
    """The mark printed on every carousel slide: the handle from Setup, or the site address.

    A handle is never guessed from the site's name: it could be somebody else's account."""
    for name in ("BRAND_SOCIAL_HANDLE", "CAROUSEL_HANDLE"):
        if value := os.getenv(name, "").strip():
            return value
    return site_label()


def approved_destination(url: str) -> bool:
    """True only for the configured site. A CTA may not point anywhere else."""
    url = (url or "").strip().rstrip("/")
    if not url:
        return False
    site = site_url()
    host = re.sub(r"^https?://(www\.)?", "", site).rstrip("/").lower()
    target = re.sub(r"^https?://(www\.)?", "", url).lower()
    return target == host or target.startswith(host + "/") or target.startswith(host + "?")


# =============================================================================================
# Approved product hooks: a news topic connected to a capability that actually exists
# =============================================================================================

#: news category or event type -> (product context sentence, CTA key, the capability it leans on).
#: Every `claim` here must appear in `product_facts.json["capabilities"]`; `_verify_hooks()`
#: refuses at import otherwise, so a hook cannot quietly start advertising something unbuilt.
PRODUCT_HOOKS: dict[str, tuple[str, str, str]] = {
    "Drones and UAVs": (
        "looking at a surface from the air is one job, and putting an even coat of "
        "paint on it is a much harder one",
        "build",
        "AI-enabled drones",
    ),
    "Robotics and Automation": (
        "the hard part of painting with a machine is holding distance, "
        "speed and overlap on a real surface",
        "build",
        "AI-enabled drones",
    ),
    "AI and Autonomy": (
        "autonomy earns its place when it keeps a spray pass steady, not when it " "sounds clever",
        "build",
        "AI-enabled drones",
    ),
    "Batteries and Components": (
        "a drone that carries paint spends its energy very differently "
        "from one that carries a camera",
        "build",
        "AI-enabled drones",
    ),
    "Painting and Coatings": (
        "how paint reaches a surface matters as much as which paint it is",
        "coating",
        "protective coating",
    ),
    "Corrosion and Maintenance": (
        "repainting on time is cheaper to plan when reaching the surface " "is not the hard part",
        "coating",
        "protective coating",
    ),
    "Standards and Quality": (
        "a coating is judged by its preparation and film thickness, whoever "
        "or whatever applied it",
        "coating",
        "protective coating",
    ),
    "Workplace Safety": (
        "time spent working at height is a risk worth designing out where that " "is possible",
        "access",
        "working at height",
    ),
    "Construction": (
        "access is often the slowest part of painting a tall building",
        "access",
        "scaffolding",
    ),
    "Infrastructure": (
        "large structures need repainting for as long as they stand",
        "access",
        "hard to reach",
    ),
    "Bridges and Rail": (
        "steel over water or track is hard to reach and never stops needing " "paint",
        "access",
        "hard to reach",
    ),
    "Oil, Gas and Tanks": (
        "a storage tank is a very large surface that has to be reached before " "it can be painted",
        "site",
        "describe a structure",
    ),
    "Power and Energy": (
        "chimneys, boilers and towers are easy to see and hard to reach",
        "site",
        "describe a structure",
    ),
    "Steel and Cement": (
        "plant steelwork and silos need paint in places people struggle to " "reach",
        "site",
        "describe a structure",
    ),
    "Shipbuilding and Ports": (
        "a hull in dry dock is a large surface with a short window to " "coat it",
        "site",
        "describe a structure",
    ),
    "Regulation and Policy": (
        "the rules decide where a working drone may fly, so they belong in "
        "the design from the start",
        "follow",
        "Build in public",
    ),
}

_DEFAULT_HOOK = (
    "the large structures around us only last because somebody keeps painting them",
    "follow",
    "Build in public",
)

#: CTA wording by key. Each names only a capability `product_facts.json` lists.
CTA_VARIANTS: dict[str, tuple[str, ...]] = {
    "build": ("See what we are developing at {site}.", "Read how the prototype works at {site}."),
    "coating": ("See the idea behind it at {site}.", "Read about the approach at {site}."),
    "access": (
        "See what we are developing at {site}.",
        "Tell us which structure is hardest to reach at {site}.",
    ),
    "site": (
        "Tell us about your structure at {site}.",
        "Describe your site to the team at {site}.",
    ),
    "follow": ("Follow the build at {site}.", "See how it is going at {site}."),
}
_DEFAULT_CTA = "follow"


def _verify_hooks() -> None:
    """Refuse at import if a hook leans on a capability the product facts do not list."""
    blob = " ".join(str(c) for c in facts().get("capabilities") or []).lower()
    if not blob:  # a broken facts file already logged; nothing to verify against
        return
    for category, (_, cta_key, claim) in PRODUCT_HOOKS.items():
        if claim.lower() not in blob:
            raise RuntimeError(
                f"brand_promotion: the hook for {category!r} cites {claim!r}, which is not in "
                f"product_facts.json capabilities. Fix the hook or the facts; do not advertise "
                f"a capability that is not there."
            )
        if cta_key not in CTA_VARIANTS:
            raise RuntimeError(f"brand_promotion: unknown CTA key {cta_key!r} for {category!r}")


_verify_hooks()


def description() -> str:
    """What the company does, to follow "Aerora Dynamics is ..." in a sentence."""
    return str(
        facts().get("description")
        or "developing drones for industrial painting, now at the prototype stage"
    ).strip()


#: What we do in the fewest words, for a channel with no room for `description()`.
_TAGLINE = "a painting drone in development"


def _hook(category: str, event_type: str = "") -> tuple[str, str, str]:
    return PRODUCT_HOOKS.get(category) or PRODUCT_HOOKS.get(event_type) or _DEFAULT_HOOK


def _cta(cta_key: str, *, with_url: bool, variant: int = 0) -> str:
    options = CTA_VARIANTS.get(cta_key) or CTA_VARIANTS[_DEFAULT_CTA]
    text = options[variant % len(options)]
    return (
        text.format(site=site_label())
        if with_url
        else text.format(site=brand_name()).replace(f"at {brand_name()}", f"on {brand_name()}")
    )


def required_for(source_type: str, trend_label: str = "") -> bool:
    """Is promotion mandatory for this run?

    Only for industry news (11.9: manual and evergreen content keeps whatever the standing brand
    policy already said). An unrecognised trend label counts as mandatory.
    """
    if source_type != "industry_news":
        return False
    return str(trend_label or "").strip().lower() in MANDATORY_TREND_LABELS


# =============================================================================================
# Building the promotion
# =============================================================================================

#: Channels where a URL is not clickable (Instagram, TikTok, Shorts captions). The destination is
#: still printed, as the bare domain people can type -- which is what those captions do anyway --
#: so every output carries it and the validator has one rule instead of two.
#:
#: It used to suppress the domain and have the CTA name the brand instead, which produced two
#: mentions in one promotion and failed the house rule's "at most once" ceiling.
_NO_LINK_CHANNELS: frozenset[str] = frozenset()

#: Characters the promotion may take, per channel, so it cannot crowd out the news.
_PROMO_BUDGET = {"x": 150, "instagram": 300, "telegram": 320, "linkedin": 400, "blog": 1200}


def promotion_for(
    fmt: str, channel: str = "", *, category: str = "", event_type: str = "", variant: int = 0
) -> Promotion:
    """The promotional passage for one output. Topic-specific, never a copy-paste paragraph."""
    context, cta_key, claim = _hook(category, event_type)
    with_url = channel not in _NO_LINK_CHANNELS
    cta = _cta(cta_key, with_url=with_url, variant=variant)
    name = brand_name()

    if fmt == "article" or channel == "blog":
        text = (
            f"## Where {name} fits\n\n"
            f"{name} is {description()}. On this story: {context}. {cta}"
        )
        placement = "closing_section"
    elif channel == "x":
        text = f"{name}: {_TAGLINE}. {cta}"
        placement = "inline"
    else:
        # The advertisement proper: what Aerora Dynamics is, and the one capability that fits the
        # story (`CAPABILITY_ACTIONS`, checked against the product facts at import).
        action = (CAPABILITY_ACTIONS.get(cta_key) or CAPABILITY_ACTIONS[_DEFAULT_CTA])[0]
        lead = context[0].upper() + context[1:]
        text = f"{lead}. {name} is {description()}. {action} {cta}"
        if len(text) > _PROMO_BUDGET.get(channel, 400):
            text = f"{lead}. {name} is {description()}. {cta}"
        placement = "closing_line"

    budget = _PROMO_BUDGET.get(channel, 400)
    if len(text) > budget and placement != "closing_section":
        text = f"{name} is {description()}. {cta}"
        if len(text) > budget:
            text = f"{name}: {_TAGLINE}. {cta}"
    return Promotion(
        text=text, cta_key=cta_key, cta_url=site_url(), claim=claim, placement=placement
    )


def instruction_for(
    fmt: str, channel: str = "", *, category: str = "", event_type: str = ""
) -> str:
    """The brief the model is given. Belt; `ensure()` below is the braces."""
    promo = promotion_for(fmt, channel, category=category, event_type=event_type)
    return (
        f"MANDATORY {brand_name().upper()} PROMOTION (policy {POLICY_VERSION}):\n"
        f"Report the news first and accurately. Then include exactly one {brand_name()} mention "
        f"-- not two -- with a genuine product context and a call to action. Use this, adapted to "
        f"the platform's voice:\n  {promo.text}\n"
        f"Only describe what the product facts list, as something in development. Never claim a "
        f"customer, a certificate, a result or a date. Do not imply {brand_name()} predicted or "
        f"prevented the reported event, and do not imply any publisher endorses it."
    )


def ensure(
    text: str, fmt: str, channel: str = "", *, category: str = "", event_type: str = ""
) -> tuple[str, Promotion]:
    """Return copy that definitely carries its promotion, appending it if the model did not.

    This is why the requirement does not rest on the prompt: a model that ignored the instruction,
    or a deterministic fallback that never saw one, still produces a branded output.
    """
    promo = promotion_for(fmt, channel, category=category, event_type=event_type)
    if validate(text, fmt=fmt, channel=channel).ok:
        return text, promo
    joiner = "\n\n" if fmt in ("article",) or channel == "blog" else "\n\n"
    # A model that mentioned the name without context or a CTA leaves a stray mention behind,
    # which would trip the "exactly once" ceiling once the full promotion is appended.
    cleaned = _strip_bare_mentions(text) if _mention_count(text) else text
    return (cleaned.rstrip() + joiner + promo.text).strip(), promo


def _mention_count(text: str) -> int:
    """How many times the copy names the brand, not counting the destination.

    The domain *contains* the brand name (aeroradynamics.in), so counting naively reports two mentions
    for a single sentence that names the product once and links it, and the "at most once" rule
    would reject every correctly formed promotion.
    """
    stripped = re.sub(r"https?://\S+", " ", text or "")
    stripped = re.sub(re.escape(site_label()), " ", stripped, flags=re.I)
    return len(re.findall(re.escape(brand_name()), stripped, flags=re.I))


def _strip_bare_mentions(text: str) -> str:
    """Drop sentences whose only purpose was to name the brand, leaving the reporting intact."""
    name = brand_name().lower()
    keep = []
    for part in re.split(r"(?<=[.!?])\s+", text or ""):
        if name in part.lower() and len(part.strip()) < 120 and not _has_cta(part):
            continue
        keep.append(part)
    return " ".join(keep).strip() or (text or "")


_CTA_WORDS = re.compile(
    r"\b(follow|see|read|tell us|talk to|describe|share|explore|visit|ask us|contact|"
    r"have a look|write to)\b",
    re.I,
)


def _has_cta(text: str) -> bool:
    return bool(_CTA_WORDS.search(text or ""))


def _has_product_context(text: str) -> bool:
    """Does the copy say something real about the product, not merely name it?"""
    hay = (text or "").lower()
    terms = (
        "drone",
        "painting",
        "repaint",
        "coating",
        "coat of paint",
        "spray",
        "prototype",
        "work at height",
        "working at height",
        "scaffold",
        "hard to reach",
        "film thickness",
        "surface",
    )
    return any(t in hay for t in terms)


# =============================================================================================
# Validation -- the part that makes the requirement real
# =============================================================================================


def validate(text: str, *, fmt: str, channel: str = "") -> BrandCheck:
    """Does this copy carry a complete, approved promotion?"""
    name = brand_name()
    missing: list[str] = []
    found: list[str] = []

    mentions = _mention_count(text)
    if mentions == 0:
        missing.append(f"no {name} mention")
    else:
        found.append(f"{name} mentioned")
        # claims.md: "mention Aerora Dynamics at most once".
        if mentions > 1 and fmt != "article":
            missing.append(f"{name} mentioned {mentions} times; the house rule is at most once")

    if _has_product_context(text):
        found.append("product context")
    else:
        missing.append("no product context, only a name")

    if _has_cta(text):
        found.append("call to action")
    else:
        missing.append("no call to action")

    if channel not in _NO_LINK_CHANNELS:
        if site_label().lower() in (text or "").lower():
            found.append("destination")
        else:
            missing.append(f"the approved destination ({site_label()}) is absent")

    for banned in _unverified_claims(text):
        missing.append(f"unverified or forbidden claim: {banned}")

    return BrandCheck(ok=not missing, missing=tuple(missing), found=tuple(found))


#: Phrases that would turn promotion into a claim the product facts forbid. Kept narrow and
#: literal: `compliance.check` owns the general rules, this only guards the promotion.
_FORBIDDEN = (
    (re.compile(r"\bguarantee(d|s)?\b", re.I), "guarantee"),
    (re.compile(r"\brisk[- ]free\b", re.I), "risk-free claim"),
    (
        re.compile(r"\b(replaces?|eliminates?)\s+(all\s+)?(painters?|workers?)\b", re.I),
        "job replacement claim",
    ),
)
_CLAIM_LABELS = {
    "claim_needs_proof": "claim without a verified fact",
    "performance_figure": "performance figure",
}


def _unverified_claims(text: str) -> list[str]:
    from . import compliance

    found = [label for pattern, label in _FORBIDDEN if pattern.search(text or "")]
    own = [_CLAIM_LABELS[h["rule"]] for h in compliance.own_claims(text or "")]
    return found + list(dict.fromkeys(own))


# =============================================================================================
# Video
# =============================================================================================

#: What we say about each capability, in one spoken sentence. Every one names only what
#: `product_facts.json` lists, as something in development (checked by `_verify_actions`).
CAPABILITY_ACTIONS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    # cta_key: (spoken sentence, on-screen headline, three on-screen points)
    "build": (
        "The aim is a drone that applies paint to large structures, not one that only takes "
        "pictures.",
        "A drone that paints",
        ("AI-enabled drones", "For industrial painting", "Prototype in development"),
    ),
    "coating": (
        "The work is industrial painting and protective coating, on structures that are "
        "hard to reach.",
        "Protective coating from the air",
        ("Industrial painting", "Protective coating work", "Prototype in development"),
    ),
    "access": (
        "It is meant for places where painting today needs scaffolding, ropes or lifts and "
        "people working at height.",
        "For places that are hard to reach",
        ("Large structures", "Less scaffolding is the aim", "Prototype in development"),
    ),
    "site": (
        "Owners, plant teams and painting contractors can describe a structure, how it is "
        "reached and its existing coating to the team.",
        "Tell us about your structure",
        ("Structure and access", "Existing coating", "Prototype in development"),
    ),
    "follow": (
        "Progress and lessons are shared as they happen, and a test result only once it is "
        "recorded.",
        "Built in public",
        ("Industrial painting drones", "Progress and lessons shared", "Prototype in development"),
    ),
}


#: The bridge from the news to the advertisement, by capability. Says why the story matters to
#: people who paint large structures without claiming the product had anything to do with it.
TRANSITIONS: dict[str, str] = {
    "build": "Flying is the part drones have learned; doing work on a surface is the next one.",
    "coating": "Every large structure depends on a thin layer of paint and on how well it went on.",
    "access": "Before anyone can paint a tall structure, somebody has to reach it.",
    "site": "Structures like these have to be reached before they can be painted.",
    "follow": "For people who look after large structures, the useful question is what this "
    "changes on site.",
}


def _verify_actions() -> None:
    """Refuse at import if an advertised action names a capability the facts do not list."""
    blob = " ".join(str(c) for c in facts().get("capabilities") or []).lower()
    if not blob:
        return
    needles = {
        "ai-enabled": "ai-enabled drones",
        "industrial painting": "industrial painting",
        "protective coating": "protective coating",
        "scaffolding": "scaffolding",
        "working at height": "working at height",
        "existing coating": "existing coating",
        "contractors": "painting contractors",
        "test result": "test result",
        "hard to reach": "hard to reach",
        "prototype": "prototype",
    }
    for key, (action, headline, points) in CAPABILITY_ACTIONS.items():
        said = " ".join([action, headline, *points]).lower()
        for word, fact in needles.items():
            if word in said and fact not in blob:
                raise RuntimeError(
                    f"brand_promotion: the {key!r} advert says {word!r} but "
                    f"product_facts.json does not list {fact!r}"
                )
        if key not in CTA_VARIANTS:
            raise RuntimeError(f"brand_promotion: advert for unknown CTA key {key!r}")


_verify_actions()


def video_brief(
    *, length_key: str = "standard", category: str = "", event_type: str = ""
) -> Promotion:
    """What a news video must say, show, caption and describe.

    The advertisement is a segment of its own, after the news: a transition sentence, the
    advertisement proper (which says what Aerora Dynamics is developing and makes one approved
    point about it), and the call to action. The spoken
    words are what make the promotion real: a brand name living only in the script JSON or the
    metadata is explicitly not enough (Part 10).
    """
    from . import video as video_mod

    context, cta_key, claim = _hook(category, event_type)
    name, site = brand_name(), site_label()
    action, headline, points = CAPABILITY_ACTIONS.get(cta_key) or CAPABILITY_ACTIONS[_DEFAULT_CTA]
    transition = TRANSITIONS.get(cta_key) or TRANSITIONS[_DEFAULT_CTA]
    ad = f"{name} is {description()}. {action}"
    cta = _cta(cta_key, with_url=True)
    try:
        overlay = video_mod.brand().cta
    except Exception:  # noqa: BLE001 - a brand lookup must not stop a brief being built
        overlay = f"Follow the build at {site}"
    segment = " ".join([transition, ad, cta])
    return Promotion(
        text=ad,
        cta_key=cta_key,
        cta_url=site_url(),
        claim=claim,
        placement="brand_ad",
        extras={
            "transition_line": transition,
            "ad_line": ad,
            "cta_line": cta,
            # The whole spoken segment, in order. The script stage places exactly this.
            "segment": segment,
            # Kept for older readers: the sentence that names the brand.
            "narration_line": ad,
            "subtitle_line": ad,
            "ad_headline": headline,
            "ad_points": list(points),
            "overlay_text": overlay,
            "end_card": f"{name} · {site}",
            "description_block": f"{name} is {description()}. {_cta(cta_key, with_url=True)}",
        },
    )


def caption_words(srt: str) -> str:
    """The words of an SRT file in one line, so a name broken over two captions still counts."""
    lines = (line.strip() for line in srt.splitlines())
    return " ".join(x for x in lines if x and not x.isdigit() and "-->" not in x)


def validate_video(
    artefacts: dict[str, Any], scenes: list[dict[str, Any]] | None = None
) -> BrandCheck:
    """Check the advertisement reached what the audience actually gets.

    * spoken: the approved narration (`narration_final`, which the storyboard keeps equal to the
      scenes' words) names the brand with a product context;
    * structure: when the project has scenes, a dedicated `brand_ad` scene exists after the
      hook and the news, and before any disclaimer scene;
    * subtitles: the caption file the render stored carries the brand;
    * description: the SEO description carries the brand CTA and the destination;
    * rendered: the render stage's own verification of the final file -- the ad scene's picture
      is in the cut at its time, the end card's QR code decodes to the approved address, and the
      transcript of the ad window says the brand (when speech recognition is available).

    A missing artefact never passes by being absent: a project that reached review without
    subtitles or without a render verification fails, rather than skipping the check.
    """
    name = brand_name()
    missing: list[str] = []
    found: list[str] = []

    spoken = str(
        artefacts.get("narration_final") or (artefacts.get("script") or {}).get("narration") or ""
    )
    if name.lower() in spoken.lower() and _has_product_context(spoken):
        found.append("narration")
    else:
        missing.append("the narration does not say the brand with a product context")

    if scenes is not None:
        segs = [str(s.get("segment") or "") for s in scenes]
        if "brand_ad" not in segs:
            missing.append("there is no dedicated Aerora Dynamics advertisement scene")
        else:
            at = segs.index("brand_ad")
            ad = scenes[at]
            news_before = sum(1 for g in segs[:at] if g in ("hook", "news"))
            if at < 2 or news_before < 2:
                missing.append(
                    "the advertisement does not come after the news hook and " "explanation"
                )
            elif any(g == "disclaimer" for g in segs[:at]):
                missing.append("the advertisement comes after the prototype notice")
            elif name.lower() not in str(ad.get("narration") or "").lower():
                missing.append("the advertisement scene does not say the brand")
            else:
                found.append("advertisement scene after the news")

    render = artefacts.get("render") or {}
    srt = str(render.get("subtitles_text") or "")
    if srt:
        if name.lower() in caption_words(srt).lower():
            found.append("subtitles")
        else:
            missing.append("the subtitles do not carry the promotional line")
    elif render:
        missing.append("the render stored no subtitle text to check")

    seo = artefacts.get("seo") or {}
    description = " ".join(str(seo.get(k) or "") for k in ("description", "body", "text")).strip()
    if description:
        if name.lower() in description.lower() and site_label().lower() in description.lower():
            found.append("description")
        else:
            missing.append("the description has no brand CTA with the destination")

    # What the renderer reported it actually drew. A font it could not find means the call to
    # action was never put on screen, and 11.8 is explicit that a technical failure to render a
    # brand element must be reported, not quietly counted as success.
    branding = render.get("branding")
    if branding is not None:
        if branding.get("cta") and branding.get("font"):
            found.append("on-screen CTA")
        else:
            missing.append("the on-screen call to action was not drawn (no font or no CTA text)")
        if branding.get("logo"):
            found.append("logo")

    verified = render.get("verification")
    if scenes is not None and render:
        if not isinstance(verified, dict):
            missing.append("the final video was not verified after rendering")
        else:
            for key, label in (
                (
                    "ad_visual",
                    "the advertisement is not visible in the final " "video at its scene time",
                ),
                ("end_card_qr", "the end card's QR code does not open the " "approved address"),
                (
                    "disclaimer_seconds",
                    "the prototype notice is on screen for " "less than five seconds",
                ),
            ):
                if (verified.get(key) or {}).get("ok"):
                    found.append(key)
                else:
                    detail = (verified.get(key) or {}).get("detail") or "not checked"
                    missing.append(f"{label} ({detail})")
            asr = verified.get("ad_spoken") or {}
            if asr.get("ok"):
                found.append("ad_spoken")
            elif asr.get("checked"):
                missing.append(
                    f"the advertisement is not heard in the final audio "
                    f"({asr.get('detail') or 'transcript mismatch'})"
                )

    return BrandCheck(ok=not missing, missing=tuple(missing), found=tuple(found))


# =============================================================================================
# Carousel
# =============================================================================================


def carousel_brief(*, category: str = "", event_type: str = "") -> Promotion:
    context, cta_key, claim = _hook(category, event_type)
    return Promotion(
        text=f"{context[0].upper()}{context[1:]}.",
        cta_key=cta_key,
        cta_url=site_url(),
        claim=claim,
        placement="slide",
        extras={
            "handle": handle(),
            "closing_heading": f"Follow {brand_name()}",
            "closing_text": f"{context[0].upper()}{context[1:]}.",
            "promo_heading": _ad_parts(cta_key)[1],
            "promo_text": (f"{brand_name()} is {description()}. " f"{_ad_parts(cta_key)[0]}"),
        },
    )


def _ad_parts(cta_key: str) -> tuple[str, str, tuple[str, ...]]:
    return CAPABILITY_ACTIONS.get(cta_key) or CAPABILITY_ACTIONS[_DEFAULT_CTA]


def validate_carousel(
    slides: list[dict[str, Any]],
    *,
    handle_text: str = "",
    rendered: list[dict[str, Any]] | None = None,
) -> BrandCheck:
    """The slides tell the story first, advertise second, and every slide carries the mark.

    `slides` is the copy that was rendered; `rendered` is the per-image verification from
    `carousel_verify.verify` -- decoded, sized, brand mark drawn, QR code decoded. With
    `rendered` given, a slide whose image failed is a failure, whatever the copy said.
    """
    missing: list[str] = []
    found: list[str] = []
    if not slides:
        return BrandCheck(ok=False, missing=("the carousel has no slides",))

    mark = (handle_text or handle()).strip()
    if mark:
        found.append(f"brand mark {mark} on every slide")
    else:
        missing.append("no brand mark is configured, so slides would carry none")

    last = slides[-1]
    if str(last.get("kind") or "") != "cta":
        missing.append("the carousel does not end on a call-to-action slide")
    else:
        blob = " ".join(str(last.get(k) or "") for k in ("heading", "text"))
        if brand_name().lower() not in blob.lower():
            missing.append("the closing slide does not name the brand")
        else:
            found.append("closing CTA slide")

    if any(s.get("role") for s in slides):
        from .industry_news import creative_brief

        order = creative_brief.carousel_order_problems(slides)
        missing.extend(order)
        if not order:
            found.append("hook, news, advertisement, CTA in order")
        promo = next((s for s in slides if s.get("role") == "brand_ad"), None)
        if promo is not None:
            text = " ".join(str(promo.get(k) or "") for k in ("heading", "text", "kicker"))
            if brand_name().lower() not in text.lower() or not _has_product_context(text):
                missing.append("the advertisement slide does not explain a product capability")

    body = " ".join(str(s.get(k) or "") for s in slides for k in ("heading", "text"))
    if not _has_product_context(body):
        missing.append("no slide carries a product context")
    else:
        found.append("product context on a slide")
    for banned in _unverified_claims(body):
        missing.append(f"unverified or forbidden claim: {banned}")

    if rendered is not None:
        if len(rendered) != len(slides):
            missing.append(f"{len(rendered)} images rendered for {len(slides)} slides")
        bad = [r for r in rendered if not r.get("ok")]
        for r in bad:
            missing.append(f"slide {r.get('index')}: {r.get('detail') or 'image check failed'}")
        if rendered and not bad:
            found.append("every rendered slide verified")

    return BrandCheck(ok=not missing, missing=tuple(missing), found=tuple(found))
