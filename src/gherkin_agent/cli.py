"""CLI: `gherkin-agent run <prd>` and `gherkin-agent eval`."""

from __future__ import annotations

import asyncio
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from .agent import run_agent
from .config import load_settings


app = typer.Typer(help="Gherkin-from-PRD — Phase 1 prototype")
console = Console()


@app.command()
def run(
    prd: Path = typer.Argument(..., exists=True, readable=True),
    trace: bool = typer.Option(False, "--trace", help="Log agent turns to stderr"),
) -> None:
    """Generate a .feature file for one PRD."""
    settings = load_settings()
    result = asyncio.run(run_agent(prd, settings, trace=trace))

    console.rule(f"[bold]Result for {prd.name}")
    console.print(f"[green]wrote:[/green] {result.feature_path}")
    console.print(f"model: {result.model_used}  refinements: {result.refinement_rounds}")

    c = result.critique
    console.print(
        f"critic: coverage={c.coverage:.2f} clarity={c.clarity:.2f} "
        f"atomicity={c.atomicity:.2f} duplication={c.duplication:.2f} "
        f"[bold]confidence={c.confidence:.2f}[/bold]"
    )
    if result.hitl_required:
        console.print("[yellow]HITL required — confidence below threshold[/yellow]")
    if c.issues:
        console.print("[yellow]issues:[/yellow]")
        for i in c.issues:
            console.print(f"  • {i}")


@app.command(name="eval")
def eval_cmd(
    golden_set: Path = typer.Option(None, help="Override golden set directory"),
) -> None:
    """Run the agent over the golden set and print a summary table."""
    settings = load_settings()
    golden_dir = golden_set or settings.golden_set_dir

    if not golden_dir.exists():
        console.print(f"[red]Golden set not found at {golden_dir}[/red]")
        console.print("Drop PRDs there (any of .md, .txt, .pdf) and re-run.")
        raise typer.Exit(1)

    prds = sorted(
        p for p in golden_dir.iterdir() if p.suffix.lower() in {".md", ".txt", ".pdf"}
    )
    if not prds:
        console.print(f"[red]No PRDs found in {golden_dir}[/red]")
        raise typer.Exit(1)

    table = Table(title=f"Eval over {len(prds)} PRDs")
    table.add_column("PRD")
    table.add_column("model")
    table.add_column("refinements", justify="right")
    table.add_column("confidence", justify="right")
    table.add_column("HITL?")

    async def run_all() -> list:
        return [await run_agent(p, settings, trace=False) for p in prds]

    results = asyncio.run(run_all())
    for r in results:
        table.add_row(
            Path(r.prd_path).name,
            r.model_used,
            str(r.refinement_rounds),
            f"{r.critique.confidence:.2f}",
            "yes" if r.hitl_required else "no",
        )
    console.print(table)

    avg_conf = sum(r.critique.confidence for r in results) / len(results)
    hitl_pct = 100 * sum(1 for r in results if r.hitl_required) / len(results)
    console.print(
        f"\n[bold]avg confidence:[/bold] {avg_conf:.2f}   "
        f"[bold]HITL rate:[/bold] {hitl_pct:.0f}%"
    )


if __name__ == "__main__":
    app()
