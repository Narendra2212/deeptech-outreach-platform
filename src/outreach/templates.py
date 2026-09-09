"""Outreach template management."""

from dataclasses import dataclass
from typing import Any

from src.utils.logging import get_logger

logger = get_logger(__name__)


@dataclass
class Template:
    """Outreach template."""

    id: str
    name: str
    template_type: str
    subject: str
    body: str
    sectors: list[str]
    variables: list[str]


class TemplateManager:
    """Manages outreach templates."""

    DEFAULT_TEMPLATES = [
        Template(
            id="grant_default",
            name="Default Grant Application",
            template_type="grant_application",
            subject="Grant Application: {{ startup_name }}",
            body="""Dear Grant Committee,

We are applying for {{ grant_name }} on behalf of {{ startup_name }}.

Our Technology:
{{ technology_description }}

Alignment with Program:
{{ alignment }}

Expected Outcomes:
{{ outcomes }}

Thank you for your consideration.

Sincerely,
{{ founder_name }}
{{ startup_name }}""",
            sectors=["ai", "drone", "robotics", "aerospace"],
            variables=[
                "startup_name",
                "grant_name",
                "technology_description",
                "alignment",
                "outcomes",
                "founder_name",
            ],
        ),
        Template(
            id="investor_cold",
            name="Investor Cold Email",
            template_type="cold_email",
            subject="{{ startup_name }} - {{ sector }} Opportunity",
            body="""Hi {{ recipient_name }},

I hope this email finds you well. I came across {{ firm_name }}'s investment in {{ portfolio_company }} and was impressed by your focus on {{ sector }}.

At {{ startup_name }}, we're building {{ one_liner }}. We've achieved {{ traction }} and are now {{ raise_stage }}.

Key metrics:
- {{ metric_1 }}
- {{ metric_2 }}
- {{ metric_3 }}

Would you be open to a brief 15-minute call next week to explore if there might be a fit?

Best regards,
{{ founder_name }}
{{ title }}, {{ startup_name }}
{{ website }}""",
            sectors=["ai", "drone", "robotics"],
            variables=[
                "recipient_name",
                "firm_name",
                "portfolio_company",
                "sector",
                "startup_name",
                "one_liner",
                "traction",
                "raise_stage",
                "metric_1",
                "metric_2",
                "metric_3",
                "founder_name",
                "title",
                "website",
            ],
        ),
        Template(
            id="accelerator_apply",
            name="Accelerator Application",
            template_type="accelerator_application",
            subject="Application: {{ startup_name }} for {{ accelerator_name }}",
            body="""Dear {{ accelerator_name }} Team,

We are excited to apply to {{ accelerator_name }}.

About {{ startup_name }}:
{{ description }}

Why {{ accelerator_name }}:
{{ fit_reason }}

What we hope to achieve:
{{ goals }}

Team:
{{ team_description }}

Thank you for considering our application.

Best,
{{ founder_name }}""",
            sectors=["ai", "drone", "robotics", "hardware"],
            variables=[
                "accelerator_name",
                "startup_name",
                "description",
                "fit_reason",
                "goals",
                "team_description",
                "founder_name",
            ],
        ),
    ]

    def __init__(self):
        self.templates = {t.id: t for t in self.DEFAULT_TEMPLATES}

    def get_template(self, template_id: str) -> Template | None:
        """Get template by ID."""
        return self.templates.get(template_id)

    def get_templates_by_type(self, template_type: str) -> list[Template]:
        """Get templates by type."""
        return [t for t in self.templates.values() if t.template_type == template_type]

    def get_templates_by_sector(self, sector: str) -> list[Template]:
        """Get templates by sector."""
        return [t for t in self.templates.values() if sector in t.sectors]

    def render_template(self, template_id: str, variables: dict[str, Any]) -> dict[str, str]:
        """Render template with variables."""
        from jinja2 import Template

        template = self.get_template(template_id)
        if not template:
            raise ValueError(f"Template {template_id} not found")

        subject_template = Template(template.subject)
        body_template = Template(template.body)

        return {
            "subject": subject_template.render(**variables),
            "body": body_template.render(**variables),
            "type": template.template_type,
        }
