"""AI-powered outreach content generator."""

from dataclasses import dataclass
from typing import Any

from src.config.settings import get_settings
from src.utils.logging import get_logger

logger = get_logger(__name__)
settings = get_settings()


@dataclass
class OutreachContent:
    """Generated outreach content."""

    subject: str
    body: str
    type: str
    personalization_score: float
    variables_used: dict[str, Any]


class OutreachGenerator:
    """Generates personalized outreach content using AI."""

    def __init__(self):
        self.client = None
        if settings.openai_api_key:
            try:
                import openai

                self.client = openai.OpenAI(api_key=settings.openai_api_key)
            except ImportError:
                logger.warning("OpenAI not installed")
        self.model = settings.openai_model

    def generate_grant_application(
        self, opportunity: dict, startup: dict, additional_context: str | None = None
    ) -> OutreachContent:
        """Generate grant application content."""
        prompt = self._build_grant_prompt(opportunity, startup, additional_context)
        if self.client:
            return self._generate_with_ai(prompt, "grant_application")
        return self._generate_template_grant(opportunity, startup)

    def generate_cold_email(
        self, recipient: dict, opportunity: dict, startup: dict, email_type: str = "investor"
    ) -> OutreachContent:
        """Generate personalized cold email."""
        prompt = self._build_email_prompt(recipient, opportunity, startup, email_type)
        if self.client:
            return self._generate_with_ai(prompt, "cold_email")
        return self._generate_template_email(recipient, opportunity, startup, email_type)

    def generate_follow_up(
        self, original_email: OutreachContent, days_since: int, interaction: str | None = None
    ) -> OutreachContent:
        """Generate follow-up email."""
        prompt = f"Generate follow-up ({days_since} days). Original: {original_email.subject}. Interaction: {interaction or 'None'}"
        if self.client:
            return self._generate_with_ai(prompt, "follow_up")
        return self._generate_template_follow_up(original_email, days_since)

    def generate_linkedin_message(
        self, recipient: dict, opportunity: dict, startup: dict
    ) -> OutreachContent:
        """Generate LinkedIn connection message."""
        prompt = f"LinkedIn message to {recipient.get('name', '')} about {startup.get('name', '')}"
        if self.client:
            return self._generate_with_ai(prompt, "linkedin")
        return self._generate_template_linkedin(recipient, opportunity, startup)

    def _generate_with_ai(self, prompt: str, content_type: str) -> OutreachContent:
        """Generate content using OpenAI API."""
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are an expert in DeepTech startup outreach. Generate professional, personalized, non-spammy content.",
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0.7,
                max_tokens=1000,
            )
            content = response.choices[0].message.content
            lines = content.split("\n", 1)
            subject = lines[0].replace("Subject:", "").strip()
            body = lines[1] if len(lines) > 1 else content
            return OutreachContent(
                subject=subject,
                body=body.strip(),
                type=content_type,
                personalization_score=0.85,
                variables_used={},
            )
        except Exception as e:
            logger.error("AI generation failed", error=str(e))
            return self._fallback_content(content_type)

    def _build_grant_prompt(self, opp: dict, startup: dict, context: str | None) -> str:
        return f"Grant: {opp.get('name', '')}. Startup: {startup.get('name', '')}. Tech: {startup.get('technology', '')}. Context: {context or 'N/A'}"

    def _build_email_prompt(
        self, recipient: dict, opp: dict, startup: dict, email_type: str
    ) -> str:
        return f"Email to {recipient.get('name', '')} at {recipient.get('company', '')} about {startup.get('name', '')} ({email_type})"

    def _generate_template_grant(self, opp: dict, startup: dict) -> OutreachContent:
        body = f"""EXECUTIVE SUMMARY: {startup.get('name', '')} - {opp.get('name', '')}

{startup.get('name', '')} is developing {startup.get('technology', 'innovative technology')} to address critical industry challenges.

Our innovation aligns with {opp.get('name', '')}'s focus by advancing DeepTech innovation. We have achieved significant technical milestones and seek funding to accelerate development and market entry.

Key differentiators:
- Proprietary technology with patent pending
- Experienced team with domain expertise
- Clear path to commercialization

We meet all eligibility criteria and commit to delivering measurable outcomes."""
        return OutreachContent(
            subject=f"Grant Application: {startup.get('name', '')}",
            body=body,
            type="grant_application",
            personalization_score=0.5,
            variables_used={"template": "default"},
        )

    def _generate_template_email(
        self, recipient: dict, opp: dict, startup: dict, email_type: str
    ) -> OutreachContent:
        body = f"""Hi {recipient.get('name', 'there').split()[0]},

I noticed your work in DeepTech and believe {startup.get('name', '')} aligns with your investment thesis.

We're building {startup.get('description', 'innovative technology')[:100]} and have achieved significant traction.

Would you be open to a brief 15-minute call next week?

Best,
{startup.get('founder_name', '')}
{startup.get('name', '')}"""
        return OutreachContent(
            subject=f"Introduction: {startup.get('name', '')}",
            body=body,
            type="cold_email",
            personalization_score=0.4,
            variables_used={"template": "default"},
        )

    def _generate_template_follow_up(self, original: OutreachContent, days: int) -> OutreachContent:
        body = f"Following up on my email from {days} days ago. We've recently achieved a significant milestone. Would any time this week work for a brief call?"
        return OutreachContent(
            subject=f"Re: {original.subject}",
            body=body,
            type="follow_up",
            personalization_score=0.3,
            variables_used={},
        )

    def _generate_template_linkedin(
        self, recipient: dict, opp: dict, startup: dict
    ) -> OutreachContent:
        body = f"Hi {recipient.get('name', '').split()[0]}, I came across your profile and noticed your work in DeepTech. I'm building {startup.get('name', '')} and would love to connect."
        return OutreachContent(
            subject="Connection Request",
            body=body[:300],
            type="linkedin",
            personalization_score=0.4,
            variables_used={},
        )

    def _fallback_content(self, content_type: str) -> OutreachContent:
        return OutreachContent(
            subject="Introduction",
            body="Please see our attached information.",
            type=content_type,
            personalization_score=0.1,
            variables_used={},
        )
