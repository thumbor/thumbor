# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import json
import sys
from unittest import mock

import pytest
import sentry_sdk
from sentry_sdk.transport import Transport

from tests.base import TestCase
from thumbor import __version__
from thumbor.config import Config
from thumbor.context import ServerParameters
from thumbor.error_handlers.sentry import (
    mask_credentials,
    mask_request_credentials,
)
from thumbor.loaders import http_loader
from thumbor.server import get_importer

SENTRY_SDK_CANNOT_COPY_FRAMES = sys.version_info >= (3, 13) and (
    sentry_sdk.VERSION.startswith("1.")
)


class MockTransport(Transport):
    """
    Transport that stores events in memory instead of sending them to Sentry.

    sentry-sdk 1.x hands an error event to capture_event. 2.x and 3.x wrap it
    in an envelope for capture_envelope, which they require a transport to
    have.
    """

    def __init__(self, options=None):
        super().__init__(options=options)
        self.captured_events = []

    def capture_event(self, event):
        self.captured_events.append(event)

    def capture_envelope(self, envelope):
        event = envelope.get_event()
        if event is not None:
            self.captured_events.append(event)


def test_mask_credentials_ignores_the_case_of_the_header_name():
    headers = {"COOKIE": "name=value", "x-plain": "visible"}

    assert mask_credentials(headers) == {
        "COOKIE": "[Filtered]",
        "x-plain": "visible",
    }


def test_mask_request_credentials_masks_headers_and_every_cookie():
    event = {
        "request": {
            "headers": {
                "Authorization": "Bearer some-token",
                "Proxy-Authorization": "Basic some-credentials",
                "Cookie": "prefs=value",
                "Set-Cookie": "prefs=value",
                "Host": "localhost",
            },
            "cookies": {"prefs": "value", "session": "value"},
        }
    }

    assert mask_request_credentials(event, {}) == {
        "request": {
            "headers": {
                "Authorization": "[Filtered]",
                "Proxy-Authorization": "[Filtered]",
                "Cookie": "[Filtered]",
                "Set-Cookie": "[Filtered]",
                "Host": "localhost",
            },
            "cookies": {"prefs": "[Filtered]", "session": "[Filtered]"},
        }
    }


def test_mask_request_credentials_keeps_an_event_without_request():
    event = {"message": "boom"}

    assert mask_request_credentials(event, {}) == {"message": "boom"}


class FakeRequest:
    def __init__(self):
        self.headers = {
            "header1": "value1",
            "Cookie": "cookie1=value; cookie2=value2;",
        }

        self.url = "test/"
        self.method = "GET"
        self.arguments = []
        self.body = "body"
        self.query = "a=1&b=2"
        self.remote_ip = "127.0.0.1"

    def full_url(self):
        return f"http://test/{self.url}?{self.query}"  # NOSONAR


class FakeHandler:
    def __init__(self):
        self.request = FakeRequest()


class InvalidSentryTestCase(TestCase):
    def get_importer(self):
        return get_importer(self.config)

    def test_when_missing_dsn(self):
        self.config = Config(
            SECURITY_KEY="ACME-SEC",
            USE_CUSTOM_ERROR_HANDLING=True,
            ERROR_HANDLER_MODULE="thumbor.error_handlers.sentry",
        )
        with pytest.raises(RuntimeError):
            self.get_importer()

    def test_when_invalid_path(self):
        self.config = Config(
            SECURITY_KEY="ACME-SEC",
            USE_CUSTOM_ERROR_HANDLING=True,
            SENTRY_DSN_URL="https://key@sentry.io/12345",
            ERROR_HANDLER_MODULE="thumbor.error_handlers.invalid",
        )
        with pytest.raises(ImportError):
            self.get_importer()


class SentryTestCase(TestCase):
    def setUp(self):
        self.transport_mock = MockTransport()
        sentry_init = sentry_sdk.init

        # The transport option is the one way to reach the client that
        # sentry-sdk 1.x, 2.x and 3.x share: 3.x has no Hub and 1.x has no
        # get_client().
        with mock.patch.object(
            sentry_sdk,
            "init",
            lambda **options: sentry_init(
                transport=self.transport_mock, **options
            ),
        ):
            super().setUp()

        self.http_handler = FakeHandler()

    def get_server(self):
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return server

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            SENTRY_DSN_URL="https://key@sentry.io/12345",
            USE_CUSTOM_ERROR_HANDLING=True,
            ERROR_HANDLER_MODULE="thumbor.error_handlers.sentry",
            SENTRY_ENVIRONMENT="env",
        )

    def get_importer(self):
        return get_importer(self.config)

    def test_when_error_occurs_should_have_called_client(self):
        self.importer.error_handler.handle_error(
            self.context, self.http_handler, RuntimeError("Test")
        )

        assert self.transport_mock.captured_events
        assert len(self.transport_mock.captured_events) == 1

        event = self.transport_mock.captured_events[0]

        assert event["exception"]["values"][0]["type"] == "RuntimeError"

        assert event["environment"] == "env"

        assert "extra" in event
        assert "request" in event
        request, extra = event["request"], event["extra"]

        assert "thumbor-version" in extra
        assert extra["thumbor-version"] == __version__

        assert "thumbor-loader" in extra
        assert extra["thumbor-loader"] == self.config.LOADER

        assert "thumbor-storage" in extra
        assert extra["thumbor-storage"] == self.config.STORAGE

        assert "headers" in request
        assert len(request["headers"]) == 2

        assert "Cookie" in request["headers"]
        assert request["headers"]["Cookie"] == "[Filtered]"
        assert request["headers"]["header1"] == "value1"

        assert event["modules"]

    def test_error_is_reported_when_sentry_sdk_has_no_push_scope(self):
        with pytest.MonkeyPatch.context() as patch:
            patch.delattr(sentry_sdk, "push_scope", raising=False)

            self.importer.error_handler.handle_error(
                self.context, self.http_handler, RuntimeError("Test")
            )

        assert len(self.transport_mock.captured_events) == 1

        event = self.transport_mock.captured_events[0]

        assert event["exception"]["values"][0]["type"] == "RuntimeError"
        assert event["extra"]["thumbor-version"] == __version__

    @pytest.mark.skipif(
        SENTRY_SDK_CANNOT_COPY_FRAMES,
        reason="sentry-sdk 1.x cannot copy the frames of Python 3.13+",
    )
    def test_credentials_are_masked_in_what_sentry_sdk_collects(self):
        with mock.patch.object(
            http_loader, "load", side_effect=RuntimeError("Test")
        ):
            response = self.fetch(
                "/unsafe/example.com/image.jpg",
                headers={
                    "Authorization": "Bearer some-token",
                    "Proxy-Authorization": "Basic some-credentials",
                    "Cookie": "prefs=cookie-value",
                },
            )

        assert response.code == 500

        assert len(self.transport_mock.captured_events) == 1

        event = self.transport_mock.captured_events[0]
        headers = event["request"]["headers"]

        assert event["exception"]["values"][0]["type"] == "RuntimeError"
        assert headers["Authorization"] == "[Filtered]"
        assert headers["Proxy-Authorization"] == "[Filtered]"
        assert headers["Cookie"] == "[Filtered]"

        collected = json.dumps(event["request"])

        for secret in ("some-token", "some-credentials", "cookie-value"):
            assert secret not in collected

    def test_query_string_arguments_and_body_stay_out_of_the_event(self):
        request = self.http_handler.request
        request.query = "token=some-token"
        request.arguments = {"token": [b"some-token"]}
        request.body = b"token=some-token"

        self.importer.error_handler.handle_error(
            self.context, self.http_handler, RuntimeError("Test")
        )

        event = self.transport_mock.captured_events[0]

        assert event["request"] == {
            "url": "http://test/test/",  # NOSONAR
            "method": "GET",
            "headers": {"header1": "value1", "Cookie": "[Filtered]"},
        }
