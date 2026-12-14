from collections.abc import Mapping

import sentry_sdk
from sentry_sdk.integrations.logging import ignore_logger
from sentry_sdk.utils import event_from_exception, exc_info_from_error

from thumbor import __version__

CREDENTIAL_HEADERS = frozenset(
    ("authorization", "cookie", "proxy-authorization", "set-cookie")
)
MASKED_VALUE = "[Filtered]"


def mask_credentials(headers):
    return {
        name: MASKED_VALUE if name.lower() in CREDENTIAL_HEADERS else value
        for name, value in headers.items()
    }


# sentry-sdk's Tornado integration rewrites the request section after the
# handler built it, under lists that change with the series: 1.x leaves
# Proxy-Authorization in clear, 3.x the values of ordinary cookies.
# before_send runs after it on every series.
def mask_request_credentials(event, _hint):
    request = event.get("request")

    if isinstance(request, Mapping):
        if isinstance(request.get("headers"), Mapping):
            request["headers"] = mask_credentials(request["headers"])
        if isinstance(request.get("cookies"), Mapping):
            request["cookies"] = dict.fromkeys(
                request["cookies"], MASKED_VALUE
            )

    return event


class ErrorHandler:
    def __init__(self, config):
        self.config = config

        dsn = config.SENTRY_DSN_URL

        if not dsn:
            raise RuntimeError("""
If you set USE_CUSTOM_ERROR_HANDLING to True, and you
are using thumbor.error_handlers.sentry,
then you must specify the Sentry DSN using the
SENTRY_DSN_URL configuration."
                """)

        kwargs = {
            "dsn": dsn,
            "integrations": [],
            "before_send": mask_request_credentials,
        }

        env = config.get("SENTRY_ENVIRONMENT")

        if env is not None:
            kwargs["environment"] = env

        # Logging integration will create duplicates if below not ignored
        ignore_logger("thumbor")
        ignore_logger("tornado.access")

        sentry_sdk.init(  # pylint: disable=abstract-class-instantiated
            **kwargs
        )

    def handle_error(
        self, context, handler, exception
    ):  # pylint: disable=unused-argument
        req = handler.request

        exc_info = exc_info_from_error(exception)

        event, hint = event_from_exception(exc_info)
        # The query string, the arguments and the body are left to the SDK's
        # Tornado integration, which reports them under its own filtering
        # rules. A copy attached here would bypass those rules.
        event["request"] = {
            "url": req.full_url().partition("?")[0],
            "method": req.method,
            "headers": req.headers,
        }
        sentry_sdk.capture_event(
            event,
            hint=hint,
            extras={
                "thumbor-version": __version__,
                "thumbor-loader": self.config.LOADER,
                "thumbor-storage": self.config.STORAGE,
            },
        )
