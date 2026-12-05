"""scribe: command-line entry point for the WebinarScribe processing pipeline."""

from pathlib import Path
from typing import Annotated

import typer

app = typer.Typer(help="Turn a recorded webinar into a transcript and study notes, locally.")


@app.command()
def process(
    target: Annotated[Path, typer.Argument(help="Session folder or an existing .mp4")],
    from_stage: Annotated[
        str | None, typer.Option("--from", help="Restart from this stage")
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Re-run stages even if outputs exist")
    ] = False,
) -> None:
    """Run audio -> transcribe -> align -> notes -> render on a session."""
    typer.echo(f"not implemented yet: {target} (from={from_stage}, force={force})")
    raise typer.Exit(code=1)


@app.command()
def version() -> None:
    """Print the version."""
    typer.echo("webinar-scribe 0.1.0")


if __name__ == "__main__":
    app()
