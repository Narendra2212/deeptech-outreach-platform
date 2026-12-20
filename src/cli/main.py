"""Typer CLI for the DeepTech Outreach Platform.

Five commands here previously printed a progress message and exited zero
without doing anything: ``verify-emails``, ``rank``, ``generate-outreach``,
``export`` and ``scheduler``. That is worse than an absent command — a zero exit
code and a reassuring message read as success, so a cron job calling
``verify-emails`` would have reported healthy for as long as it ran.

Every command now either performs the work or fails with a non-zero exit code
explaining what is missing.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import typer
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table

from src.utils.logging import configure_logging, get_logger

app = typer.Typer(
    name="deeptech", help="DeepTech Startup Outreach Platform CLI", no_args_is_help=True
)
console = Console()
logger = get_logger(__name__)


def _fail(message: str, *, code: int = 1) -> None:
    """Print an error and exit non-zero.

    Used wherever a command cannot do its job, so a caller scripting against
    this CLI sees a failure rather than a cheerful message.
    """
    console.print(f"[red]error:[/red] {message}")
    raise typer.Exit(code=code)


@app.command()
def crawl(
    sectors: list[str] | None = typer.Option(None, "--sector", "-s", help="Sectors to crawl"),
    countries: list[str] | None = typer.Option(None, "--country", "-c", help="Countries to target"),
    opportunity_types: list[str] | None = typer.Option(
        None, "--type", "-t", help="Opportunity types"
    ),
    investors: bool = typer.Option(False, "--investors", "-i", help="Crawl investors"),
    startups: bool = typer.Option(False, "--startups", "-st", help="Crawl startups"),
    full: bool = typer.Option(False, "--full", "-f", help="Full crawl"),
):
    """Run the web crawler."""
    configure_logging()
    with Progress(
        SpinnerColumn(), TextColumn("[progress.description]{task.description}"), console=console
    ) as progress:
        progress.add_task("Crawling...", total=None)

        from src.crawler.engine import CrawlerEngine

        async def _run():
            engine = CrawlerEngine()
            if full:
                return await engine.run_full_crawl()
            if investors:
                return await engine.crawl_investors(sectors, countries)
            if startups:
                return await engine.crawl_startups(sectors, countries)
            return await engine.crawl_opportunities(sectors, countries, opportunity_types)

        results = asyncio.run(_run())
    console.print_json(data=results)


@app.command(name="discover-grants")
def discover_grants(
    countries: list[str] | None = typer.Option(None, "--country", "-c"),
    max_pages: int = typer.Option(50, "--max-pages", help="Hard cap on pages fetched"),
    ignore_robots: bool = typer.Option(
        False, "--ignore-robots", help="Crawl despite robots.txt (not recommended)"
    ),
):
    """Crawl public funding portals for grants.

    Honours robots.txt by default. ``--ignore-robots`` exists because a portal
    occasionally misconfigures it, but these are public institutions and being
    blocked by one is a relationship problem as well as a technical one.
    """
    configure_logging()

    if ignore_robots:
        console.print("[yellow]warning:[/yellow] ignoring robots.txt at your own risk")

    from src.config.settings import get_settings
    from src.grants import CrawlBudget, GrantDiscoveryService, RobotsCache
    from src.utils.http import AsyncHTTPClient

    settings = get_settings()

    class _Fetcher:
        async def fetch(self, url: str):
            async with AsyncHTTPClient(rate_limit=0.5) as client:
                html = await client.get_text(url)
                return (html, html) if html else None

    async def _fetch_text(url: str) -> str:
        async with AsyncHTTPClient(rate_limit=0.5) as client:
            return await client.get_text(url)

    async def _run():
        service = GrantDiscoveryService(
            _Fetcher(),
            robots=RobotsCache(user_agent=settings.user_agent, fetch_text=_fetch_text),
            budget=CrawlBudget(
                max_total_pages=max_pages, min_interval_seconds=settings.crawl_delay
            ),
            respect_robots=not ignore_robots,
        )
        return await service.discover(countries=countries)

    with Progress(
        SpinnerColumn(), TextColumn("[progress.description]{task.description}"), console=console
    ) as progress:
        progress.add_task("Crawling funding portals...", total=None)
        result = asyncio.run(_run())

    console.print(result.render())

    if result.needing_review:
        console.print(
            f"\n[yellow]{len(result.needing_review)} grants need review[/yellow] "
            f"(a field could not be extracted):"
        )
        for grant in result.needing_review[:10]:
            console.print(f"  {grant.name} — missing {', '.join(grant.unresolved)}")


@app.command(name="verify-emails")
def verify_emails(
    batch_size: int = typer.Option(100, "--batch-size", "-b"),
    dry_run: bool = typer.Option(False, "--dry-run", "-d"),
):
    """Verify pending email addresses."""
    configure_logging()

    from sqlalchemy import select

    from src.database.connection import AsyncSessionLocal
    from src.database.models import Contact
    from src.email_verification.validator import EmailValidator

    async def _run():
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(Contact)
                .where(Contact.email_status.in_(["unverified", "unknown"]))
                .limit(batch_size)
            )
            contacts = [c for c in result.scalars().all() if c.email]

            if not contacts:
                return {"pending": 0, "verified": 0}
            if dry_run:
                return {"pending": len(contacts), "verified": 0, "dry_run": True}

            validator = EmailValidator()
            # Awaited: batch_verify() cannot run inside an event loop.
            verifications = await validator.batch_verify_async([c.email for c in contacts])

            from datetime import datetime

            for contact, verification in zip(contacts, verifications, strict=True):
                contact.email_status = verification.status
                contact.email_verified_at = datetime.utcnow()
            await db.commit()

            counts: dict[str, int] = {}
            for verification in verifications:
                counts[str(verification.status)] = counts.get(str(verification.status), 0) + 1
            return {"pending": len(contacts), "verified": len(contacts), "by_status": counts}

    try:
        summary = asyncio.run(_run())
    except Exception as exc:
        _fail(f"verification failed: {exc}")

    console.print_json(data=summary)


@app.command()
def rank(
    config: str = typer.Option(..., "--config", "-c", help="Startup profile JSON file"),
    limit: int = typer.Option(50, "--limit", "-l"),
):
    """Rank opportunities against a startup profile."""
    configure_logging()

    path = Path(config)
    if not path.is_file():
        _fail(f"profile not found: {config}")

    try:
        profile_data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        _fail(f"profile is not valid JSON: {exc}")

    required = ("name", "sectors", "stage", "trl_level", "location")
    missing = [field for field in required if field not in profile_data]
    if missing:
        _fail(f"profile is missing required fields: {', '.join(missing)}")

    from sqlalchemy import select

    from src.ai_engine.ranker import OpportunityRanker, StartupProfile
    from src.database.connection import AsyncSessionLocal
    from src.database.models import Opportunity

    async def _run():
        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Opportunity).where(Opportunity.is_active).limit(500))
            opportunities = result.scalars().all()

        profile = StartupProfile(
            name=profile_data["name"],
            sectors=profile_data["sectors"],
            stage=profile_data["stage"],
            trl_level=str(profile_data["trl_level"]),
            technology_description=profile_data.get("technology_description", ""),
            location=profile_data["location"],
            funding_needed=profile_data.get("funding_needed"),
        )
        ranker = OpportunityRanker()
        return ranker.rank_opportunities(
            [
                {
                    "id": o.id,
                    "name": o.name,
                    "opportunity_type": o.opportunity_type,
                    "sectors": o.sectors,
                    "country": o.country,
                    "funding_max": o.funding_max,
                    "application_closes": o.application_closes,
                    "is_rolling": o.is_rolling,
                    "investment_stage": o.investment_stage,
                    "trl_level": o.trl_level,
                }
                for o in opportunities
            ],
            profile,
            top_k=limit,
        )

    try:
        ranked = asyncio.run(_run())
    except Exception as exc:
        _fail(f"ranking failed: {exc}")

    if not ranked:
        console.print("No active opportunities to rank.")
        return

    table = Table(title=f"Top {len(ranked)} opportunities")
    table.add_column("Score", justify="right")
    table.add_column("Priority")
    table.add_column("Name")
    table.add_column("Country")
    for item in ranked:
        table.add_row(
            f"{item['opportunity_score']:.1f}",
            str(item["priority"]),
            str(item["name"])[:60],
            str(item.get("country") or "—"),
        )
    console.print(table)


@app.command(name="generate-outreach")
def generate_outreach(
    opportunity_id: int = typer.Option(..., "--opportunity", "-o"),
    template: str = typer.Option("cold_email", "--template", "-t"),
    output: str | None = typer.Option(None, "--output", "-out"),
):
    """Generate outreach content for an opportunity.

    Writes a draft. Nothing here sends anything: sending requires an approval
    bound to the exact text, recorded through the API or the dispatch worker.
    """
    configure_logging()

    valid = {"cold_email", "grant_application", "linkedin"}
    if template not in valid:
        _fail(f"unknown template {template!r}. Choose from: {', '.join(sorted(valid))}")

    from src.database.connection import AsyncSessionLocal
    from src.database.models import Opportunity
    from src.outreach.generator import OutreachGenerator

    async def _run():
        async with AsyncSessionLocal() as db:
            opportunity = await db.get(Opportunity, opportunity_id)
            if opportunity is None:
                return None
            return {
                "id": opportunity.id,
                "name": opportunity.name,
                "opportunity_type": opportunity.opportunity_type,
                "sectors": opportunity.sectors,
                "country": opportunity.country,
                "description": opportunity.description,
                "eligibility": opportunity.eligibility,
            }

    try:
        opportunity = asyncio.run(_run())
    except Exception as exc:
        _fail(f"could not load opportunity: {exc}")

    if opportunity is None:
        _fail(f"no opportunity with id {opportunity_id}")

    startup = {
        "name": "Aerora Dynamics Private Limited",
        "sectors": ["drone", "ai", "robotics"],
        "location": "india",
    }

    generator = OutreachGenerator()
    if template == "grant_application":
        content = generator.generate_grant_application(opportunity, startup)
    elif template == "linkedin":
        content = generator.generate_linkedin_message(opportunity, startup)
    else:
        content = generator.generate_cold_email(opportunity, startup)

    body = getattr(content, "body", str(content))
    subject = getattr(content, "subject", "")

    if output:
        target = Path(output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"Subject: {subject}\n\n{body}" if subject else body, encoding="utf-8")
        console.print(f"Draft written to {target}")
    else:
        if subject:
            console.print(f"[bold]Subject:[/bold] {subject}\n")
        console.print(body)

    console.print(
        "\n[yellow]This is a draft.[/yellow] Sending requires an approval bound "
        "to the exact text; see POST /api/fundraising/messages."
    )


@app.command()
def export(
    data_type: str = typer.Argument(..., help="opportunities, investors or startups"),
    output_dir: str = typer.Option("./data/output", "--output-dir", "-d"),
):
    """Export records to CSV."""
    configure_logging()

    exporters = {"opportunities", "investors", "startups"}
    if data_type not in exporters:
        _fail(f"unknown type {data_type!r}. Choose from: {', '.join(sorted(exporters))}")

    import csv

    from src.database.connection import AsyncSessionLocal
    from src.output.exporter import DataExporter

    async def _run():
        async with AsyncSessionLocal() as db:
            exporter = DataExporter(db)
            method = getattr(exporter, f"export_{data_type}")
            return await method()

    try:
        rows = asyncio.run(_run())
    except Exception as exc:
        _fail(f"export failed: {exc}")

    if not rows:
        console.print(f"No {data_type} to export.")
        return

    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{data_type}.csv"

    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    console.print(f"Exported {len(rows)} {data_type} to {target}")


@app.command(name="import-financials")
def import_financials(
    path: str = typer.Argument(..., help="CSV file of monthly financials"),
    actor: str = typer.Option(..., "--actor", "-a", help="Who is importing"),
    basis: str = typer.Option("actual", "--basis", help="actual, forecast or assumption"),
    dry_run: bool = typer.Option(False, "--dry-run", "-d"),
):
    """Import monthly financial periods from CSV.

    Rows are created as DRAFT. An import is data entry, not review: a figure
    becomes usable externally only when a person approves it.
    """
    configure_logging()

    source = Path(path)
    if not source.is_file():
        _fail(f"file not found: {path}")

    from src.config.constants import FinancialBasis
    from src.database.connection import AsyncSessionLocal
    from src.imports import FinancialImporter, FinancialImportError

    try:
        financial_basis = FinancialBasis(basis)
    except ValueError:
        _fail(f"unknown basis {basis!r}. Choose actual, forecast or assumption")

    async def _run():
        async with AsyncSessionLocal() as db:
            importer = FinancialImporter(db)
            report = await importer.import_periods(
                source.read_text(encoding="utf-8"),
                actor=actor,
                basis=financial_basis,
                dry_run=dry_run,
            )
            if report.ok and not dry_run:
                await db.commit()
            return report

    try:
        report = asyncio.run(_run())
    except FinancialImportError as exc:
        _fail(str(exc))
    except Exception as exc:
        _fail(f"import failed: {exc}")

    console.print(report.render())
    if not report.ok:
        raise typer.Exit(code=1)


@app.command()
def dashboard(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port"),
    reload: bool = typer.Option(False, "--reload"),
):
    """Launch the dashboard API server.

    Binds to localhost by default. The previous default of 0.0.0.0 exposed an
    API that can approve financials and authorise outreach to every interface
    on the machine.
    """
    configure_logging()
    import uvicorn

    uvicorn.run("src.dashboard.backend.main:app", host=host, port=port, reload=reload)


@app.command()
def scheduler(
    action: str = typer.Argument(..., help="status or schedule"),
):
    """Inspect the Celery schedule.

    Reports only. Starting and stopping workers is a process-manager concern,
    and a CLI that claimed to do it while only printing would be the same
    defect this command previously had.
    """
    configure_logging()

    if action not in {"status", "schedule"}:
        _fail(
            f"unknown action {action!r}. Use 'status' or 'schedule'. "
            f"Start workers with: celery -A src.scheduler.celery_app worker"
        )

    from src.scheduler.tasks import celery_app

    if action == "schedule":
        table = Table(title="Celery beat schedule")
        table.add_column("Entry")
        table.add_column("Task")
        table.add_column("Registered", justify="center")
        for name, config in sorted(celery_app.conf.beat_schedule.items()):
            task = config["task"]
            table.add_row(name, task, "yes" if task in celery_app.tasks else "[red]NO[/red]")
        console.print(table)
        return

    try:
        inspector = celery_app.control.inspect(timeout=2)
        active = inspector.active()
    except Exception as exc:
        _fail(f"could not reach the broker: {exc}")

    if not active:
        console.print(
            "[yellow]No workers responded.[/yellow] Start one with:\n"
            "  celery -A src.scheduler.celery_app worker --loglevel=info"
        )
        raise typer.Exit(code=1)

    for worker, tasks in active.items():
        console.print(f"{worker}: {len(tasks)} active task(s)")


if __name__ == "__main__":
    app()
