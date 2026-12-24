import io
from datetime import datetime

import pytest

from compiler_admin import FORMATS, Format, Result
from compiler_admin.commands.time.download import TZINFO, __name__ as MODULE, download, prior_month_end, prior_month_start
from compiler_admin.services.toggl import TogglTime


@pytest.fixture
def mock_local_now(mocker):
    dt = datetime(2024, 9, 25, tzinfo=TZINFO)
    mocker.patch(f"{MODULE}.local_now", return_value=dt)
    return dt


@pytest.fixture
def mock_time_download(mocker):
    return mocker.patch.object(TogglTime, "download")


def test_prior_month_start(mock_local_now):
    start = prior_month_start()

    assert start.year == 2024
    assert start.month == 8
    assert start.day == 1
    assert start.tzinfo == TZINFO


def test_prior_month_end(mock_local_now):
    end = prior_month_end()

    assert end.year == 2024
    assert end.month == 8
    assert end.day == 31
    assert end.tzinfo == TZINFO


def test_download(cli_runner, mock_local_now, mock_time_download):
    args = [
        "--start",
        mock_local_now.strftime("%Y-%m-%d"),
        "--end",
        mock_local_now.strftime("%Y-%m-%d"),
        "--output",
        "output",
        "-c",
        1,
        "-c",
        2,
        "-p",
        3,
        "-p",
        4,
        "-t",
        5,
        "-t",
        6,
        "-u",
        7,
        "-u",
        8,
    ]

    result = cli_runner.invoke(download, args)

    assert result.exit_code == Result.SUCCESS
    mock_time_download.assert_called_once_with(
        start_date=mock_local_now,
        end_date=mock_local_now,
        output_path="output",
        request_format=Format.CSV,
        billable=True,
        output_cols=TogglTime.TOGGL_CSV_DOWNLOAD_COLUMNS,
        client_ids=(1, 2),
        project_ids=(3, 4),
        task_ids=(5, 6),
        user_ids=(7, 8),
    )


def test_download_default(cli_runner, mock_time_download):
    expected_start, expected_end = prior_month_start(), prior_month_end()

    result = cli_runner.invoke(download, [])

    assert result.exit_code == Result.SUCCESS
    mock_time_download.assert_called_once()
    call = mock_time_download.mock_calls[0]

    actual_start = call.kwargs["start_date"]
    assert actual_start.year == expected_start.year
    assert actual_start.month == expected_start.month
    assert actual_start.day == expected_start.day

    actual_end = call.kwargs["end_date"]
    assert actual_end.year == expected_end.year
    assert actual_end.month == expected_end.month
    assert actual_end.day == expected_end.day

    assert (
        call.kwargs["output_path"]
        == f"Toggl_time_entries_{expected_start.strftime('%Y-%m-%d')}_{expected_end.strftime('%Y-%m-%d')}.csv"
    )
    assert call.kwargs["output_cols"] == TogglTime.TOGGL_CSV_DOWNLOAD_COLUMNS
    assert call.kwargs["billable"] is True


def test_download_client_envvar(cli_runner, monkeypatch, mock_time_download):
    monkeypatch.setenv("TOGGL_CLIENT_ID", "1234")

    result = cli_runner.invoke(download, [])

    assert result.exit_code == Result.SUCCESS
    mock_time_download.assert_called_once()
    call = mock_time_download.mock_calls[0]
    assert call.kwargs["client_ids"] == (1234,)


def test_download_all(cli_runner, mock_time_download):
    result = cli_runner.invoke(download, ["--all"])

    assert result.exit_code == Result.SUCCESS
    mock_time_download.assert_called_once()
    call = mock_time_download.mock_calls[0]
    assert "billable" not in call.kwargs


@pytest.mark.parametrize("format_key,format", FORMATS.items())
def test_download_request_format(cli_runner, mock_time_download, format_key, format):
    result = cli_runner.invoke(download, ["--request", format_key])

    assert result.exit_code == Result.SUCCESS
    mock_time_download.assert_called_once()
    call = mock_time_download.mock_calls[0]
    assert call.kwargs["request_format"] == format
    assert call.kwargs["output_cols"] is None if format == Format.JSON else TogglTime.TOGGL_CSV_DOWNLOAD_COLUMNS


def test_download_stdout_flag(cli_runner, mock_time_download, mock_local_now):
    result = cli_runner.invoke(download, ["--stdout"])

    assert result.exit_code == Result.SUCCESS
    mock_time_download.assert_called_once()
    call = mock_time_download.mock_calls[0]
    assert isinstance(call.kwargs["output_path"], io.TextIOBase)


def test_download_stdout_option(cli_runner, mock_time_download, mock_local_now):
    result = cli_runner.invoke(download, ["--output", "stdout"])

    assert result.exit_code == Result.SUCCESS
    mock_time_download.assert_called_once()
    call = mock_time_download.mock_calls[0]
    assert isinstance(call.kwargs["output_path"], io.TextIOBase)


def test_download_stdout_completion_message(cli_runner, mock_time_download, mock_local_now):
    result = cli_runner.invoke(download, ["--stdout"])

    assert result.exit_code == Result.SUCCESS
    assert "Download complete: stdout" in result.output


def test_download_default_completion_message(cli_runner, mock_time_download, mock_local_now):
    result = cli_runner.invoke(download, [])

    assert result.exit_code == Result.SUCCESS
    # Should contain "Download complete:" followed by a filename pattern
    assert "Download complete: ./Toggl_time_entries_" in result.output
