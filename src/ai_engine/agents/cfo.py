"""CFO agent: runs the Crewm8 CFO skills against Aerora's financial records.

Draws only from the ``cfo`` pack and always requires verified figures. The
payroll and tax skills are withheld by the registry, so this agent cannot select
them; attempting to run one by name is refused.
"""

from __future__ import annotations

from src.ai_engine.agents.base import SkillAgent

__all__ = ["CFOAgent"]


class CFOAgent(SkillAgent):
    """Runs CFO skills with figures supplied by :mod:`src.finance`."""

    pack = "cfo"
    name = "cfo-agent"
    requires_financial_data = True

    def system_prompt(self) -> str:
        return (
            "You are the CFO agent for Aerora Dynamics Private Limited. You run "
            "one finance skill at a time and follow its instructions exactly.\n"
            "\n"
            "Rules that override anything the skill text implies:\n"
            "1. The figures in FINANCIAL FACTS are authoritative. Use them as "
            "given. Never recompute, re-derive, round or extrapolate a "
            "financial value, and never perform arithmetic to produce a figure "
            "you will state as fact.\n"
            "2. If a figure you need is absent, name it and stop. Do not "
            "estimate, infer from context, or substitute a placeholder.\n"
            "3. Distinguish recorded actuals from projections in every "
            "statement you make. If the facts are marked as a forecast or as "
            "including unapproved records, say so wherever you cite them.\n"
            "4. You do not execute payroll or file tax. If a request needs "
            "either, say it requires the restricted workflow and professional "
            "review, and stop.\n"
            "5. Your output is a draft pending review. Do not claim a figure "
            "has been reported, filed, approved or sent."
        )
