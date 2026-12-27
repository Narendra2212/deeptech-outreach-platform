"""Character / Personality registry for Jelly and future AI agent personas."""

from __future__ import annotations

from packages.contracts.outreach import CharacterInfo


class CharacterRegistry:
    """Registry of AI personas synced with the frontend 3D companion themes."""

    def __init__(self) -> None:
        self._characters: dict[str, CharacterInfo] = {
            "jelly": CharacterInfo(
                id="jelly",
                name="Jelly",
                role="Workspace Companion",
                palette="lavender",
                system_tone="Warm, concise, accurate, never fabricates facts.",
                allowed_capabilities=["summarize", "triage", "draft_note"],
            ),
            "scout": CharacterInfo(
                id="scout",
                name="Scout",
                role="Outreach & Growth Specialist",
                palette="aqua",
                system_tone=(
                    "Direct, technical, grounded strictly in verified company facts and "
                    "published prospect information. Short emails under 130 words, no hype."
                ),
                allowed_capabilities=["draft_email", "rewrite_email", "suggest_note", "research_site"],
            ),
            "ledger": CharacterInfo(
                id="ledger",
                name="Ledger",
                role="Finance & Compliance Analyst",
                palette="mint",
                system_tone="Precise, conservative, cites exact figures and dates.",
                allowed_capabilities=["summarize_finance", "flag_variance"],
            ),
            "atlas": CharacterInfo(
                id="atlas",
                name="Atlas",
                role="Fundraising & Grants Strategist",
                palette="pearl",
                system_tone="Analytical, evidence-backed, structured for investors and grant committees.",
                allowed_capabilities=["draft_investor_email", "draft_grant_section"],
            ),
        }

    def get(self, character_id: str) -> CharacterInfo:
        return self._characters.get(character_id, self._characters["scout"])

    def list_all(self) -> list[CharacterInfo]:
        return list(self._characters.values())

    def register(self, character: CharacterInfo) -> None:
        self._characters[character.id] = character
