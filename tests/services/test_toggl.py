import math
import sys
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path

import pandas as pd
import pytest

import compiler_admin.services.toggl
from compiler_admin import Format
from compiler_admin.services.toggl import TogglTime, TogglUsers, TogglUtils, __name__ as MODULE, files


@pytest.fixture(autouse=True)
def mock_environment(monkeypatch):
    monkeypatch.setenv("HARVEST_CLIENT_NAME", "Test_Client")
    monkeypatch.setenv("TOGGL_PROJECT_INFO", "notebooks/data/toggl-project-info-sample.json")
    monkeypatch.setenv("TOGGL_USER_INFO", "notebooks/data/toggl-user-info-sample.json")


@pytest.fixture
def mock_GoogleAccount(mocker):
    return mocker.patch(f"{MODULE}.GoogleAccount").return_value


@pytest.fixture()
def mock_user_info(mocker):
    return mocker.patch.object(TogglTime, "user_info")


@pytest.fixture
def mock_toggl_api_env(monkeypatch):
    monkeypatch.setenv("TOGGL_API_TOKEN", "token")
    monkeypatch.setenv("TOGGL_CLIENT_ID", "1234")
    monkeypatch.setenv("TOGGL_WORKSPACE_ID", "workspace")


@pytest.fixture
def spy_files(mocker):
    return mocker.patch.object(compiler_admin.services.toggl, "files", wraps=files)


class TestTogglTime:

    @pytest.fixture(autouse=True)
    def setup(self, mocker, mock_GoogleAccount):
        self.time = TogglTime()
        self.time.api_organization = mocker.Mock()
        self.time.api_reports = mocker.Mock()
        self.time.api_workspace = mocker.Mock()
        self.account = mock_GoogleAccount

    @pytest.fixture
    def mock_toggl_detailed_time_entries(self, toggl_file):
        mock_csv_bytes = Path(toggl_file).read_bytes()
        self.time.api_reports.detailed_time_entries.return_value.content = mock_csv_bytes
        return self.time.api_reports.detailed_time_entries

    def test_get_first_name_matching(self, mock_user_info):
        mock_user_info.return_value = {"email": {"First Name": "User"}}

        result = self.time._get_first_name("email")

        assert result == "User"

    def test_get_first_name_lookup_with_record(self, mock_user_info):
        email = "user@email.com"
        mock_user_info.return_value = {email: {"Data": 1234}}
        self.account.get_info.return_value = {"First Name": "User"}

        result = self.time._get_first_name(email)

        assert result == "User"
        assert mock_user_info.return_value[email]["First Name"] == "User"
        assert mock_user_info.return_value[email]["Data"] == 1234
        self.account.get_info.assert_called_once_with()

    def test_get_first_name_lookup_without_record(self, mock_user_info):
        email = "user@email.com"
        mock_user_info.return_value = {email: {}}
        self.account.get_info.return_value = {"First Name": "User"}

        result = self.time._get_first_name(email)

        assert result == "User"
        assert mock_user_info.return_value[email]["First Name"] == "User"
        assert list(mock_user_info.return_value[email].keys()) == ["First Name"]
        self.account.get_info.assert_called_once_with()

    def test_get_last_name_matching(self, mock_user_info):
        mock_user_info.return_value = {"email": {"Last Name": "User"}}

        result = self.time._get_last_name("email")

        assert result == "User"
        self.account.get_info.assert_not_called()

    def test_get_last_name_lookup_with_record(self, mock_user_info):
        email = "user@email.com"
        mock_user_info.return_value = {email: {"Data": 1234}}
        self.account.get_info.return_value = {"Last Name": "User"}

        result = self.time._get_last_name(email)

        assert result == "User"
        assert mock_user_info.return_value[email]["Last Name"] == "User"
        assert mock_user_info.return_value[email]["Data"] == 1234
        self.account.get_info.assert_called_once_with()

    def test_get_last_name_lookup_without_record(self, mock_user_info):
        email = "user@email.com"
        mock_user_info.return_value = {email: {}}
        self.account.get_info.return_value = {"Last Name": "User"}

        result = self.time._get_last_name(email)

        assert result == "User"
        assert mock_user_info.return_value[email]["Last Name"] == "User"
        assert list(mock_user_info.return_value[email].keys()) == ["Last Name"]
        self.account.get_info.assert_called_once_with()

    def test_str_timedelta(self):
        dt = "01:30:15"

        result = self.time._str_timedelta(dt)

        assert isinstance(result, timedelta)
        assert result.total_seconds() == (1 * 60 * 60) + (30 * 60) + 15

    def test_prepare_input(self, toggl_file, spy_files):
        df = self.time._prepare_input(toggl_file)

        spy_files.read_csv.assert_called_once()
        call_args = spy_files.read_csv.call_args
        assert (toggl_file,) in call_args
        assert call_args.kwargs["usecols"] == TogglTime.TOGGL_CSV_COLUMNS
        assert call_args.kwargs["parse_dates"] == ["Start date"]
        assert call_args.kwargs["cache_dates"] is True

        df_cols = df.columns.to_list()

        assert "First name" in df_cols
        assert "Last name" in df_cols
        assert df["Start date"].dtype.name == "datetime64[us]"
        assert df["Start time"].dtype.name == "timedelta64[us]"
        assert df["Duration"].dtype.name == "timedelta64[us]"
        assert df["Hours"].dtype.name == "float64"

        df = self.time._prepare_input(toggl_file, column_renames={"Start date": "SD", "Start time": "ST", "Duration": "D"})

        assert "Start date" not in df.columns
        assert "Start time" not in df.columns
        assert "Duration" not in df.columns
        assert df["SD"].dtype.name == "datetime64[us]"
        assert df["ST"].dtype.name == "timedelta64[us]"
        assert df["D"].dtype.name == "timedelta64[us]"

    def test_converters(self):
        assert self.time.converters.get("harvest") == self.time.convert_to_harvest
        assert self.time.converters.get("justworks") == self.time.convert_to_justworks
        assert self.time.converters.get("nope") is None

    def test_convert_to_harvest_mocked(self, toggl_file, spy_files):
        self.account.get_info.return_value = {}

        self.time.convert_to_harvest(toggl_file, client_name=None)

        spy_files.write_csv.assert_called_once()
        call_args = spy_files.write_csv.call_args
        assert sys.stdout in call_args[0]
        assert call_args.kwargs["columns"] == TogglTime.HARVEST_COLUMNS

    def test_convert_to_harvest_sample(self, toggl_file, harvest_file):
        self.account.get_info.return_value = {}
        output = None

        with StringIO() as output_data:
            self.time.convert_to_harvest(toggl_file, output_data, client_name="Test Client 123")
            output = output_data.getvalue()

        assert output
        assert isinstance(output, str)
        assert ",".join(TogglTime.HARVEST_COLUMNS) in output

        order = ["Date", "First name", "Hours"]
        sample_output_df = pd.read_csv(harvest_file).sort_values(order)
        output_df = pd.read_csv(StringIO(output)).sort_values(order)

        assert set(output_df.columns.to_list()) <= set(sample_output_df.columns.to_list())
        assert output_df["Client"].eq("Test Client 123").all()

    def test_convert_to_harvest_with_duplicates(self):
        # Test that seemingly duplicate time entries are disambiguated

        self.account.get_info.return_value = {"First Name": "Test", "Last Name": "User"}
        csv_input = """Email,Project,Task,Client,Start date,Start time,Duration,Description
    test@example.com,Compiler,Backend,ACME,2025-11-18,09:00:00,01:00:00,A task
    test@example.com,Compiler,Backend,ACME,2025-11-18,10:00:00,01:00:00,A task
    test@example.com,Compiler,Backend,ACME,2025-11-18,11:00:00,02:00:00,Another task
    """
        input_buffer = StringIO(csv_input)
        output_buffer = StringIO()

        self.time.convert_to_harvest(source_path=input_buffer, output_path=output_buffer, client_name="ACME")

        output_buffer.seek(0)
        df = pd.read_csv(output_buffer)

        assert df.loc[0, "Notes"] == "[Backend] A task (1/2)"
        assert df.loc[1, "Notes"] == "[Backend] A task (2/2)"
        assert df.loc[2, "Notes"] == "[Backend] Another task"

    def test_convert_to_justworks_mocked(self, toggl_file, spy_files):
        self.time.convert_to_justworks(toggl_file)

        spy_files.write_csv.assert_called_once()
        call_args = spy_files.write_csv.call_args
        assert sys.stdout in call_args[0]
        assert call_args.kwargs["columns"] == TogglTime.JUSTWORKS_COLUMNS

    def test_convert_to_justworks_sample(self, toggl_file, justworks_file):
        output = None

        with StringIO() as output_data:
            self.time.convert_to_justworks(toggl_file, output_data)
            output = output_data.getvalue()

        assert output
        assert isinstance(output, str)
        assert ",".join(TogglTime.JUSTWORKS_COLUMNS) in output

        order = ["Start Date", "First Name", "Regular Hours"]
        sample_output_df = pd.read_csv(justworks_file).sort_values(order)
        output_df = pd.read_csv(StringIO(output)).sort_values(order)

        assert set(output_df.columns.to_list()) <= set(sample_output_df.columns.to_list())
        assert output_df.shape == sample_output_df.shape

    def test_download_csv(self, mocker):
        dt = datetime(2024, 1, 1)
        mock_csv_bytes = b"\xef\xbb\xbfUser,Email,Client,Start date,Start time,Duration,Description\nuser@test.com,Project A,Client B,2024-01-01,09:00:00,01:00:00,Work"  # noqa: E501
        response = mocker.Mock(content=mock_csv_bytes)
        self.time.api_reports.detailed_time_entries.return_value = response

        df = self.time._download_csv(dt, dt)

        self.time.api_reports.detailed_time_entries.assert_called_once_with(dt, dt, Format.CSV)
        assert len(df) == 1
        assert df.iloc[0]["User"] == "user@test.com"

    def test_download_json_single_page(self, mocker):
        dt = datetime(2024, 1, 1)
        groups = [
            {
                "user_id": 1,
                "project_id": 100,
                "project_name": "Test Project",
                "row_number": 1,
                "time_entries": [
                    {"id": 1, "seconds": 3600, "start": "2024-01-01T08:00:00-08:00", "stop": "2024-01-01T09:00:00-08:00"}
                ],
            }
        ]
        response = mocker.Mock(json=mocker.Mock(return_value=groups))
        self.time.api_reports.detailed_time_entries.return_value = response

        df = self.time._download_json(dt, dt)

        self.time.api_reports.detailed_time_entries.assert_called_once_with(dt, dt, Format.JSON, per_page=200)
        assert len(df) == 1
        assert df.iloc[0]["project_name"] == "Test Project"
        assert "row_number" not in df.columns
        assert "time_entries" not in df.columns

    def test_download_json_paging(self, mocker):
        dt = datetime(2024, 1, 1)
        first_page = [
            {
                "user_id": i,
                "project_id": 100 + i,
                "project_name": f"Project {i}",
                "row_number": i,
                "time_entries": [
                    {"id": i, "seconds": 3600, "start": "2024-01-01T08:00:00-08:00", "stop": "2024-01-01T09:00:00-08:00"}
                ],
            }
            for i in range(1, 201)
        ]
        second_page = [
            {
                "user_id": 201,
                "project_id": 201,
                "project_name": "Project 201",
                "row_number": 201,
                "time_entries": [
                    {"id": 201, "seconds": 3600, "start": "2024-01-01T08:00:00-08:00", "stop": "2024-01-01T09:00:00-08:00"}
                ],
            }
        ]
        resp1 = mocker.Mock(json=mocker.Mock(return_value=first_page))
        resp1.headers = {"X-Next-Row-Number": "201"}
        resp2 = mocker.Mock(json=mocker.Mock(return_value=second_page))
        self.time.api_reports.detailed_time_entries.side_effect = [resp1, resp2]

        df = self.time._download_json(dt, dt)

        self.time.api_reports.detailed_time_entries.assert_any_call(dt, dt, Format.JSON, per_page=200)
        self.time.api_reports.detailed_time_entries.assert_any_call(dt, dt, Format.JSON, per_page=200, first_row_number=201)
        assert len(df) == 201
        assert df.iloc[0]["project_name"] == "Project 1"
        assert df.iloc[-1]["project_name"] == "Project 201"

    def test_download_json_last_page_exact_size(self, mocker):
        dt = datetime(2024, 1, 1)
        groups = [
            {
                "user_id": i,
                "project_id": 100 + i,
                "project_name": f"Project {i}",
                "row_number": i,
                "time_entries": [
                    {"id": i, "seconds": 3600, "start": "2024-01-01T08:00:00-08:00", "stop": "2024-01-01T09:00:00-08:00"}
                ],
            }
            for i in range(1, 201)
        ]
        response = mocker.Mock(json=mocker.Mock(return_value=groups))
        response.headers = {}
        self.time.api_reports.detailed_time_entries.return_value = response

        df = self.time._download_json(dt, dt)

        self.time.api_reports.detailed_time_entries.assert_called_once_with(dt, dt, Format.JSON, per_page=200)
        assert len(df) == 200

    def test_download_csv_writes_csv(self, mocker):
        dt = datetime(2024, 1, 1)
        mock_df = pd.DataFrame({"col": [1, 2, 3]})
        self.time._download_csv = mocker.Mock(return_value=mock_df)
        write_csv = mocker.patch.object(compiler_admin.services.toggl.files, "write_csv")

        self.time.download(dt, dt, "/tmp/out.csv", request_format=Format.CSV)  # nosec B108

        self.time._download_csv.assert_called_once_with(dt, dt)
        write_csv.assert_called_once_with("/tmp/out.csv", mock_df, columns=None)  # nosec B108

    def test_download_json_writes_json(self, mocker):
        dt = datetime(2024, 1, 1)
        mock_df = pd.DataFrame({"col": [1, 2, 3]})
        self.time._download_json = mocker.Mock(return_value=mock_df)
        write_csv = mocker.patch.object(compiler_admin.services.toggl.files, "write_csv")

        self.time.download(dt, dt, "/tmp/out.csv", request_format=Format.JSON)  # nosec B108

        self.time._download_json.assert_called_once_with(dt, dt)
        write_csv.assert_called_once_with("/tmp/out.csv", mock_df, columns=None)  # nosec B108

    @pytest.mark.usefixtures("mock_toggl_api_env")
    def test_lock(self):
        lock_date = datetime(2025, 10, 11)
        self.time.lock(lock_date)

        self.time.api_workspace.update_preferences.assert_called_once_with(report_locked_at="2025-10-11")

    def test_summarize(self, toggl_file):
        """Test that summarize returns a valid TimeSummary object."""
        summary = self.time.summarize(toggl_file)

        assert summary.earliest_date == date(2023, 1, 2)
        assert summary.latest_date == date(2023, 1, 30)
        assert summary.total_rows == 250
        assert math.isclose(summary.total_hours, 518.32, rel_tol=1e-5)
        assert len(summary.hours_per_project) > 0
        assert len(summary.hours_per_user_project) > 0


class TestTogglUsers:
    @pytest.fixture(autouse=True)
    def setup(self, mocker):
        self.users = TogglUsers()
        self.users.api_organization = mocker.Mock()
        self.users.api_reports = mocker.Mock()
        self.users.api_workspace = mocker.Mock()

    def test_get_organization_group(self, mocker):
        data = [{"name": "group1", "id": 1234}]
        self.users.api_organization.get_groups.return_value = mocker.Mock(json=mocker.Mock(return_value=data))
        kwargs = {"name": "group1"}

        output = self.users.get_organization_group("group1")

        assert output == data[0]
        self.users.api_organization.get_groups.assert_called_once_with(**kwargs)

    def test_get_organization_groups(self, mocker):
        data = [{"name": "group1", "id": 1234}, {"name": "group2", "id": 5678}]
        self.users.api_organization.get_groups.return_value = mocker.Mock(json=mocker.Mock(return_value=data))

        output = self.users.get_organization_groups()

        assert output == data
        self.users.api_organization.get_groups.assert_called_once_with()

    def test_get_organization_groups__group_names(self, mocker):
        data = [{"name": "group1", "id": 1234}, {"name": "group2", "id": 5678}]
        self.users.get_organization_group = mocker.Mock(side_effect=data)

        output = self.users.get_organization_groups(group_names=["group1", "group2"])

        assert output == data
        assert self.users.get_organization_group.call_count == 2
        assert self.users.get_organization_group.call_args_list == [mocker.call("group1"), mocker.call("group2")]

    def test_get_organization_users(self, mocker):
        data = {"user": "name"}
        self.users.api_organization.get_users.return_value = mocker.Mock(json=mocker.Mock(return_value=data))
        kwargs = dict(kwarg1=1, kwarg2="two")
        call_kwargs = {**kwargs, "active_status": "active"}

        output = self.users.get_organization_users(**kwargs)

        assert output == data
        self.users.api_organization.get_users.assert_called_once_with(**call_kwargs)

    def test_get_organization_users__groups(self, mocker):
        data = {"user": "name"}
        self.users.api_organization.get_users.return_value = mocker.Mock(json=mocker.Mock(return_value=data))
        call_kwargs = {"active_status": "active", "groups": "1234,5678"}

        output = self.users.get_organization_users(groups=[1234, 5678])

        assert output == data
        self.users.api_organization.get_users.assert_called_once_with(**call_kwargs)

    def test_get_organization_users__inactive(self, mocker):
        data = {"user": "name"}
        self.users.api_organization.get_users.return_value = mocker.Mock(json=mocker.Mock(return_value=data))
        call_kwargs = {"active_status": "inactive,invited"}

        output = self.users.get_organization_users(inactive=True)

        assert output == data
        self.users.api_organization.get_users.assert_called_once_with(**call_kwargs)

    def test_get_workspace_users(self, mocker):
        items = [{"id": 1, "email": "user@example.com"}]
        self.users.api_workspace.get_users.return_value = mocker.Mock(json=mocker.Mock(return_value={"items": items}))
        kwargs = dict(kwarg1=1, kwarg2="two")

        output = self.users.get_workspace_users(**kwargs)

        assert output == items
        self.users.api_workspace.get_users.assert_called_once_with(
            **kwargs,
            page=1,
            per_page=100,
        )

    def test_get_workspace_users__active(self, mocker):
        items = [{"id": 1, "email": "user@example.com"}]
        self.users.api_workspace.get_users.return_value = mocker.Mock(json=mocker.Mock(return_value={"items": items}))

        output = self.users.get_workspace_users(active=True)

        assert output == items
        self.users.api_workspace.get_users.assert_called_once_with(
            active=True,
            page=1,
            per_page=100,
        )

    def test_get_workspace_users__groups(self, mocker):
        items = [{"id": 1, "email": "user@example.com"}]
        self.users.api_workspace.get_users.return_value = mocker.Mock(json=mocker.Mock(return_value={"items": items}))

        output = self.users.get_workspace_users(groups=[1234, 5678])

        assert output == items
        self.users.api_workspace.get_users.assert_called_once_with(
            groups="1234,5678",
            page=1,
            per_page=100,
        )


class TestTogglUtils:
    @pytest.fixture(autouse=True)
    def setup(self, mocker):
        self.utils = TogglUtils()
        self.utils.api_reports = mocker.Mock()
        self.utils.api_workspace = mocker.Mock()

    def test_get_clients(self, mocker):
        data = [{"id": 1, "name": "Client A"}]
        response = mocker.Mock(json=mocker.Mock(return_value=data))
        self.utils.api_reports.list_clients.return_value = response

        output = self.utils.get_clients(ids=[1], name="Client A")

        assert output == data
        assert self.utils.api_reports.list_clients.call_count == 1
        assert self.utils.api_reports.list_clients.call_args_list[0] == mocker.call(
            start=None,
            ids=[1],
            name="Client A",
        )

    def test_get_projects(self, mocker):
        data = [{"id": i, "name": f"Project {i}"} for i in range(1, 201)]
        response = mocker.Mock(json=mocker.Mock(side_effect=[data, []]))
        self.utils.api_reports.list_projects.return_value = response

        output = self.utils.get_projects(
            client_ids=[1],
            ids=[11],
            is_active=True,
            is_billable=False,
            is_private=True,
            name="Project A",
        )

        assert output == data
        assert self.utils.api_reports.list_projects.call_count == 2
        assert self.utils.api_reports.list_projects.call_args_list[0] == mocker.call(
            start=None,
            client_ids=[1],
            ids=[11],
            is_active=True,
            is_billable=False,
            is_private=True,
            name="Project A",
        )

    def test_get_project_users(self, mocker):
        """Test with multiple projects resolved from client_ids."""
        all_users = [
            {
                "id": i,
                "project_id": 11 if i <= 50 else 22,
                "user_id": i * 10,
                "workspace_id": 1,
                "rate": 120,
                "labor_cost": 80,
                "user_name": f"User {i}",
            }
            for i in range(1, 52)
        ]
        resp = mocker.Mock(json=mocker.Mock(return_value=all_users))
        self.utils.api_workspace.get_project_users.return_value = resp
        # Mock the reports API to resolve client projects
        self.utils.api_reports.list_projects.return_value = mocker.Mock(
            json=mocker.Mock(return_value=[{"id": 11}, {"id": 22}])
        )

        output = self.utils.get_project_users(client_ids=[1])

        assert len(output) == 51
        # Should call get_project_users once with all project IDs as comma-separated string
        assert self.utils.api_workspace.get_project_users.call_count == 1
        assert self.utils.api_workspace.get_project_users.call_args == mocker.call(project_ids="11,22")

    def test_get_project_users_no_filter_uses_active_projects(self, mocker):
        """When no filters are given, only active projects are queried."""
        active_projects_resp = mocker.Mock(json=mocker.Mock(return_value=[{"id": 1}, {"id": 2}]))
        self.utils.api_reports.list_projects.return_value = active_projects_resp

        page_resp = mocker.Mock(
            json=mocker.Mock(
                return_value=[
                    {
                        "id": 1,
                        "project_id": 1,
                        "user_id": 1,
                        "workspace_id": 1,
                    },
                    {
                        "id": 2,
                        "project_id": 2,
                        "user_id": 2,
                        "workspace_id": 1,
                    },
                ]
            )
        )
        self.utils.api_workspace.get_project_users.return_value = page_resp

        output = self.utils.get_project_users()

        # Should call list_projects with is_active=True and page_size=200
        self.utils.api_reports.list_projects.assert_called_once_with(is_active=True, page_size=200)
        # Should call get_project_users once with all active project IDs
        assert self.utils.api_workspace.get_project_users.call_count == 1
        assert self.utils.api_workspace.get_project_users.call_args == mocker.call(project_ids="1,2")
        assert len(output) == 2

    def test_get_clients_paging(self, mocker):
        first_page = [{"id": i, "name": f"Client {i}"} for i in range(1, 201)]
        second_page = [{"id": 201, "name": "Client 201"}]
        self.utils.api_reports.list_clients.side_effect = [
            mocker.Mock(json=mocker.Mock(return_value=first_page)),
            mocker.Mock(json=mocker.Mock(return_value=second_page)),
        ]

        output = self.utils.get_clients(name="Client")

        assert len(output) == 201
        assert output[0]["id"] == 1
        assert output[-1]["id"] == 201
        assert self.utils.api_reports.list_clients.call_count == 2

    def test_get_projects_paging(self, mocker):
        first_page = [{"id": i, "name": f"Project {i}"} for i in range(1, 201)]
        second_page = [{"id": 201, "name": "Project 201"}]
        self.utils.api_reports.list_projects.side_effect = [
            mocker.Mock(json=mocker.Mock(return_value=first_page)),
            mocker.Mock(json=mocker.Mock(return_value=second_page)),
        ]

        output = self.utils.get_projects(client_ids=[1])

        assert len(output) == 201
        assert output[0]["id"] == 1
        assert output[-1]["id"] == 201
        assert self.utils.api_reports.list_projects.call_count == 2

    def test_get_clients_detailed(self, mocker):
        first_page = [{"id": i, "name": f"Client {i}", "archived": False} for i in range(1, 201)]
        second_page = [{"id": 201, "name": "Client 201", "archived": False}]
        response1 = mocker.Mock(json=mocker.Mock(return_value=first_page))
        response2 = mocker.Mock(json=mocker.Mock(return_value=second_page))
        self.utils.api_workspace.get_clients.side_effect = [response1, response2]

        output = self.utils.get_clients_detailed(ids=[1])

        assert len(output) == 201
        assert self.utils.api_workspace.get_clients.call_count == 2
        assert self.utils.api_workspace.get_clients.call_args_list[0] == mocker.call(
            per_page=200,
            page=1,
            id=[1],
        )

    def test_get_clients_detailed_excludes_internal(self, mocker):
        data = [{"id": 1, "name": "Client A", "total_count": 1, "permissions": {}, "wid": 789}]
        response = mocker.Mock(json=mocker.Mock(return_value=data))
        self.utils.api_workspace.get_clients.return_value = response

        # The service returns raw API data; filtering happens in the CLI layer.
        output = self.utils.get_clients_detailed()

        assert output == data

    def test_get_tags(self, mocker):
        """Test that get_tags calls the Track API and returns tag data."""
        data = [
            {"id": 1, "name": "tag-a", "creator_id": 100, "workspace_id": 1},
            {"id": 2, "name": "tag-b", "creator_id": 100, "workspace_id": 1},
        ]
        response = mocker.Mock(json=mocker.Mock(return_value=data))
        self.utils.api_workspace.get_tags.return_value = response

        output = self.utils.get_tags()

        assert len(output) == 2
        assert self.utils.api_workspace.get_tags.call_count == 1
        assert self.utils.api_workspace.get_tags.call_args == mocker.call(per_page=200, page=1)

    def test_get_tags_paging(self, mocker):
        """Test that get_tags handles pagination."""
        first_page = [{"id": i, "name": f"tag-{i}", "creator_id": 100, "workspace_id": 1} for i in range(1, 201)]
        second_page = [{"id": 201, "name": "tag-201", "creator_id": 100, "workspace_id": 1}]
        response1 = mocker.Mock(json=mocker.Mock(return_value=first_page))
        response2 = mocker.Mock(json=mocker.Mock(return_value=second_page))
        self.utils.api_workspace.get_tags.side_effect = [response1, response2]

        output = self.utils.get_tags()

        assert len(output) == 201
        assert self.utils.api_workspace.get_tags.call_count == 2
