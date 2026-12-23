"""Retry temporary network/API failures. Used for READ requests only, never to blindly resend orders."""
import logging
import time

import requests
from alpaca.common.exceptions import APIError

log = logging.getLogger("bot")


def is_temporary(error):
    if isinstance(error, (requests.ConnectionError, requests.Timeout, ConnectionError, TimeoutError)):
        return True
    if isinstance(error, APIError):
        status = getattr(error, "status_code", None)
        return status == 429 or (status is not None and status >= 500)
    return False


def with_retry(func, *args, attempts=4, delay=1.0, sleep=time.sleep):
    for attempt in range(attempts):
        try:
            return func(*args)
        except Exception as error:
            if attempt == attempts - 1 or not is_temporary(error):
                raise
            log.warning("Temporary API error (%s); retrying", type(error).__name__)
            sleep(delay * 2 ** attempt)
