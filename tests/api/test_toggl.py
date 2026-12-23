from datetime import datetime

import pytest
import requests

from compiler_admin import Format, __version__
from compiler_admin.api.common import RateLimitSession, __name__ as MODULE_COMMON
from compiler_admin.api.toggl import TogglBase, TogglOrganization, TogglReports, TogglWorkspace, __name__ as MODULE_TOGGL


@pytest.fixture(autouse=True)
def mock_requests(mocker):
    return mocker.patch(f"{MODULE_TOGGL}.requests.Session").return_value


class TestTogglBase:
    @pytest.fixture(autouse=True)
    def setup(self):
        self.toggl = TogglBase("token", 1234)

    def test_init(self):
        assert self.toggl.workspace_id == 1234

        token64 = "dG9rZW46YXBpX3Rva2Vu"
        assert self.toggl._token == "token"
        assert self.toggl.headers["Authorization"] == f"Basic {token64}"

        assert self.toggl.headers["Content-Type"] == "application/json"

        user_agent = self.toggl.headers["User-Agent"]
        assert "compilerla/compiler-admin" in user_agent
        assert __version__ in user_agent

        assert self.toggl.timeout == 5

    def test_api_url_resource(self):
        with pytest.raises(NotImplementedError):
            assert self.toggl.api_url_resource

    def test_api_url_version(self):
        assert self.toggl.api_url_version == self.toggl.API_VERSION

    def test_make_api_url(self):
        class TogglTest(TogglBase):
            @property
            def api_url_resource(self):
                return "resource"

        self.toggl = TogglTest(self.toggl._token, self.toggl.workspace_id)

        url = self.toggl.make_api_url("endpoint")

        assert url.startswith(self.toggl.API_BASE_URL)
        assert self.toggl.api_url_version in url
        assert self.toggl.api_url_resource in url
        assert "/endpoint" in url

    def test_get(self, mock_requests):
        url = "https://example.com"
        kwargs = dict(kwarg1=1, kwarg2="two")
        response = self.toggl._get(url, **kwargs)

        mock_requests.request.assert_called_once_with("GET", url, params=kwargs, timeout=self.toggl.timeout)
        response.raise_for_status.assert_called_once()

    def test_post(self, mock_requests):
        url = "https://example.com"
        kwargs = dict(kwarg1=1, kwarg2="two")
        response = self.toggl._post(url, **kwargs)

        mock_requests.request.assert_called_once_with("POST", url, json=kwargs, timeout=self.toggl.timeout)
        response.raise_for_status.assert_called_once()


class TestTogglOrganization:
    @pytest.fixture(autouse=True)
    def setup(self, mocker):
        self.toggl = TogglOrganization("token", 1234, 5678)
        self.get_spy = self.toggl._get = mocker.patch.object(self.toggl, "_get")

    def test_init(self):
        assert self.toggl.organization_id == 5678

    def test_api_url_resource(self):
        assert self.toggl.api_url_resource == "organizations/5678"

    def test_get_groups(self):
        url = self.toggl.make_api_url("groups")
        kwargs = {"workspace": "1234"}

        self.toggl.get_groups()

        self.get_spy.assert_called_once_with(url, **kwargs)

    def test_get_groups__name(self):
        url = self.toggl.make_api_url("groups")
        kwargs = {"workspace": "1234", "name": "group1"}

        self.toggl.get_groups("group1")

        self.get_spy.assert_called_once_with(url, **kwargs)

    def test_get_users(self):
        url = self.toggl.make_api_url("users")
        kwargs = dict(kwarg1=1, kwarg2="two")
        call_kwargs = dict(workspaces="1234", **kwargs)

        self.toggl.get_users(**kwargs)

        self.get_spy.assert_called_once_with(url, **call_kwargs)


class TestTogglReports:
    @pytest.fixture(autouse=True)
    def setup(self):
        self.toggl = TogglReports("token", 1234)

    def test_api_url_resource(self):
        assert self.toggl.api_url_resource == "workspace/1234"

    def test_api_url_version(self):
        assert self.toggl.api_url_version == self.toggl.REPORTS_API_VERSION

    def test_toggl_detailed_time_entries(self, mocker):
        dt = datetime(2024, 9, 25)
        url = "https://api.track.toggl.com/reports/api/v3/workspace/1234/search/time_entries.csv"
        self.toggl._post = mocker.Mock()

        self.toggl.detailed_time_entries(dt, dt, kwarg1=1, kwarg2="two")

        self.toggl._post.assert_called_once_with(
            url,
            start_date="2024-09-25",
            end_date="2024-09-25",
            rounding=1,
            rounding_minutes=15,
            kwarg1=1,
            kwarg2="two",
        )

    def test_toggl_detailed_time_entries_dynamic_timeout(self, mock_requests):
        # range of 6 months
        # timeout should be 6 * 5 = 30
        start = datetime(2024, 1, 1)
        end = datetime(2024, 6, 30)
        self.toggl.detailed_time_entries(start, end)

        mock_requests.request.assert_called_once()
        assert mock_requests.request.call_args.kwargs["timeout"] == 30

    def test_toggl_detailed_time_entries_format_json(self, mocker):
        dt = datetime(2024, 9, 25)
        url = "https://api.track.toggl.com/reports/api/v3/workspace/1234/search/time_entries"
        self.toggl._post = mocker.Mock()

        self.toggl.detailed_time_entries(dt, dt, format=Format.JSON)

        self.toggl._post.assert_called_once_with(
            url,
            start_date="2024-09-25",
            end_date="2024-09-25",
            rounding=1,
            rounding_minutes=15,
            grouped=False,
            enrich_response=True,
        )

    def test_list_clients(self, mocker):
        url = "https://api.track.toggl.com/reports/api/v3/workspace/1234/filters/clients"
        self.toggl._post = mocker.Mock()

        self.toggl.list_clients(ids=[1, 2], name="Client", start=10)

        self.toggl._post.assert_called_once_with(url, ids=[1, 2], name="Client", start=10)

    def test_list_projects(self, mocker):
        url = "https://api.track.toggl.com/reports/api/v3/workspace/1234/filters/projects"
        self.toggl._post = mocker.Mock()

        self.toggl.list_projects(
            client_ids=[1],
            ids=[11],
            is_active=True,
            is_billable=False,
            is_private=True,
            name="Project",
            page_size=50,
            start=0,
        )

        self.toggl._post.assert_called_once_with(
            url,
            client_ids=[1],
            ids=[11],
            is_active=True,
            is_billable=False,
            is_private=True,
            name="Project",
            page_size=50,
            start=0,
        )

    def test_list_project_users(self, mocker):
        url = "https://api.track.toggl.com/reports/api/v3/workspace/1234/filters/project_users"
        self.toggl._post = mocker.Mock()

        self.toggl.list_project_users(client_ids=[1], project_ids=[11], start_id=5)

        self.toggl._post.assert_called_once_with(url, client_ids=[1], project_ids=[11], start_id=5)


class TestTogglWorkspace:
    @pytest.fixture(autouse=True)
    def setup(self, mocker):
        self.toggl = TogglWorkspace("token", 1234)
        self.get_spy = self.toggl._get = mocker.Mock()
        self.post_spy = self.toggl._post = mocker.Mock()

    def test_api_url_resource(self):
        assert self.toggl.api_url_resource == "workspaces/1234"

    def test_get_users(self, mocker):
        items = [{"id": 1, "email": "user@example.com"}]
        mock_resp = mocker.Mock()
        mock_resp.json.return_value = {"items": items}
        self.toggl._get = mocker.Mock(return_value=mock_resp)

        url = f"https://api.track.toggl.com/api/v9/organizations/{self.toggl.organization_id}/workspaces/{self.toggl.workspace_id}/workspace_users"  # noqa: E501

        result = self.toggl.get_users(kwarg1=1)

        assert result is mock_resp
        self.toggl._get.assert_called_once_with(url, kwarg1=1)

    def test_get_users__active(self, mocker):
        items = [{"id": 1, "email": "user@example.com"}]
        mock_resp = mocker.Mock()
        mock_resp.json.return_value = {"items": items}
        self.toggl._get = mocker.Mock(return_value=mock_resp)

        result = self.toggl.get_users(active=True)

        assert result is mock_resp
        self.toggl._get.assert_called_once()
        call_kwargs = self.toggl._get.call_args[1]
        assert call_kwargs["active"] is True

    def test_get_users__active_false(self, mocker):
        items = [{"id": 1, "email": "user@example.com"}]
        mock_resp = mocker.Mock()
        mock_resp.json.return_value = {"items": items}
        self.toggl._get = mocker.Mock(return_value=mock_resp)

        result = self.toggl.get_users(active=False)

        assert result is mock_resp
        call_kwargs = self.toggl._get.call_args[1]
        assert call_kwargs["active"] is False

    def test_update_preferences(self, mocker, mock_requests):
        url = "http://fake.url"
        mocker.patch.object(self.toggl, "make_api_url", return_value=url)
        prefs = {"pref1": "value1", "pref2": True}

        self.toggl.update_preferences(**prefs)

        self.toggl.make_api_url.assert_called_once_with("preferences")
        self.post_spy.assert_called_once_with(url, **prefs)

    def test_get_tags(self):
        url = self.toggl.make_api_url("tags")
        kwargs = dict(kwarg1=1, kwarg2="two")

        self.toggl.get_tags(**kwargs)

        self.get_spy.assert_called_once_with(url, **kwargs)


class TestTogglBaseRateLimit:
    """Tests that TogglBase uses the rate-limited session.

    Patch requests.Session so TogglRateLimitSession wraps the mock.
    Configure mock.request() to return the right responses.
    """

    @pytest.fixture(autouse=True)
    def setup(self, mocker, mock_response):
        self.mock_session_cls = mocker.patch(f"{MODULE_TOGGL}.requests.Session")
        self.mock_session = self.mock_session_cls.return_value
        self.mock_session.headers = {"Content-Type": "application/json"}
        self.mock_session.request.return_value = mock_response(200)

    def test_creates_rate_limited_session(self):
        TogglBase("token", 1234)
        self.mock_session_cls.assert_called_once()

    def test_sets_headers_on_session(self):
        base = TogglBase("token", 1234)
        assert "Authorization" in base.session.headers
        assert base.session.headers["Content-Type"] == "application/json"

    def test_custom_timeout(self):
        base = TogglBase("token", 1234, timeout=10)
        assert base.timeout == 10

    def test_custom_low_quota_threshold(self):
        base = TogglBase("token", 1234, low_quota_threshold=25)
        assert base.session._low_quota_threshold == 25

    def test_get_calls_session_get(self):
        base = TogglBase("token", 1234)
        base._get("https://example.com", kwarg=1)
        self.mock_session.request.assert_called_once_with("GET", "https://example.com", params={"kwarg": 1}, timeout=5)

    def test_post_calls_session_post(self):
        base = TogglBase("token", 1234)
        base._post("https://example.com", kwarg=1)
        self.mock_session.request.assert_called_once_with("POST", "https://example.com", json={"kwarg": 1}, timeout=5)

    def test_500_triggers_retry(self, mocker, mock_response):
        """TogglBase._get should retry on 500 errors."""
        resp_500 = mock_response(500)
        resp_500.raise_for_status.side_effect = requests.HTTPError(response=resp_500)

        resp_200 = mock_response(200)
        resp_200.raise_for_status = mocker.MagicMock()  # no-op

        self.mock_session.request.side_effect = [resp_500, resp_200]

        base = TogglBase("token", 1234)
        resp = base._get("https://example.com/projects")
        assert resp.status_code == 200
        assert self.mock_session.request.call_count == 2

    def test_404_does_not_retry(self, mock_response):
        resp_404 = mock_response(404)
        resp_404.raise_for_status.side_effect = requests.HTTPError(response=resp_404)

        self.mock_session.request.return_value = resp_404

        base = TogglBase("token", 1234)

        with pytest.raises(requests.HTTPError):
            base._get("https://example.com/projects")
        assert self.mock_session.request.call_count == 1


class TestTogglOrganizationRateLimit:
    """TogglOrganization should use the rate-limited session."""

    @pytest.fixture(autouse=True)
    def setup(self, mocker, mock_response):
        self.mock_session_cls = mocker.patch(f"{MODULE_TOGGL}.requests.Session")
        self.mock_session = self.mock_session_cls.return_value
        self.mock_session.headers = {}
        self.mock_session.request.return_value = mock_response(200)

    def test_get_groups(self):
        org = TogglOrganization("token", 1234, 5678)
        org.get_groups()
        assert self.mock_session.request.called

    def test_get_users(self):
        org = TogglOrganization("token", 1234, 5678)
        org.get_users()
        assert self.mock_session.request.called


class TestTogglReportsRateLimit:
    """TogglReports should use the rate-limited session."""

    @pytest.fixture(autouse=True)
    def setup(self, mocker, mock_response):
        self.mock_session_cls = mocker.patch(f"{MODULE_TOGGL}.requests.Session")
        self.mock_session = self.mock_session_cls.return_value
        self.mock_session.headers = {}
        self.mock_session.request.return_value = mock_response(200)

    def test_list_clients(self):
        reports = TogglReports("token", 1234)
        reports.list_clients(ids=[1])
        assert self.mock_session.request.called

    def test_list_projects(self):
        reports = TogglReports("token", 1234)
        reports.list_projects()
        assert self.mock_session.request.called

    def test_list_project_users(self):
        reports = TogglReports("token", 1234)
        reports.list_project_users()
        assert self.mock_session.request.called


class TestTogglWorkspaceRateLimit:
    """TogglWorkspace should use the rate-limited session."""

    @pytest.fixture(autouse=True)
    def setup(self, mocker, mock_response):
        self.mock_session_cls = mocker.patch(f"{MODULE_TOGGL}.requests.Session")
        self.mock_session = self.mock_session_cls.return_value
        self.mock_session.headers = {}
        self.mock_session.request.return_value = mock_response(200)

    def test_get_projects(self):
        ws = TogglWorkspace("token", 1234)
        ws.get_projects()
        assert self.mock_session.request.called

    def test_get_project_users(self):
        ws = TogglWorkspace("token", 1234)
        ws.get_project_users()
        assert self.mock_session.request.called

    def test_get_clients(self):
        ws = TogglWorkspace("token", 1234)
        ws.get_clients()
        assert self.mock_session.request.called

    def test_get_users(self):
        ws = TogglWorkspace("token", 1234)
        ws.get_users()
        assert self.mock_session.request.called

    def test_update_preferences(self):
        ws = TogglWorkspace("token", 1234)
        ws.update_preferences(report_locked_at="2025-01-01")
        assert self.mock_session.request.called

    def test_get_tags(self):
        ws = TogglWorkspace("token", 1234)
        ws.get_tags()
        assert self.mock_session.request.called


class TestEndToEndFlow:
    """Integration-style tests that verify the full rate-limiting flow.

    low quota → throttle → 402 → retry
    """

    QUOTA_REMAINING_HEADER = "X-Quota-Remaining"
    QUOTA_RESETS_HEADER = "X-Quota-Resets"

    def test_low_quota_triggers_throttle_before_request(self, mocker, mock_response):
        """When remaining quota is low, the session sleeps before making a request."""
        mock_session_cls = mocker.patch(f"{MODULE_TOGGL}.requests.Session")
        mock_session = mock_session_cls.return_value
        mock_session.request.return_value = mock_response(200)

        session = RateLimitSession(self.QUOTA_REMAINING_HEADER, self.QUOTA_RESETS_HEADER, low_quota_threshold=10)
        session._remaining = 5
        session._resets_in = 1
        session._session = mock_session

        mock_sleep = mocker.patch(f"{MODULE_COMMON}.time.sleep")
        session.get("https://example.com")

        assert mock_sleep.call_count == 1
        assert mock_session.request.call_count == 1

    def test_402_then_success_flow(self, mocker, mock_response):
        """Full flow: request → 402 → sleep → retry → success."""
        mock_session_cls = mocker.patch(f"{MODULE_TOGGL}.requests.Session")
        mock_session = mock_session_cls.return_value
        resp_402 = mock_response(402, {self.QUOTA_REMAINING_HEADER: "0", self.QUOTA_RESETS_HEADER: "1"})
        resp_200 = mock_response(200, {self.QUOTA_REMAINING_HEADER: "500", self.QUOTA_RESETS_HEADER: "3600"})

        mock_session.request.side_effect = [resp_402, resp_200]

        session = RateLimitSession(self.QUOTA_REMAINING_HEADER, self.QUOTA_RESETS_HEADER)
        session._session = mock_session

        mock_sleep = mocker.patch(f"{MODULE_COMMON}.time.sleep")
        resp = session.get("https://example.com")

        assert resp.status_code == 200
        assert mock_session.request.call_count == 2
        assert mock_sleep.call_count == 1
        assert session._remaining == 500  # updated from 200 response

    def test_paging_with_rate_limit_headers(self, mocker, mock_response):
        """Simulate a paged request where quota headers are tracked across pages."""
        mock_session_cls = mocker.patch(f"{MODULE_TOGGL}.requests.Session")
        mock_session = mock_session_cls.return_value

        responses = []
        for i in range(5):
            resp = mock_response(
                200,
                {
                    self.QUOTA_REMAINING_HEADER: str(600 - i * 100),
                    self.QUOTA_RESETS_HEADER: "3600",
                },
            )
            resp.json.return_value = [{"id": i, "name": f"Project {i}"}]
            responses.append(resp)

        mock_session.request.side_effect = responses

        session = RateLimitSession(self.QUOTA_REMAINING_HEADER, self.QUOTA_RESETS_HEADER)
        session._session = mock_session

        with mocker.patch(f"{MODULE_COMMON}.time.sleep"):
            for i in range(5):
                resp = session.post("https://example.com/filters/projects")
                assert resp.json() == [{"id": i, "name": f"Project {i}"}]

        assert session._remaining == 200
        assert session._resets_in == 3600

    def test_500_retry_then_success(self, mocker, mock_response):
        """A 500 error triggers retry via the decorator, then succeeds."""
        mock_session_cls = mocker.patch(f"{MODULE_TOGGL}.requests.Session")
        mock_session = mock_session_cls.return_value
        resp_500 = mock_response(500)
        resp_500.raise_for_status.side_effect = requests.HTTPError(response=resp_500)
        resp_200 = mock_response(200)
        resp_200.raise_for_status = mocker.MagicMock()

        mock_session.request.side_effect = [resp_500, resp_200]

        base = TogglBase("token", 1234)
        resp = base._get("https://example.com/projects")
        assert resp.status_code == 200
        assert mock_session.request.call_count == 2

    def test_402_not_retried_by_decorator(self, mocker, mock_response):
        """402 is handled by the session, not the retry decorator."""
        mock_session_cls = mocker.patch(f"{MODULE_TOGGL}.requests.Session")
        mock_session = mock_session_cls.return_value
        resp_402 = mock_response(402, {TogglBase.QUOTA_RESETS_HEADER: "1"})

        mock_session.request.return_value = resp_402

        base = TogglBase("token", 1234)
        resp = base._get("https://example.com/projects")
        assert resp.status_code == 402
        assert mock_session.request.call_count == 2
