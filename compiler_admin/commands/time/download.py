from datetime import datetime, timedelta
from typing import List
from zoneinfo import ZoneInfo

import click

from compiler_admin import FORMATS, Format
from compiler_admin.services.toggl import TogglTime

TZINFO = ZoneInfo("America/Los_Angeles")


def local_now():
    return datetime.now(tz=TZINFO)


def prior_month_end():
    now = local_now()
    first = now.replace(day=1)
    return first - timedelta(days=1)


def prior_month_start():
    end = prior_month_end()
    return end.replace(day=1)


@click.command()
@click.option(
    "--start",
    metavar="YYYY-MM-DD",
    default=prior_month_start().strftime("%Y-%m-%d"),
    callback=lambda ctx, param, val: datetime.strptime(val, "%Y-%m-%d").replace(tzinfo=TZINFO),
    help="The start date of the reporting period. Defaults to the beginning of the prior month.",
)
@click.option(
    "--end",
    metavar="YYYY-MM-DD",
    default=prior_month_end().strftime("%Y-%m-%d"),
    callback=lambda ctx, param, val: datetime.strptime(val, "%Y-%m-%d").replace(tzinfo=TZINFO),
    help="The end date of the reporting period. Defaults to the end of the prior month.",
)
@click.option(
    "--output",
    help='The path to the file where downloaded data should be written, or "stdout" to write to stdout. '
    "Defaults to a path calculated from the date range.",
)
@click.option(
    "--request",
    "format_key",
    help="The type of data to request. Data is always written as CSV.",
    type=click.Choice(FORMATS.keys(), case_sensitive=False),
    default="csv",
)
@click.option(
    "--stdout",
    is_flag=True,
    default=False,
    help="Write output to stdout instead of a file.",
)
@click.option(
    "--all",
    "include_all",
    is_flag=True,
    default=False,
    help="Download all time entries. The default is to download only billable time entries.",
)
@click.option(
    "-c",
    "--client",
    "client_ids",
    envvar="TOGGL_CLIENT_ID",
    help="An ID for a Toggl Client to filter for in reports. Can be supplied more than once.",
    metavar="CLIENT_ID",
    multiple=True,
    type=int,
)
@click.option(
    "-p",
    "--project",
    "project_ids",
    help="An ID for a Toggl Project to filter for in reports. Can be supplied more than once.",
    metavar="PROJECT_ID",
    multiple=True,
    type=int,
)
@click.option(
    "-t",
    "--task",
    "task_ids",
    help="An ID for a Toggl Project Task to filter for in reports. Can be supplied more than once.",
    metavar="TASK_ID",
    multiple=True,
    type=int,
)
@click.option(
    "-u",
    "--user",
    "user_ids",
    help="An ID for a Toggl User to filter for in reports. Can be supplied more than once.",
    metavar="USER_ID",
    multiple=True,
    type=int,
)
def download(
    start: datetime,
    end: datetime,
    format_key: str,
    output: str = "",
    stdout: bool = False,
    include_all: bool = False,
    client_ids: List[int] = [],
    project_ids: List[int] = [],
    task_ids: List[int] = [],
    user_ids: List[int] = [],
):
    """Download a Toggl time report and write as CSV."""
    time = TogglTime()
    to_stdout = stdout or output == "stdout"
    request_format = FORMATS.get(format_key)

    # Determine output destination
    if to_stdout:
        output_path = click.get_text_stream("stdout")
    elif not output:
        output_path = f"Toggl_time_entries_{start.strftime('%Y-%m-%d')}_{end.strftime('%Y-%m-%d')}.csv"
    else:
        output_path = output

    params = dict(
        start_date=start,
        end_date=end,
        output_path=output_path,
        request_format=request_format,
        output_cols=None if request_format == Format.JSON else time.TOGGL_CSV_DOWNLOAD_COLUMNS,
    )

    # By default include billable=True in params.
    # If --all was passed, do not add billable so callers can treat absence as "all".
    if not include_all:
        params.update(dict(billable=True))
    if client_ids:
        params.update(dict(client_ids=client_ids))
    if project_ids:
        params.update(dict(project_ids=project_ids))
    if task_ids:
        params.update(dict(task_ids=task_ids))
    if user_ids:
        params.update(dict(user_ids=user_ids))

    err = {"err": True} if to_stdout else {}

    click.echo("Downloading Toggl time entries with parameters:", **err)
    for k, v in params.items():
        click.echo(f"  {k}: {v}", **err)

    time.download(**params)

    click.echo(**err)
    if to_stdout:
        click.echo("Download complete: stdout", **err)
    else:
        click.echo(f"Download complete: ./{output_path}")
