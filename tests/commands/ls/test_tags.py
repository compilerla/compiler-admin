import pytest

from compiler_admin import Result
from compiler_admin.api.toggl import TogglWorkspace
from compiler_admin.commands.ls.tags import tags


@pytest.fixture(autouse=True)
def mock_workspace_get_tags(mocker):
    """Mock TogglWorkspace.get_tags for Track API detailed output."""
    mock_tags = [
        {
            "id": 123,
            "name": "tag-a",
            "at": "2024-01-01T00:00:00Z",
            "creator_id": 456,
            "deleted_at": None,
            "integration_ext_id": None,
            "integration_ext_type": None,
            "integration_provider": None,
            "permissions": ["edit", "delete"],
            "workspace_id": 789,
        },
        {
            "id": 456,
            "name": "tag-b",
            "at": "2024-01-01T00:00:00Z",
            "creator_id": 456,
            "deleted_at": None,
            "integration_ext_id": None,
            "integration_ext_type": None,
            "integration_provider": None,
            "permissions": ["edit", "delete"],
            "workspace_id": 789,
        },
    ]
    mock_response = mocker.Mock()
    mock_response.json.return_value = mock_tags
    mock = mocker.patch.object(TogglWorkspace, "get_tags")
    mock.return_value = mock_response
    return mock


def test_tags(cli_runner):
    result = cli_runner.invoke(tags, [])

    assert result.exit_code == Result.SUCCESS
    assert "tag-a" in result.output
    assert "tag-b" in result.output


def test_tags_json_format(cli_runner):
    """JSON format uses Track API and returns detailed data."""
    result = cli_runner.invoke(tags, ["--format", "json"])

    assert result.exit_code == Result.SUCCESS
    assert "creator_id" in result.output
    assert "at" in result.output
    assert "tag-a" in result.output


def test_tags_csv_format(cli_runner):
    """CSV format uses Track API and returns detailed fields."""
    result = cli_runner.invoke(tags, ["--format", "csv"])

    assert result.exit_code == Result.SUCCESS
    assert "id" in result.output
    assert "name" in result.output
    assert "creator_id" in result.output
    assert "tag-a" in result.output
    assert "123" in result.output


def test_tags_csv_excludes_internal(cli_runner):
    """Detailed output excludes internal/auxiliary Track API fields."""
    result = cli_runner.invoke(tags, ["--format", "csv"])

    assert result.exit_code == Result.SUCCESS
    assert "permissions" not in result.output
    assert "workspace_id" not in result.output
