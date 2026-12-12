"""Tests for common API utilities (rate limiting, retry logic)."""

import sys
import time

import pytest
import requests

import compiler_admin.api.common as COMMON
from compiler_admin.api.common import RateLimitSession, __name__ as MODULE, api_retry

RATE_LIMIT_RESPONSES = (402, 420, 429)


class TestRateLimitSession:
    """Tests for the rate-limit-aware session wrapper."""

    QUOTA_REMAINING_HEADER = "X-Quota-Remaining"
    QUOTA_RESET_HEADER = "X-Quota-Reset"

    @pytest.fixture(autouse=True)
    def setup(self, mocker, mock_response):
        self.mock_session_cls = mocker.patch(f"{MODULE}.requests.Session")
        self.mock_session = self.mock_session_cls.return_value
        self.mock_session.headers = {}  # real dict so __getattr__ delegation works
        self.mock_session.request.return_value = mock_response(200)
        self.session = RateLimitSession(
            self.QUOTA_REMAINING_HEADER,
            self.QUOTA_RESET_HEADER,
            low_quota_threshold=5,
            rate_limit_response_codes=RATE_LIMIT_RESPONSES,
        )
        self.mock_warn_logger = mocker.patch.object(COMMON._logger, "warning")
        self.mock_info_logger = mocker.patch.object(COMMON._logger, "info")

    def test_init_creates_inner_session(self):
        self.mock_session_cls.assert_called_once()
        assert self.session._session is self.mock_session

    def test_init_default_threshold(self):
        s = RateLimitSession(self.QUOTA_REMAINING_HEADER, self.QUOTA_RESET_HEADER)
        assert s._low_quota_threshold == 10

    def test_init_custom_threshold(self):
        s = RateLimitSession(self.QUOTA_REMAINING_HEADER, self.QUOTA_RESET_HEADER, low_quota_threshold=20)
        assert s._low_quota_threshold == 20

    def test_init_remaining_starts_none(self):
        assert self.session._remaining is None
        assert self.session._resets_in is None

    def test_update_quota_headers_parses_remaining(self, mocker):
        response = mocker.MagicMock()
        response.headers = {self.QUOTA_REMAINING_HEADER: "42", self.QUOTA_RESET_HEADER: "120"}
        self.session._update_quota_headers(response)
        assert self.session._remaining == 42
        assert self.session._resets_in == 120

    def test_update_quota_headers_handles_missing(self, mocker):
        response = mocker.MagicMock()
        response.headers = {}
        self.session._update_quota_headers(response)
        assert self.session._remaining is None
        assert self.session._resets_in is None

    def test_update_quota_headers_handles_string_values(self, mocker):
        response = mocker.MagicMock()
        response.headers = {self.QUOTA_REMAINING_HEADER: "100", self.QUOTA_RESET_HEADER: "300"}
        self.session._update_quota_headers(response)
        assert self.session._remaining == 100
        assert self.session._resets_in == 300

    def test_update_quota_headers_logs_when_dropping_below_threshold(self, mocker):
        self.session._remaining = 20  # above threshold (5)

        response = mocker.MagicMock()
        response.headers = {self.QUOTA_REMAINING_HEADER: "3", self.QUOTA_RESET_HEADER: "60"}
        self.session._update_quota_headers(response)

        self.mock_warn_logger.assert_called_once()
        call_args = self.mock_warn_logger.call_args[0]
        # Args: (format_string, remaining, threshold)
        assert call_args[1] == 3
        assert call_args[2] == 5
        assert self.session._remaining == 3

    def test_update_quota_headers_no_log_when_already_below_threshold(self, mocker):
        self.session._remaining = 3  # already below threshold

        response = mocker.MagicMock()
        response.headers = {self.QUOTA_REMAINING_HEADER: "1", self.QUOTA_RESET_HEADER: "30"}
        self.session._update_quota_headers(response)

        self.mock_warn_logger.assert_not_called()
        assert self.session._remaining == 1

    def test_update_quota_headers_no_log_when_first_update(self, mocker):
        self.session._remaining = None  # first update, no previous value

        response = mocker.MagicMock()
        response.headers = {self.QUOTA_REMAINING_HEADER: "3", self.QUOTA_RESET_HEADER: "60"}
        self.session._update_quota_headers(response)

        self.mock_warn_logger.assert_not_called()
        assert self.session._remaining == 3

    def test_update_quota_headers_no_log_when_crossing_from_above_to_above(self, mocker):
        self.session._remaining = 20  # above threshold

        response = mocker.MagicMock()
        response.headers = {self.QUOTA_REMAINING_HEADER: "15", self.QUOTA_RESET_HEADER: "60"}
        self.session._update_quota_headers(response)

        self.mock_warn_logger.assert_not_called()
        assert self.session._remaining == 15

    def test_throttle_does_not_log_when_remaining_high(self, mocker):
        self.session._remaining = 100
        self.session._resets_in = 60

        self.session._throttle()
        self.mock_warn_logger.assert_not_called()

    def test_throttle_does_not_sleep_when_remaining_high(self):
        self.session._remaining = 100
        self.session._resets_in = 60
        start = time.monotonic()
        self.session._throttle()
        elapsed = time.monotonic() - start
        assert elapsed < 0.1  # no sleep

    def test_throttle_does_not_sleep_when_remaining_none(self):
        self.session._remaining = None
        self.session._resets_in = 60
        start = time.monotonic()
        self.session._throttle()
        elapsed = time.monotonic() - start
        assert elapsed < 0.1

    def test_throttle_does_not_sleep_when_resets_in_none(self):
        self.session._remaining = 3
        self.session._resets_in = None
        start = time.monotonic()
        self.session._throttle()
        elapsed = time.monotonic() - start
        assert elapsed < 0.1

    def test_throttle_sleeps_when_remaining_below_threshold(self, mocker):
        self.session._remaining = 3
        self.session._resets_in = 2
        mock_sleep = mocker.patch(f"{MODULE}.time.sleep")

        self.session._throttle()

        mock_sleep.assert_called_once()
        call_args = mock_sleep.call_args
        sleep_time = call_args[0][0]
        assert sleep_time >= 2.0  # resets_in + some jitter

    def test_throttle_logs_warning_when_throttling(self, mocker):
        self.session._remaining = 3
        self.session._resets_in = 2
        mocker.patch(f"{MODULE}.time.sleep")

        self.session._throttle("https://api.example.com/timesheets")

        self.mock_warn_logger.assert_called_once()
        call_args = self.mock_warn_logger.call_args[0]
        # Args: (format_string, url, remaining, threshold, resets_in_formatted)
        assert call_args[1] == "https://api.example.com/timesheets"
        assert call_args[2] == 3
        assert call_args[3] == 5
        assert call_args[4] == "0m 2s"

    def test_throttle_logs_empty_url_when_none(self, mocker):
        self.session._remaining = 3
        self.session._resets_in = 2
        mocker.patch(f"{MODULE}.time.sleep")

        self.session._throttle()

        self.mock_warn_logger.assert_called_once()
        call_args = self.mock_warn_logger.call_args
        log_msg = call_args[0][0]
        assert "Throttling" in log_msg

    def test_throttle_clears_state_after_sleep(self, mocker):
        self.session._remaining = 3
        self.session._resets_in = 1
        mocker.patch(f"{MODULE}.time.sleep")

        self.session._throttle()
        assert self.session._remaining is None
        assert self.session._resets_in is None

    def test_get_delegates_to_session(self, mock_response):
        self.mock_session.request.return_value = mock_response(200)
        self.session.get("https://example.com", params={"foo": "bar"})
        self.mock_session.request.assert_called_once_with("GET", "https://example.com", params={"foo": "bar"})

    def test_post_delegates_to_session(self, mock_response):
        self.mock_session.request.return_value = mock_response(200)
        self.session.post("https://example.com", json={"key": "val"})
        self.mock_session.request.assert_called_once_with("POST", "https://example.com", json={"key": "val"})

    def test_put_delegates_to_session(self, mock_response):
        self.mock_session.request.return_value = mock_response(200)
        self.session.put("https://example.com", json={"key": "val"})
        self.mock_session.request.assert_called_once_with("PUT", "https://example.com", json={"key": "val"})

    def test_delete_delegates_to_session(self, mock_response):
        self.mock_session.request.return_value = mock_response(200)
        self.session.delete("https://example.com")
        self.mock_session.request.assert_called_once_with("DELETE", "https://example.com")

    def test_get_headers_delegation(self):
        # The __getattr__ delegates to _session, so setting headers on
        # the session object itself works.
        self.session.headers["X-Custom"] = "value"
        assert self.session.headers["X-Custom"] == "value"

    @pytest.mark.parametrize("code", RATE_LIMIT_RESPONSES)
    def test_rate_limit_retries_once(self, mocker, mock_response, code):
        """On a rate limit response, the session sleeps and retries once."""
        self.mock_session.request.side_effect = [
            mock_response(code, {self.QUOTA_RESET_HEADER: "1"}),
            mock_response(200),
        ]

        mock_sleep = mocker.patch(f"{MODULE}.time.sleep")
        resp = self.session.get("https://example.com")

        assert resp.status_code == 200
        assert self.mock_session.request.call_count == 2
        assert mock_sleep.call_count == 1

    @pytest.mark.parametrize("code", RATE_LIMIT_RESPONSES)
    def test_rate_limit_without_resets_in_header_fallback(self, mocker, mock_response, code):
        """If the rate limit response lacks the header, falls back to 60s."""
        self.mock_session.request.side_effect = [
            mock_response(code, {}),
            mock_response(200),
        ]

        mock_sleep = mocker.patch(f"{MODULE}.time.sleep")
        self.session.get("https://example.com")

        assert mock_sleep.call_count == 1
        sleep_time = mock_sleep.call_args[0][0]
        assert sleep_time >= 60.0

    @pytest.mark.parametrize("code", RATE_LIMIT_RESPONSES)
    def test_rate_limit_exhausts_retries(self, mock_response, code):
        """After max_retries attempts, returns the last rate limit response."""
        self.mock_session.request.return_value = mock_response(code, {self.QUOTA_RESET_HEADER: "1"})

        session = RateLimitSession(self.QUOTA_REMAINING_HEADER, self.QUOTA_RESET_HEADER, max_retries=1)
        session._session = self.mock_session
        resp = session.get("https://example.com")

        assert resp.status_code == code
        assert self.mock_session.request.call_count == 2  # initial + 1 retry

    @pytest.mark.parametrize("code", RATE_LIMIT_RESPONSES)
    def test_rate_limit_updates_quota_headers(self, mock_response, code):
        """Rate limit responses still update quota headers."""
        self.mock_session.request.side_effect = [
            mock_response(code, {self.QUOTA_REMAINING_HEADER: "0", self.QUOTA_RESET_HEADER: "1"}),
            mock_response(200, {self.QUOTA_REMAINING_HEADER: "500", self.QUOTA_RESET_HEADER: "3500"}),
        ]

        self.session.get("https://example.com")
        assert self.session._remaining == 500
        assert self.session._resets_in == 3500

    @pytest.mark.parametrize("code", RATE_LIMIT_RESPONSES)
    def test_rate_limit_logs_warning_on_retry(self, mocker, mock_response, code):
        """A rate limit response triggers a warning log before retrying."""
        self.mock_session.request.side_effect = [
            mock_response(code, {self.QUOTA_RESET_HEADER: "1"}),
            mock_response(200),
        ]
        mocker.patch(f"{MODULE}.time.sleep")

        resp = self.session.get("https://api.example.com/timesheets")

        assert resp.status_code == 200
        assert self.mock_warn_logger.call_count == 1
        call_args = self.mock_warn_logger.call_args[0]
        # Args: (format_string, status_code, method, url, retries, max_retries, sleep_time)
        assert call_args[1] == code
        assert call_args[2] == "GET"
        assert call_args[3] == "https://api.example.com/timesheets"
        assert call_args[4] == 1
        assert call_args[5] == 1

    @pytest.mark.parametrize("code", RATE_LIMIT_RESPONSES)
    def test_rate_limit_no_log_on_success(self, mocker, mock_response, code):
        """A successful request does not produce a rate limit log."""
        self.mock_session.request.return_value = mock_response(200, {self.QUOTA_REMAINING_HEADER: "100"})

        self.session.get("https://example.com")
        self.mock_warn_logger.assert_not_called()

    def test_non_rate_limit_error_raises(self, mock_response):
        """Non-rate limit errors are raised normally."""
        resp_404 = mock_response(404)
        resp_404.raise_for_status.side_effect = requests.HTTPError("Not Found")
        self.mock_session.request.return_value = resp_404

        with pytest.raises(requests.HTTPError):
            self.session.get("https://example.com")

        assert self.mock_session.request.call_count == 1

    @pytest.mark.parametrize("code", RATE_LIMIT_RESPONSES)
    def test_rate_limit_logs_each_retry(self, mocker, mock_response, code):
        """Multiple rate limit retries each produce a log."""
        self.mock_session.request.side_effect = [
            mock_response(code, {self.QUOTA_RESET_HEADER: "1"}),
            mock_response(code, {self.QUOTA_RESET_HEADER: "1"}),
            mock_response(200),
        ]
        mocker.patch(f"{MODULE}.time.sleep")

        self.session._max_retries = 2
        self.session.get("https://example.com")

        assert self.mock_warn_logger.call_count == 2

    def test_logger_is_bound_to_stderr(self):
        """The module logger writes to stderr, not stdout."""
        # The logger should have exactly one handler (added at module import time)
        assert len(COMMON._logger.handlers) == 1
        handler = COMMON._logger.handlers[0]
        # Verify it writes to stderr
        assert handler.stream is sys.stderr
        assert handler.stream is not sys.stdout

    def test_initial_quota_logged_at_info(self, mocker, mock_response):
        """The first response with quota headers logs the initial state at INFO level."""
        self.mock_session.request.return_value = mock_response(
            200,
            {self.QUOTA_REMAINING_HEADER: "500", self.QUOTA_RESET_HEADER: "3600"},
        )
        self.session.get("https://example.com")

        self.mock_info_logger.assert_called_once()
        call_args = self.mock_info_logger.call_args[0]
        assert call_args[0] == "Quota: %d remaining, resets in %s"
        assert call_args[1] == 500
        assert call_args[2] == "60m 0s"

    def test_initial_quota_not_logged_on_subsequent_requests(self, mocker, mock_response):
        """Subsequent responses with quota headers do not re-log the initial state."""
        self.mock_session.request.side_effect = [
            mock_response(200, {self.QUOTA_REMAINING_HEADER: "500", self.QUOTA_RESET_HEADER: "3600"}),
            mock_response(200, {self.QUOTA_REMAINING_HEADER: "400", self.QUOTA_RESET_HEADER: "3000"}),
        ]
        self.session.get("https://example.com")
        self.session.get("https://example.com")

        # Should only log once (on the first request)
        self.mock_info_logger.assert_called_once()

    def test_sleep_with_progress_short_sleep_no_progress_log(self, mocker):
        """Sleeps shorter than 5 minutes produce no intermediate progress logs."""
        mock_sleep = mocker.patch(f"{MODULE}.time.sleep")

        self.session._sleep_with_progress(120, prefix="Test:")

        # Should only sleep once (total duration < progress_interval)
        mock_sleep.assert_called_once_with(120)
        # Should log completion at INFO level
        self.mock_info_logger.assert_called_once()
        call_args = self.mock_info_logger.call_args[0]
        assert call_args[0] == "%s complete"
        assert call_args[1] == "Test:"

    def test_sleep_with_progress_long_sleep_produces_progress_logs(self, mocker):
        """Sleeps longer than 5 minutes produce intermediate progress logs."""
        mock_sleep = mocker.patch(f"{MODULE}.time.sleep")

        self.session._sleep_with_progress(600, prefix="Test:")  # 10 minutes

        # Should sleep twice (600s / 300s = 2 chunks)
        assert mock_sleep.call_count == 2
        assert mock_sleep.call_args_list[0] == mocker.call(300)
        assert mock_sleep.call_args_list[1] == mocker.call(300)

        # Should log progress after first chunk, then completion
        assert self.mock_info_logger.call_count == 2
        # First call: "%s %dm %ds remaining", "Test:", 5, 0
        first_args = self.mock_info_logger.call_args_list[0][0]
        assert first_args[0] == "%s %dm %ds remaining"
        assert first_args[1] == "Test:"
        assert first_args[2] == 5  # 5 minutes remaining
        assert first_args[3] == 0  # 0 seconds
        # Second call: "%s complete", "Test:"
        second_args = self.mock_info_logger.call_args_list[1][0]
        assert second_args[0] == "%s complete"
        assert second_args[1] == "Test:"

    def test_sleep_with_progress_partial_chunk(self, mocker):
        """Sleeps that don't divide evenly into 5-minute chunks still log correctly."""
        mock_sleep = mocker.patch(f"{MODULE}.time.sleep")

        self.session._sleep_with_progress(450, prefix="Test:")  # 7.5 minutes

        # Should sleep twice: 300s + 150s
        assert mock_sleep.call_count == 2
        assert mock_sleep.call_args_list[0] == mocker.call(300)
        assert mock_sleep.call_args_list[1] == mocker.call(150)

        # Should log progress after first chunk (2m 30s remaining), then completion
        assert self.mock_info_logger.call_count == 2
        first_args = self.mock_info_logger.call_args_list[0][0]
        assert first_args[0] == "%s %dm %ds remaining"
        assert first_args[1] == "Test:"
        assert first_args[2] == 2  # 2 minutes remaining (450-300=150s = 2m30s)
        assert first_args[3] == 30  # 30 seconds
        # Second call: "%s complete", "Test:"
        second_args = self.mock_info_logger.call_args_list[1][0]
        assert second_args[0] == "%s complete"
        assert second_args[1] == "Test:"


class TestApiRetry:
    """Tests for the api_retry decorator."""

    def test_retry_succeeds_on_first_try(self):
        call_count = 0

        @api_retry(max_retries=3, base_delay=0.01, jitter_range=0.0)
        def fn():
            nonlocal call_count
            call_count += 1
            return "ok"

        result = fn()
        assert result == "ok"
        assert call_count == 1

    def test_retry_succeeds_after_failures(self, mock_response):
        call_count = 0

        @api_retry(max_retries=3, base_delay=0.01, jitter_range=0.0)
        def fn():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise requests.HTTPError(response=mock_response(500))
            return "ok"

        result = fn()
        assert result == "ok"
        assert call_count == 3

    def test_retry_exhausts_and_raises(self, mock_response):
        @api_retry(max_retries=2, base_delay=0.01, jitter_range=0.0)
        def fn():
            raise requests.HTTPError(response=mock_response(502))

        with pytest.raises(requests.HTTPError):
            fn()

    def test_retry_on_connection_error(self):
        call_count = 0

        @api_retry(max_retries=2, base_delay=0.01, jitter_range=0.0)
        def fn():
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise requests.ConnectionError("conn error")
            return "ok"

        result = fn()
        assert result == "ok"
        assert call_count == 2

    def test_retry_on_timeout(self):
        call_count = 0

        @api_retry(max_retries=2, base_delay=0.01, jitter_range=0.0)
        def fn():
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise requests.Timeout("timeout")
            return "ok"

        result = fn()
        assert result == "ok"
        assert call_count == 2

    def test_no_retry_on_4xx(self, mock_response):
        call_count = 0

        @api_retry(max_retries=3, base_delay=0.01, jitter_range=0.0)
        def fn():
            nonlocal call_count
            call_count += 1
            raise requests.HTTPError(response=mock_response(404))

        with pytest.raises(requests.HTTPError):
            fn()
        assert call_count == 1

    def test_no_retry_on_401(self, mock_response):
        call_count = 0

        @api_retry(max_retries=3, base_delay=0.01, jitter_range=0.0)
        def fn():
            nonlocal call_count
            call_count += 1
            raise requests.HTTPError(response=mock_response(401))

        with pytest.raises(requests.HTTPError):
            fn()
        assert call_count == 1

    @pytest.mark.parametrize("code", RATE_LIMIT_RESPONSES)
    def test_no_retry_on_rate_limit(self, mock_response, code):
        """402 is NOT retried by the decorator — the session handles it."""
        call_count = 0

        @api_retry(max_retries=3, base_delay=0.01, jitter_range=0.0)
        def fn():
            nonlocal call_count
            call_count += 1
            raise requests.HTTPError(response=mock_response(code))

        with pytest.raises(requests.HTTPError):
            fn()
        assert call_count == 1

    def test_preserves_function_metadata(self):
        @api_retry(max_retries=1, base_delay=0.01, jitter_range=0.0)
        def my_func():
            """Docstring."""
            return 42

        assert my_func.__name__ == "my_func"
        assert my_func.__doc__ == "Docstring."

    def test_passes_args_and_kwargs(self):
        @api_retry(max_retries=1, base_delay=0.01, jitter_range=0.0)
        def add(a, b=0):
            return a + b

        assert add(1, b=2) == 3

    def test_custom_max_retries(self, mock_response):
        call_count = 0

        @api_retry(max_retries=5, base_delay=0.01, jitter_range=0.0)
        def fn():
            nonlocal call_count
            call_count += 1
            raise requests.HTTPError(response=mock_response(500))

        with pytest.raises(requests.HTTPError):
            fn()
        assert call_count == 6  # 1 initial + 5 retries
