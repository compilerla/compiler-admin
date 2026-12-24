import io
import logging
import os
import sys
from datetime import datetime
from functools import cache
from typing import TextIO

import pandas as pd

import compiler_admin.services.files as files
from compiler_admin import Format
from compiler_admin.api.toggl import TogglOrganization, TogglReports, TogglWorkspace
from compiler_admin.services.google import GoogleAccount
from compiler_admin.services.time import TimeSummary

_logger = logging.getLogger(__name__)
if not _logger.handlers:
    _logger.addHandler(logging.StreamHandler(sys.stderr))
    _logger.setLevel(logging.INFO)

GROUPS = dict(contractors="Contractors", service_accounts="Service Accounts", staff="Staff", partners="Partners")


class TogglService:
    def __init__(self):
        token = os.environ.get("TOGGL_API_TOKEN")
        workspace = os.environ.get("TOGGL_WORKSPACE_ID")
        organization = os.environ.get("TOGGL_ORGANIZATION_ID")
        self.api_organization = TogglOrganization(token, workspace, organization)
        self.api_reports = TogglReports(token, workspace)
        self.api_workspace = TogglWorkspace(token, workspace, organization)

    def _paginate_cursor(self, fetch_fn, params, extract_fn=None, extract_data=None, page_size: int = 200) -> list[dict]:
        """Cursor-based pagination: last-item ID is used as the cursor for the next page."""
        results: list[dict] = []
        seen_ids: set[int] = set()
        start_cursor = None
        extract_fn = extract_fn or (lambda x: x)
        extract_data = extract_data or (lambda x: x)

        while True:
            response = fetch_fn(start=start_cursor, **params)
            data = extract_data(response.json())
            if not data:
                break

            new_items = [item for item in data if item.get("id") not in seen_ids]
            if not new_items:
                break

            results.extend(extract_fn(new_items))
            seen_ids.update(item.get("id") for item in new_items if item.get("id") is not None)

            last_id = data[-1].get("id")
            if last_id is None:
                break
            if start_cursor is not None and last_id <= start_cursor:
                break
            if len(data) < page_size:
                break

            start_cursor = last_id

        return results

    def _paginate_page(self, fetch_fn, params, extract_fn=None, extract_data=None, per_page: int = 200) -> list[dict]:
        """Page-based pagination using page/per_page query parameters."""
        results: list[dict] = []
        seen_ids: set[int] = set()
        page = 1
        extract_fn = extract_fn or (lambda x: x)
        extract_data = extract_data or (lambda x: x)

        while True:
            response = fetch_fn(page=page, per_page=per_page, **params)
            data = extract_data(response.json())
            if not data:
                break

            new_items = [item for item in data if item.get("id") not in seen_ids]
            if not new_items:
                break

            results.extend(extract_fn(new_items))
            seen_ids.update(item.get("id") for item in new_items if item.get("id") is not None)

            if len(data) < per_page:
                break

            page += 1

        return results

    def _paginate_header_cursor(
        self, fetch_fn, params, extract_fn=None, extract_data=None, page_size: int = 200
    ) -> list[dict]:
        """Header-cursor pagination: X-Next-Row-Number header is used as the cursor."""
        results: list[dict] = []
        seen_rows: set[int] = set()
        extract_fn = extract_fn or (lambda x: x)
        extract_data = extract_data or (lambda x: x)
        first_row_number: int | None = None

        if page_size:
            params["per_page"] = page_size

        while True:
            if first_row_number is not None:
                params["first_row_number"] = first_row_number

            response = fetch_fn(**params)
            data = extract_data(response.json())
            if not data:
                break

            new_items = [item for item in data if item.get("row_number") not in seen_rows]
            if not new_items:
                break

            results.extend(extract_fn(new_items))
            seen_rows.update(item.get("row_number") for item in new_items if item.get("row_number") is not None)

            # Extract the cursor from the X-Next-Row-Number header
            first_row_number = response.headers.get("X-Next-Row-Number")
            if first_row_number is None:
                break

            # Parse as int (header value is a string)
            try:
                first_row_number = int(first_row_number)
            except (ValueError, TypeError):
                break

        return results


class TogglTime(TogglService):
    # input columns needed for conversion
    TOGGL_CSV_COLUMNS = ["Email", "Project", "Task", "Client", "Start date", "Start time", "Duration", "Description"]

    # download output CSV columns (includes Tags from Toggl detailed report)
    TOGGL_CSV_DOWNLOAD_COLUMNS = TOGGL_CSV_COLUMNS + ["Tags"]

    # default output CSV columns for Harvest
    HARVEST_COLUMNS = ["Date", "Client", "Project", "Task", "Notes", "Hours", "First name", "Last name"]
    # default output CSV columns for Justworks
    JUSTWORKS_COLUMNS = ["First Name", "Last Name", "Work Email", "Start Date", "End Date", "Regular Hours"]

    def __init__(self):
        super().__init__()
        self.converters = {"harvest": self.convert_to_harvest, "justworks": self.convert_to_justworks}

    @cache
    def project_info(self):
        """Cache of previously seen project information, keyed on Toggl project name."""
        return files.JsonFileCache("TOGGL_PROJECT_INFO")

    @cache
    def user_info(self):
        """Cache of previously seen user information, keyed on email."""
        return files.JsonFileCache("TOGGL_USER_INFO")

    def _download_csv(self, start_date, end_date, **kwargs) -> pd.DataFrame:
        """Download a CSV report of Toggl time entries for the given date range."""
        response = self.api_reports.detailed_time_entries(start_date, end_date, Format.CSV, **kwargs)
        # the raw response has these initial 3 bytes:
        #
        #   b"\xef\xbb\xbfUser,Email,Client..."
        #
        # \xef\xbb\xb is the Byte Order Mark (BOM) sometimes used in unicode text files
        # these 3 bytes indicate a utf-8 encoded text file
        #
        # See more
        #  - https://en.wikipedia.org/wiki/Byte_order_mark
        #  - https://stackoverflow.com/a/50131187
        csv = response.content.decode("utf-8-sig")

        return pd.read_csv(io.StringIO(csv))

    def _download_json(self, start_date, end_date, **kwargs) -> pd.DataFrame:
        """Download a JSON report of Toggl time entries for the given date range."""
        # paginate through all records for these params
        fetch = lambda **kw: self.api_reports.detailed_time_entries(start_date, end_date, Format.JSON, **kw)  # noqa: E731
        all_entries = self._paginate_header_cursor(fetch, kwargs)
        # flatten nested time_entries with their metadata
        records = []
        for group in all_entries:
            meta = {**group}
            # we don't need row_number anymore since pagination is done
            meta.pop("row_number", None)
            # merge any nested time_entries with top-level metadata
            # there should be only a single entry, but iterate just in case
            time_entries = meta.pop("time_entries", [])
            for entry in time_entries:
                records.append({**meta, **entry})

        return pd.DataFrame(records)

    def _get_name(self, email: str, name_key) -> str:
        """Get cached name or query from Google."""
        info = self.user_info()
        user = info.get(email)
        name = user.get(name_key) if user else None
        if name is None:
            user = GoogleAccount(email).get_info()
            name = user.get(name_key) if user else None
            if email in info:
                info[email].update(user)
            else:
                info[email] = user
        return name

    def _get_first_name(self, email: str) -> str:
        """Get cached last name or query from Google."""
        return self._get_name(email, "First Name")

    def _get_last_name(self, email: str):
        """Get cached last name or query from Google."""
        return self._get_name(email, "Last Name")

    def _prepare_input(self, source_path: str | TextIO, column_renames: dict = {}) -> pd.DataFrame:
        """Parse and prepare CSV data from `source_path` into an initial `pandas.DataFrame`."""
        df = files.read_csv(source_path, usecols=self.TOGGL_CSV_COLUMNS, parse_dates=["Start date"], cache_dates=True)

        df["Start time"] = df["Start time"].apply(self._str_timedelta)
        df["Duration"] = df["Duration"].apply(self._str_timedelta)

        # assign First and Last name
        df["First name"] = df["Email"].apply(self._get_first_name)
        df["Last name"] = df["Email"].apply(self._get_last_name)

        # calculate hours as a decimal from duration timedelta
        df["Hours"] = (df["Duration"].dt.total_seconds() / 3600).round(2)

        # if there is a Task column, prepend to the Description column and remove
        if "Task" in df.columns:
            df["Description"] = df.apply(
                lambda row: (f"[{row['Task']}] {row['Description']}" if pd.notna(row["Task"]) else row["Description"]), axis=1
            )
            df.drop(columns=["Task"], inplace=True)

        df.sort_values(["Start date", "Start time", "Email"], inplace=True)

        if column_renames:
            df.rename(columns=column_renames, inplace=True)

        return df

    def _str_timedelta(self, td: str):
        """Convert a string formatted duration (e.g. 01:30) to a timedelta."""
        return pd.to_timedelta(pd.to_datetime(td, format="%H:%M:%S").strftime("%H:%M:%S"))

    def convert_to_harvest(
        self,
        source_path: str | TextIO = sys.stdin,
        output_path: str | TextIO = sys.stdout,
        output_cols: list[str] = HARVEST_COLUMNS,
        client_name: str = None,
        **kwargs,
    ):
        """Convert Toggl formatted entries in source_path to equivalent Harvest formatted entries.

        Args:
            source_path: The path to a readable CSV file of Toggl time entries; or a readable buffer of the same.

            output_path: The path to a CSV file where Harvest time entries will be written; or a writeable buffer for the same.

            output_cols (list[str]): A list of column names for the output

            client_name (str): The value to assign in the output "Client" field

        Returns:
            None. Either prints the resulting CSV data or writes to output_path.
        """
        if client_name is None:
            client_name = os.environ.get("HARVEST_CLIENT_NAME")

        source = self._prepare_input(
            source_path=source_path, column_renames={"Project": "Project", "Description": "Notes", "Start date": "Date"}
        )

        # update static calculated columns
        source["Client"] = client_name
        source["Task"] = "Project Consulting"

        # get cached project name if any, keyed on Toggl project name
        info = self.project_info()
        source["Project"] = source["Project"].apply(lambda x: info.get(key=x, default=x))

        # find duplicates based on a subset of columns
        cols = ["Date", "Hours", "First name", "Last name", "Notes"]
        is_duplicate = source.duplicated(subset=cols, keep=False)

        if is_duplicate.any():
            # Create a counter for the duplicate rows
            counter = source[is_duplicate].groupby(cols).cumcount() + 1
            group_size = source[is_duplicate].groupby(cols)["Notes"].transform("size")

            # Update the 'Notes' column with the counter
            source.loc[is_duplicate, "Notes"] = (
                source.loc[is_duplicate, "Notes"] + " (" + counter.astype(str) + "/" + group_size.astype(str) + ")"
            )

        files.write_csv(output_path, source, columns=output_cols)

    def convert_to_justworks(
        self,
        source_path: str | TextIO = sys.stdin,
        output_path: str | TextIO = sys.stdout,
        output_cols: list[str] = JUSTWORKS_COLUMNS,
        **kwargs,
    ):
        """Convert Toggl formatted entries in source_path to equivalent Justworks formatted entries.

        Args:
            source_path: The path to a readable CSV file of Toggl time entries; or a readable buffer of the same.

            output_path: The path to a CSV file where Harvest time entries will be written; or a writeable buffer for the same.

            output_cols (list[str]): A list of column names for the output

        Returns:
            None. Either prints the resulting CSV data or writes to output_path.
        """
        source = self._prepare_input(
            source_path=source_path,
            column_renames={
                "Email": "Work Email",
                "First name": "First Name",
                "Hours": "Regular Hours",
                "Last name": "Last Name",
                "Start date": "Start Date",
            },
        )

        # aggregate hours per person per day
        cols = ["Work Email", "First Name", "Last Name", "Start Date"]
        people = source.sort_values(cols).groupby(cols, observed=False)
        people_agg = people.agg({"Regular Hours": "sum"})
        people_agg.reset_index(inplace=True)

        # aggregate hours per person and rollup to the week (starting on Sunday)
        cols = ["Work Email", "First Name", "Last Name"]
        weekly_agg = people_agg.groupby(cols).resample("W", label="left", on="Start Date")
        weekly_agg = weekly_agg["Regular Hours"].sum().reset_index()

        # calculate the week end date (the following Saturday)
        weekly_agg["End Date"] = weekly_agg["Start Date"] + pd.Timedelta(days=6)

        files.write_csv(output_path, weekly_agg, columns=output_cols)

    def download(
        self,
        start_date: datetime,
        end_date: datetime,
        output_path: str | TextIO = sys.stdout,
        output_cols: list[str] | None = None,
        request_format: int = Format.CSV,
        **kwargs,
    ):
        """Download a report from Toggl of detailed time entries for the given date range.

        Args:
            start_date (datetime): The beginning of the reporting period.
            end_date (str): The end of the reporting period.
            output_path: The path to a file where Toggl time entries will be written; or a writeable buffer for the same.
            output_cols (list[str]): A list of column names for the output (ignored for JSON format).
            request_format (int): The time entry request format. Use the `compiler_admin.Format` helper class.

        Extra kwargs are passed along in the POST request body.

        Returns:
            None. Either prints the resulting data or writes to output_path (as CSV).
        """
        if request_format == Format.JSON:
            # we output all cols for JSON, so override to None
            output_cols = None
            df = self._download_json(start_date, end_date, **kwargs)
        else:
            df = self._download_csv(start_date, end_date, **kwargs)

        files.write_csv(output_path, df, columns=output_cols)

    def lock(self, lock_date: datetime):
        """Lock time entries on the given date in the Toggl workspace.

        Args:
            lock_date (datetime): The date to lock time entries.
        """
        lock_date_str = lock_date.strftime("%Y-%m-%d")
        self.api_workspace.update_preferences(report_locked_at=lock_date_str)

    def normalize_summary(self, toggl_summary: TimeSummary) -> TimeSummary:
        """Normalize a Toggl TimeSummary to match the Harvest format."""
        info = self.project_info()
        new_summary = TimeSummary(
            earliest_date=toggl_summary.earliest_date,
            latest_date=toggl_summary.latest_date,
            total_rows=toggl_summary.total_rows,
            total_hours=toggl_summary.total_hours,
        )

        for project, hours in toggl_summary.hours_per_project.items():
            harvest_project = info.get(key=project, default=project)
            new_summary.hours_per_project[harvest_project] = hours

        for email, projects in toggl_summary.hours_per_user_project.items():
            first_name = self._get_first_name(email)
            last_name = self._get_last_name(email)
            user = f"{first_name} {last_name}"
            new_summary.hours_per_user_project[user] = {}
            for project, hours in projects.items():
                harvest_project = info.get(key=project, default=project)
                new_summary.hours_per_user_project[user][harvest_project] = hours

        return new_summary

    def summarize(self, path: str | TextIO) -> TimeSummary:
        """Summarize a Toggl CSV file.

        Args:
            path (str | TextIO): The path to a readable CSV file of Toggl time entries; or a readable buffer of the same.

        Returns:
            TimeSummary: A summary of the time entries.
        """
        source = files.read_csv(path, usecols=self.TOGGL_CSV_COLUMNS, parse_dates=["Start date"], cache_dates=True)

        # calculate hours as a decimal from duration string
        source["Hours"] = (pd.to_timedelta(source["Duration"]).dt.total_seconds() / 3600).round(2)

        summary = TimeSummary(
            earliest_date=source["Start date"].min().date(),
            latest_date=source["Start date"].max().date(),
            total_rows=len(source),
            total_hours=source["Hours"].sum(),
        )

        # Group by Project to get hours per project
        project_hours = source.groupby(["Project"])["Hours"].sum().to_dict()
        summary.hours_per_project = project_hours

        # Group by User and Project to get hours per user/project
        user_project_hours = source.groupby(["Email", "Project"])["Hours"].sum().to_dict()
        # create a nested dict of the form {user: {project: hours}}
        for (email, project), hours in user_project_hours.items():
            if email not in summary.hours_per_user_project:
                summary.hours_per_user_project[email] = {}
            summary.hours_per_user_project[email][project] = hours

        return summary


class TogglUtils(TogglService):
    # Integer fields that must not be floats in JSON/CSV output
    CLIENT_INT_FIELDS = {"id", "creator_id"}
    PROJECT_INT_FIELDS = {"id", "cid", "client_id", "workspace_id"}
    PROJECT_USER_INT_FIELDS = {"id", "user_id", "project_id", "workspace_id"}
    TAG_INT_FIELDS = {"id", "creator_id", "workspace_id"}

    def _normalize_int_fields(self, data: list[dict], int_fields: set[str]) -> list[dict]:
        """Convert known integer fields from float to int to avoid .0 in output."""
        normalized = []
        for item in data:
            normalized_item = dict(item)
            for field in int_fields:
                if field in normalized_item and isinstance(normalized_item[field], float):
                    normalized_item[field] = int(normalized_item[field])
            normalized.append(normalized_item)
        return normalized

    def get_clients(self, ids: list[int] | None = None, name: str | None = None) -> list[dict]:
        """Get a filtered list of Toggl clients, paging until all results are returned."""
        params: dict[str, object] = {}
        if ids is not None:
            params["ids"] = ids
        if name is not None:
            params["name"] = name

        fetch = lambda **kw: self.api_reports.list_clients(**kw)  # noqa: E731
        return self._paginate_cursor(fetch, params)

    def get_clients_detailed(self, ids: list[int] | None = None, name: str | None = None) -> list[dict]:
        """Get all clients from the Toggl workspace with full Track API data.

        Uses the Track API to retrieve all available client fields, including
        archived status, notes, and integration metadata.

        Args:
            ids: Optional client IDs to filter by.
            name: Optional client name filter.

        Returns:
            list[dict]: List of client records with full Track API fields.
        """
        params: dict[str, object] = {}
        if ids is not None:
            params["id"] = ids
        if name is not None:
            params["name"] = name

        fetch = lambda **kw: self.api_workspace.get_clients(**kw)  # noqa: E731
        extract = lambda x: self._normalize_int_fields(x, self.CLIENT_INT_FIELDS)  # noqa: E731
        return self._paginate_page(fetch, params, extract)

    def get_projects(
        self,
        client_ids: list[int] | None = None,
        ids: list[int] | None = None,
        is_active: bool | None = None,
        is_billable: bool | None = None,
        is_private: bool | None = None,
        name: str | None = None,
    ) -> list[dict]:
        """Get a filtered list of Toggl projects, paging until all results are returned."""
        params: dict[str, object] = {}
        if client_ids is not None:
            params["client_ids"] = client_ids
        if ids is not None:
            params["ids"] = ids
        if is_active is not None:
            params["is_active"] = is_active
        if is_billable is not None:
            params["is_billable"] = is_billable
        if is_private is not None:
            params["is_private"] = is_private
        if name is not None:
            params["name"] = name

        fetch = lambda **kw: self.api_reports.list_projects(**kw)  # noqa: E731
        return self._paginate_cursor(fetch, params)

    def get_projects_detailed(
        self,
        client_ids: list[int] | None = None,
        ids: list[int] | None = None,
        is_active: bool | None = None,
        is_billable: bool | None = None,
        is_private: bool | None = None,
        name: str | None = None,
    ) -> list[dict]:
        """Get all projects from the Toggl workspace with full Track API data.

        Uses the Track API to retrieve all available project fields, including
        rate, estimated_hours, fixed_fee, start_date, end_date, and more.

        Args:
            client_ids: Optional client IDs to filter by.
            ids: Optional project IDs to filter by.
            is_active: Filter for active/inactive projects.
            is_billable: Filter for billable/non-billable projects.
            is_private: Filter for private/public projects.
            name: Optional project name filter.

        Returns:
            list[dict]: List of project records with full Track API fields.
        """
        params: dict[str, object] = {}
        if client_ids is not None:
            params["client_id"] = client_ids
        if ids is not None:
            params["id"] = ids
        if is_active is not None:
            params["active"] = str(is_active).lower()
        if is_billable is not None:
            params["billable"] = str(is_billable).lower()
        if is_private is not None:
            params["is_private"] = str(is_private).lower()
        if name is not None:
            params["name"] = name

        fetch = lambda **kw: self.api_workspace.get_projects(**kw)  # noqa: E731
        extract = lambda x: self._normalize_int_fields(x, self.PROJECT_INT_FIELDS)  # noqa: E731
        return self._paginate_page(fetch, params, extract)

    def get_project_users(self, client_ids: list[int] | None = None, project_ids: list[int] | None = None) -> list[dict]:
        """Get all project users from the Toggl workspace using the Track API.

        Uses the non-paginated GET /project_users endpoint with project_ids filter
        to retrieve project-user assignments including rate and labor cost.

        The paginated POST /project_users/paginated endpoint was found to return
        ALL workspace project users regardless of the project_ids filter, so we
        use the non-paginated GET /project_users?project_ids=X endpoint instead.

        Args:
            client_ids: Optional client IDs to filter by.
            project_ids: Optional project IDs to filter by.

        Returns:
            list[dict]: List of project-user records.
        """
        results: list[dict] = []

        # Resolve the list of project IDs to query.
        # If client_ids is provided without project_ids, we first need to
        # resolve the client's projects to pass as project_ids.
        ids_to_query: list[int] | None = project_ids
        if client_ids is not None and project_ids is None:
            # Resolve client projects via the Reports API
            _logger.info("Resolving projects for client_ids=%s", client_ids)
            client_projects = self.api_reports.list_projects(client_ids=client_ids, page_size=200).json()
            _logger.info("Resolved %d projects for client_ids=%s", len(client_projects), client_ids)
            ids_to_query = [p["id"] for p in client_projects]
        if ids_to_query is None:
            # No filter — only fetch active projects to avoid hitting rate limits
            # on archived projects that have no users.
            _logger.info("Fetching active projects (no filter provided)")
            active_projects = self.api_reports.list_projects(is_active=True, page_size=200).json()
            _logger.info("Found %d active projects", len(active_projects))
            ids_to_query = [p["id"] for p in active_projects]

        project_ids_str = ",".join(str(pid) for pid in ids_to_query)
        _logger.info("Fetching project users for %d projects: %s", len(ids_to_query), project_ids_str)

        # Use GET /project_users?project_ids=X (comma-separated, plural).
        # The paginated POST endpoint was found to ignore project_ids and return
        # all workspace project users, causing ~590 requests for 21 projects.
        response = self.api_workspace.get_project_users(project_ids=project_ids_str)
        data = response.json()
        _logger.info("Got %d project users for %d projects", len(data), len(ids_to_query))
        results.extend(self._normalize_int_fields(data, self.PROJECT_USER_INT_FIELDS))

        return results

    def get_tags(self) -> list[dict]:
        """Get all tags from the Toggl workspace with full Track API data.

        Uses the Track API to retrieve all available tag fields, including
        creator_id, integration metadata, and permissions.

        Returns:
            list[dict]: List of tag records with full Track API fields.
        """
        fetch = lambda **kw: self.api_workspace.get_tags(**kw)  # noqa: E731
        extract = lambda x: self._normalize_int_fields(x, self.TAG_INT_FIELDS)  # noqa: E731
        return self._paginate_page(fetch, {}, extract)


class TogglUsers(TogglService):
    def get_organization_group(self, name: str) -> dict:
        """Get group of users from the Toggl organization.

        Args:
            name (str): The name of the group.

        Returns:
            dict: The resulting JSON data of the group.
        """
        response = self.api_organization.get_groups(name=name)
        json = response.json()
        return json[0] if json else None

    def get_organization_groups(self, group_names: list[str] = []) -> list[dict]:
        """Get a list of users from the Toggl organization.

        Args:
            group_names (list[str]): Return only groups with a name matching one of the provided names.

        Returns:
            list[dict]: The resulting JSON data of groups.
        """
        data = []

        if len(group_names) > 0:
            for group in group_names:
                json = self.get_organization_group(group)
                data.extend([json])
        else:
            response = self.api_organization.get_groups()
            json = response.json()
            data.extend(json)

        return data

    def get_organization_users(self, inactive: bool = False, groups: list[str] = [], **kwargs) -> dict:
        """Get a list of users from the Toggl organization.

        Args:
            inactive (bool): True to get inactive users. False (the default) to get only active users.
            groups (list[str]): An optional list of Toggl group ids, returning only users in any one of the given groups.

        Returns:
            dict: The resulting JSON data of users.
        """
        if inactive:
            active_status = "inactive,invited"
        else:
            active_status = "active"
        kwargs["active_status"] = active_status

        if groups:
            kwargs["groups"] = ",".join((str(g) for g in groups))

        response = self.api_organization.get_users(**kwargs)
        json = response.json()

        return json

    def get_workspace_users(
        self,
        active: bool | None = None,
        groups: list[int] | None = None,
        **kwargs,
    ) -> list[dict]:
        """Get a list of users from the Toggl workspace with full user information.

        Returns full user information including email, name, avatar, rate, labor cost,
        role, timezone, and group membership.

        Args:
            active: Filter by active status. True for active only, False for inactive,
                    None for all.
            groups: Optional list of Toggl group IDs, returning only users in those groups.
            **kwargs: Additional query parameters passed to the API.

        Returns:
            list[dict]: List of workspace user records.
        """
        extra: dict[str, object] = {}
        if active is not None:
            extra["active"] = active
        if groups is not None:
            extra["groups"] = ",".join(str(g) for g in groups)

        combined = {k: v for k, v in {**extra, **kwargs}.items() if k not in ("page", "per_page")}
        fetch = lambda **kw: self.api_workspace.get_users(**combined, **kw)  # noqa: E731
        extract = lambda d: d.get("items", d) if isinstance(d, dict) else d  # noqa: E731
        return self._paginate_page(fetch, {}, extract_data=extract, per_page=100)
