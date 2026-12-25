"""What an AI-generated shot must never show: invented product screens, readable text, balances,
performance figures, testimonials, or rising charts. Shared by every generator (Wan 2.2 footage,
Vizard clip instructions).

Deterministic and case-insensitive, like `compliance.check`, and for the same reason: a model
deciding what is compliant is a model that can be talked out of it. Text, logos, disclaimers and
real product screens are added at render time from real assets, never generated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PROMPT_BLOCK_PATTERNS: dict[str, str] = {
    "ui_or_screenshot": r"\b(screenshot|screen[- ]?cap|app (?:screen|interface|ui)|user interface"
    r"|dashboard (?:ui|screen|interface)|control (?:app|software) (?:screen|interface)"
    r"|ground station (?:screen|display)|login screen)\b",
    "readable_text": r"\b(readable text|legible text|text (?:that )?(?:says|reading|overlay)"
    r"|words? (?:that )?says?|caption(?:s)? (?:saying|reading)|subtitle"
    r"|logo (?:of|saying|reading)|brand name|watermark|sign (?:that )?reads)\b",
    # A generated drone at work is a made-up picture of our product doing something it has not
    # been recorded doing.
    "invented_product": r"\b((?:aerora|our) (?:drone|prototype|product)|(?:drone|uav|quadcopter|robot)s?"
    r" (?:that is |is )?(?:spray|paint|coat)\w*|painting drones?|spraying drones?"
    r"|drones? painting|drones? spraying)\b",
    # The `\w*` suffixes are load-bearing: "40% faster" and "40% savings" are both the normal way
    # a person writes this.
    "performance_figures": r"\b(\d+(?:\.\d+)?\s*%\s*(?:fast|cheap|safe|sav|less|more|cover|accura)\w*"
    r"|\d+x (?:faster|cheaper|safer)|performance (?:chart|graph|report)"
    r"|test results?|track record)\b",
    "incident": r"\b(accident|falling (?:worker|man|person|painter)|injur\w+|dead body|collapsing (?:bridge|scaffold\w*))\b",
    "testimonial": r"\b(testimonial|happy customer saying|customer review|client saying"
    r"|five[- ]star review|success story of)\b",
    "chart_with_numbers": r"\b(chart (?:showing|with) (?:numbers|figures|percentages|savings)"
    r"|graph (?:showing|with) (?:numbers|figures|percentages|savings)"
    r"|line going up and to the right)\b",
}


@dataclass(frozen=True, slots=True)
class PromptProblem:
    rule: str
    match: str
    guidance: str


#: One sentence per rule, telling the operator what to do instead. Fixed text: this is rendered,
#: so it carries no prompt content beyond the matched phrase.
PROMPT_GUIDANCE: dict[str, str] = {
    "ui_or_screenshot": "AI video invents interfaces that do not exist. Record the real "
    "screen, upload it to the media library, and compose it in.",
    "readable_text": "Generated text comes out malformed and unreviewed. Titles, logos, "
    "captions, disclaimers and CTAs are overlaid during rendering.",
    "invented_product": "A generated picture of our drone at work shows something that has not "
    "happened. Film the real prototype and upload it to the media library.",
    "performance_figures": "A figure about our product is a performance claim. "
    "product_facts.json forbids these anywhere, in any medium.",
    "incident": "Do not generate accidents or injured people.",
    "testimonial": "A generated person praising the product is a fabricated testimonial.",
    "chart_with_numbers": "A generated chart is invented data. The chart scenes draw real "
    "numbers.",
}


def prompt_problems(prompt: str) -> list[PromptProblem]:
    """Every forbidden frame a scene prompt asks for. Empty means the prompt may be submitted.

    Deterministic and case-insensitive, like `compliance.check`, and for the same reason: a
    model deciding what is compliant is a model that can be talked out of it.
    """
    found: list[PromptProblem] = []
    for rule, pattern in PROMPT_BLOCK_PATTERNS.items():
        for match in re.finditer(pattern, prompt or "", flags=re.IGNORECASE):
            found.append(
                PromptProblem(rule=rule, match=match.group(0), guidance=PROMPT_GUIDANCE[rule])
            )
    return found
