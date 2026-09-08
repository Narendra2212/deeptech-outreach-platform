"""Typer CLI for DeepTech Outreach Platform."""
from typing import Optional, List

import typer
from rich.console import Console
from rich.table import Table
from rich.progress import Progress, SpinnerColumn, TextColumn

from src.config.settings import get_settings
from src.utils.logging import configure_logging, get_logger

app = typer.Typer(name="deeptech", help="DeepTech Startup Outreach Platform CLI", no_args_is_help=True)
console = Console()
logger = get_logger(__name__)


@app.command()
def crawl(
    sectors: Optional[List[str]] = typer.Option(None, "--sector", "-s", help="Sectors to crawl"),
    countries: Optional[List[str]] = typer.Option(None, "--country", "-c", help="Countries to target"),
    opportunity_types: Optional[List[str]] = typer.Option(None, "--type", "-t", help="Opportunity types"),
    investors: bool = typer.Option(False, "--investors", "-i", help="Crawl investors"),
    startups: bool = typer.Option(False, "--startups", "-st", help="Crawl startups"),
    full: bool = typer.Option(False, "--full", "-f", help="Full crawl"),
):
    """Run web crawler."""
    configure_logging()
    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), console=console) as progress:
        task = progress.add_task("Crawling...", total=None)
        import asyncio
        from src.crawler.engine import CrawlerEngine
        async def _run():
            engine = CrawlerEngine()
            if full:
                return await engine.run_full_crawl()
            elif investors:
                return await engine.crawl_investors(sectors, countries)
            elif startups:
                return await engine.crawl_startups(sectors, countries)
            else:
                return await engine.crawl_opportunities(sectors, countries, opportunity_types)
        results = asyncio.run(_run())
        console.print_json(data=results)


@app.command()
def verify_emails(batch_size: int = typer.Option(100, "--batch-size", "-b"), dry_run: bool = typer.Option(False, "--dry-run", "-d")):
    """Verify pending email addresses."""
    configure_logging()
    console.print(f"Verifying emails (batch size: {batch_size})...")


@app.command()
def rank(config: str = typer.Option(..., "--config", "-c", help="Startup profile JSON")):
    """Rank opportunities for a startup profile."""
    configure_logging()
    console.print("Ranking opportunities...")


@app.command()
def generate_outreach(
    opportunity_id: int = typer.Option(..., "--opportunity", "-o"),
    template: str = typer.Option("cold_email", "--template", "-t"),
    output: Optional[str] = typer.Option(None, "--output", "-out"),
):
    """Generate outreach content."""
    configure_logging()
    console.print(f"Generating {template} for opportunity {opportunity_id}...")


@app.command()
def export(
    data_type: str = typer.Argument(..., help="Type: opportunities, investors, startups"),
    format: str = typer.Option("csv", "--format", "-f"),
    output_dir: str = typer.Option("./data/output", "--output-dir", "-d"),
):
    """Export data to file."""
    configure_logging()
    console.print(f"Exporting {data_type} as {format}...")


@app.command()
def dashboard():
    """Launch dashboard server."""
    configure_logging()
    import uvicorn
    uvicorn.run("src.dashboard.backend.main:app", host="0.0.0.0", port=8000, reload=True)


@app.command()
def scheduler(action: str = typer.Argument(..., help="start, stop, status")):
    """Manage Celery scheduler."""
    configure_logging()
    console.print(f"Scheduler action: {action}")


if __name__ == "__main__":
    app()
