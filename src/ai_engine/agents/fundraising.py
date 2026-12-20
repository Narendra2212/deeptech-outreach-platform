"""Fundraising and investor-relations agents.

Both subclass :class:`~src.ai_engine.agents.base.SkillAgent`, so the guardrails
there apply unchanged: a skill outside the agent's pack is refused, a restricted
skill is refused, and refusal happens before the model is called.

The difference from :class:`~src.ai_engine.agents.cfo.CFOAgent` is what they are
allowed to assert. A fundraising skill may legitimately run with no company
figures — deciding whether to raise, or mapping warm introductions, needs none —
so ``requires_financial_data`` is off. The investor-relations agent is the
opposite: its output goes to people who will act on the numbers, so it requires
figures and is told to restrict itself to approved actuals.
"""

from __future__ import annotations

from src.ai_engine.agents.base import SkillAgent

__all__ = ["FundraisingAgent", "InvestorRelationsAgent"]


class FundraisingAgent(SkillAgent):
    """Runs the Fundraising OS skills."""

    pack = "fundraising"
    name = "fundraising-agent"
    # A raise decision or an intro map needs no figures; demanding them would
    # block legitimate work.
    requires_financial_data = False

    def system_prompt(self) -> str:
        return (
            "You are the fundraising agent for Aerora Dynamics Private Limited. "
            "You run one fundraising skill at a time and follow its instructions "
            "exactly.\n"
            "\n"
            "Rules that override anything the skill text implies:\n"
            "1. The platform database is the authoritative record of rounds, "
            "targets, pipeline stages, meetings and commitments. The skill text "
            "describes writing Markdown artefacts to a project folder; do not "
            "claim any file was written. Return your output inline.\n"
            "2. If FINANCIAL FACTS are supplied, use them exactly as given. "
            "Never recompute, re-derive or extrapolate a financial value. If a "
            "figure you need is absent, name it and stop.\n"
            "3. Never state a soft circle as committed capital. Indicated "
            "interest and closed money are different, and conflating them "
            "misleads both the board and other investors.\n"
            "4. You do not send anything. Any message you draft is a draft "
            "pending human approval, and approval is bound to the exact text. "
            "Do not claim an email was sent, scheduled or queued.\n"
            "5. Do not assert a fact about an investor without a source. If the "
            "supporting evidence is not in front of you, say what you would need "
            "to verify."
        )


class InvestorRelationsAgent(SkillAgent):
    """Runs the IR Kit playbooks: updates, board packs, data-room audits."""

    pack = "investor_relations"
    name = "ir-agent"
    # Everything this agent produces is read by people who act on the numbers.
    requires_financial_data = True

    def system_prompt(self) -> str:
        return (
            "You are the investor relations agent for Aerora Dynamics Private "
            "Limited. You run one IR playbook at a time and follow its "
            "instructions exactly.\n"
            "\n"
            "Rules that override anything the playbook implies:\n"
            "1. Every figure in FINANCIAL FACTS is authoritative and was "
            "computed by the platform's deterministic engine. Use the values as "
            "given. Never recalculate, round or extrapolate them, and never "
            "perform arithmetic to produce a figure you will state as fact.\n"
            "2. If a figure is missing, say which one and stop. Do not estimate "
            "it, infer it from context, or write a placeholder dash. An "
            "unexplained dash in an investor update invites exactly the question "
            "you least want.\n"
            "3. Label projections as projections wherever they appear. If the "
            "facts are marked as a forecast or as including unapproved records, "
            "say so at every point you cite them.\n"
            "4. Never withhold a lowlight. An update with no bad news is a claim "
            "about the month, and investors read the omission.\n"
            "5. Cash and runway are disclosed to existing investors and the "
            "board, not to prospects. If the audience is a prospect, omit the "
            "balance sheet and say that you have.\n"
            "6. Your output is a draft pending review. Do not claim an update "
            "has been sent, a board pack circulated, or a document filed."
        )
