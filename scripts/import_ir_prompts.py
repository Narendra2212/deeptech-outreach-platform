"""Import IR Kit's prompt playbooks as registry skills.

Upstream ships them as bare Markdown under ``prompts/``. The registry requires
YAML frontmatter with a name and description, so a header is prepended; the
prompt body itself is copied unchanged.
"""

import pathlib

SRC = pathlib.Path(".upstream/ir-kit/prompts")
DST = pathlib.Path("src/ai_engine/skills/investor_relations")

DESCRIPTIONS = {
    "draft-update": (
        "Draft the monthly investor update from real figures. Use when the user "
        "asks to write, draft or send an investor update."
    ),
    "monthly-close": (
        "Close a month's financials, flag material month-on-month variance and "
        "report unset fields. Use when the user mentions closing the month or "
        "monthly close."
    ),
    "board-meeting": (
        "Prepare a board meeting pack. Use when the user mentions board meeting, "
        "board pack or board reporting."
    ),
    "shareholder-meeting": (
        "Prepare a shareholder meeting. Use when the user mentions a shareholder "
        "or general meeting."
    ),
    "data-room-audit": (
        "Audit the data room against the tier-1 and tier-2 checklists and produce "
        "a punch list. Use when the user mentions the data room or diligence "
        "readiness."
    ),
    "investor-sourcing": (
        "Source and qualify new investors. Use when the user asks to find or "
        "research investors."
    ),
    "meeting-prep": (
        "Prepare for an investor meeting. Use when the user mentions meeting prep "
        "or an upcoming investor call."
    ),
    "onboard": (
        "Onboard a company into investor relations tracking. Use when setting up "
        "IR for the first time."
    ),
    "round-kickoff": (
        "Kick off a fundraising round. Use when the user mentions starting or "
        "opening a round."
    ),
    "safe-signed": (
        "Record a signed SAFE and its effect on the cap table. Use when a SAFE is "
        "signed or countersigned."
    ),
    "schedule-updates": (
        "Set the investor update cadence. Use when the user mentions update "
        "scheduling or cadence."
    ),
}


def main() -> None:
    DST.mkdir(parents=True, exist_ok=True)
    created = 0

    for path in sorted(SRC.glob("*.md")):
        if path.stem == "README":
            continue

        name = path.stem
        description = DESCRIPTIONS.get(
            name, f"IR Kit playbook: {name.replace('-', ' ')}."
        )
        body = path.read_text(encoding="utf-8")

        frontmatter = (
            "---\n"
            f"name: {name}\n"
            f"description: >-\n  {description}\n"
            "license: MIT\n"
            "author: IR Kit\n"
            "tags: [investor-relations, ir-kit]\n"
            "---\n\n"
        )

        target = DST / name
        target.mkdir(parents=True, exist_ok=True)
        (target / "SKILL.md").write_text(frontmatter + body, encoding="utf-8")
        created += 1

    print(f"created {created} skills in {DST}")


if __name__ == "__main__":
    main()
