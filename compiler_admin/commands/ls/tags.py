import click
import pandas as pd

from compiler_admin import FORMATS, Format
from compiler_admin.services import files
from compiler_admin.services.toggl import TogglUtils

TRACK_EXCLUDED_FIELDS = {"permissions", "total_count", "workspace_id"}


@click.command()
@click.option(
    "--format",
    "format_key",
    help="The format of the output.",
    type=click.Choice(FORMATS.keys(), case_sensitive=False),
    default="basic",
)
def tags(format_key: str):
    """List Toggl tags from the Compiler workspace."""
    format = FORMATS.get(format_key)

    api = TogglUtils()
    click.echo("Getting Toggl tags...", err=True)

    items = api.get_tags()
    items = [{k: v for k, v in item.items() if k not in TRACK_EXCLUDED_FIELDS} for item in items]
    click.echo(f"Got {len(items)} Tags", err=True)

    stdout = click.get_text_stream("stdout")
    if format in [Format.BASIC, Format.CSV]:
        dataframe = pd.DataFrame(items)
        files._ensure_int_columns(dataframe, ["id"])
        if format == Format.CSV:
            requested_columns = list(items[0].keys()) if items else []
        else:
            requested_columns = ["name"]
        files.write_csv(stdout, dataframe, columns=requested_columns)
    elif format == Format.JSON:
        files.write_json(stdout, items)
