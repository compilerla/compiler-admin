import logging
import random
import sys
import time
from functools import wraps
from typing import Callable

import requests

# Module-level logger explicitly bound to stderr so stdout data flow is unaffected.
_logger = logging.getLogger(__name__)
if not _logger.handlers:
    _handler = logging.StreamHandler(sys.stderr)
    _handler.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    _logger.addHandler(_handler)
    _logger.setLevel(logging.INFO)


def _format_duration(seconds: int) -> str:
    """Format seconds as minutes and seconds, e.g. 2386 -> '39m 46s'."""
    minutes = seconds // 60
    secs = seconds % 60
    return f"{minutes}m {secs}s"


def api_retry(max_retries: int = 3, base_delay: float = 1.0, jitter_range: float = 0.5):
    """Decorator for API calls to retry on transient errors with exponential backoff.

    Retries on 5xx responses and network-level errors (ConnectionError, Timeout).

    Args:
        max_retries: Maximum number of retry attempts (default 3).
        base_delay: Base delay in seconds for exponential backoff (default 1.0).
        jitter_range: Random jitter range in seconds to avoid thundering herd.
    """

    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except (requests.ConnectionError, requests.Timeout) as exc:
                    last_exc = exc
                    if attempt < max_retries:
                        delay = base_delay * (2**attempt) + random.uniform(0, jitter_range)
                        time.sleep(delay)
                except requests.HTTPError as exc:
                    response = getattr(exc, "response", None)
                    if response is not None and 500 <= response.status_code < 600:
                        if attempt < max_retries:
                            delay = base_delay * (2**attempt) + random.uniform(0, jitter_range)
                            time.sleep(delay)
                        else:
                            raise
                    else:
                        raise
                except requests.RequestException:
                    # Non-retryable request error (e.g. 4xx) — re-raise immediately
                    raise
            raise last_exc

        return wrapper

    return decorator


class RateLimitSession:
    """A requests.Session subclass that tracks API quota headers and proactively
    throttles to avoid rate limiting responses.

    Some APIs provide two headers on every response:
        "Quota-Remaining" — requests left in the current window
        "Quota-Resets-In" — seconds until the window resets

    This session class:
      1. Reads those headers from every response and updates internal state.
      2. Before each request, checks remaining quota. If below a safety
         threshold (``low_quota_threshold``), sleeps until the window resets.
      3. On a rate limit response (e.g. 402/429), sleeps for the full reset
         window (with jitter), then retries the request once.
    """

    def __init__(
        self,
        quota_remaining_header: str,
        quota_resets_header: str,
        low_quota_threshold: int = 10,
        max_retries: int = 1,
        jitter_range: float = 1.0,
        rate_limit_response_codes=(402, 420, 429),
    ):
        self._session = requests.Session()
        self._remaining: int | None = None
        self._resets_in: int | None = None
        self._quota_remaining_header = quota_remaining_header
        self._quota_resets_header = quota_resets_header
        self._low_quota_threshold = low_quota_threshold
        self._max_retries = max_retries
        self._jitter_range = jitter_range
        self._rate_limit_response_codes = rate_limit_response_codes

    def get(self, url: str, **kwargs) -> requests.Response:
        self._throttle(url)
        return self._do_request("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        self._throttle(url)
        return self._do_request("POST", url, **kwargs)

    def put(self, url: str, **kwargs) -> requests.Response:
        self._throttle(url)
        return self._do_request("PUT", url, **kwargs)

    def delete(self, url: str, **kwargs) -> requests.Response:
        self._throttle(url)
        return self._do_request("DELETE", url, **kwargs)

    def __getattr__(self, name):
        return getattr(self._session, name)

    def _throttle(self, url: str = "") -> None:
        """Sleep if the remaining quota is getting low."""
        if self._remaining is not None and self._remaining <= self._low_quota_threshold and self._resets_in is not None:
            total_sleep = self._resets_in + self._jitter_range
            _logger.warning(
                "Throttling %s: %d quota remaining (threshold=%d), " "sleeping %s until reset",
                url,
                self._remaining,
                self._low_quota_threshold,
                _format_duration(self._resets_in),
            )
            self._sleep_with_progress(total_sleep, prefix=f"Throttling {url}:")
            self._remaining = None
            self._resets_in = None

    def _sleep_with_progress(self, total_sleep: float, prefix: str = "Sleeping") -> None:
        """Sleep for a given duration, logging progress every 5 minutes.

        Args:
            total_sleep: Total seconds to sleep.
            prefix: Prefix for progress log messages.
        """
        progress_interval = 300  # 5 minutes
        elapsed = 0.0
        while elapsed < total_sleep:
            to_sleep = min(progress_interval, total_sleep - elapsed)
            time.sleep(to_sleep)
            elapsed += to_sleep
            remaining = total_sleep - elapsed
            if remaining > 0:
                minutes = int(remaining // 60)
                seconds = int(remaining % 60)
                _logger.info("%s %dm %ds remaining", prefix, minutes, seconds)
            else:
                _logger.info("%s complete", prefix)

    def _do_request(self, method: str, url: str, **kwargs) -> requests.Response:
        """Perform a single request with rate limit handling."""
        retries = 0
        while True:
            response = self._session.request(method, url, **kwargs)
            self._update_quota_headers(response)

            if response.status_code in self._rate_limit_response_codes and retries < self._max_retries:
                retries += 1
                reset_in = response.headers.get(self._quota_resets_header)
                if reset_in:
                    sleep_time = int(reset_in) + random.uniform(0, self._jitter_range)
                else:
                    sleep_time = 60  # fallback: wait 60s if header is missing
                sleep_seconds = int(sleep_time)
                _logger.warning(
                    "Rate limit hit (%d) on %s %s, retry %d/%d after %s sleep",
                    response.status_code,
                    method,
                    url,
                    retries,
                    self._max_retries,
                    _format_duration(sleep_seconds),
                )
                self._sleep_with_progress(
                    sleep_time,
                    prefix=f"Rate limit retry {retries}/{self._max_retries} on {method} {url}:",
                )
                continue

            response.raise_for_status()
            return response

    def _update_quota_headers(self, response: requests.Response) -> None:
        remaining = response.headers.get(self._quota_remaining_header)
        resets_in = response.headers.get(self._quota_resets_header)
        if remaining is not None:
            remaining = int(remaining)
            if self._remaining is None:
                resets_str = _format_duration(int(resets_in)) if resets_in is not None else "unknown"
                _logger.info(
                    "Quota: %d remaining, resets in %s",
                    remaining,
                    resets_str,
                )
            if (
                self._remaining is not None
                and remaining <= self._low_quota_threshold
                and self._remaining > self._low_quota_threshold
            ):
                _logger.warning(
                    "Quota dropped to %d (threshold=%d) — throttling will activate on next request",
                    remaining,
                    self._low_quota_threshold,
                )
            self._remaining = remaining
        if resets_in is not None:
            self._resets_in = int(resets_in)
