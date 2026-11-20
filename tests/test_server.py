# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com
import ast
import importlib.util
import logging
import os
from pathlib import Path
from unittest import TestCase, mock

import pytest
from derpconf.config import ConfigurationError
from tornado import netutil

import thumbor.server
from tests.fixtures.custom_error_handler import (
    ErrorHandler as CustomErrorHandler,
)
from thumbor.app import ThumborServiceApp
from thumbor.config import Config
from thumbor.server import (
    configure_log,
    get_application,
    get_as_integer,
    get_config,
    get_context,
    get_importer,
    main,
    run_server,
    validate_allowed_sizes,
    validate_config,
    validate_format_filter_allowed_conversions,
    validate_upload_auth,
)

SERVER_TEST_CONFIG = "./tests/fixtures/thumbor_config_server_test.conf"
DERPCONF_HAS_PREFIX = thumbor.server.derpconf_takes_prefix()


@pytest.fixture(name="server_without_unix_sockets")
def fixture_server_without_unix_sockets(monkeypatch):
    monkeypatch.delattr(netutil, "bind_unix_socket", raising=False)
    spec = importlib.util.spec_from_file_location(
        "server_without_unix_sockets", thumbor.server.__file__
    )
    server_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server_module)
    return server_module


def test_can_start_tcp_without_unix_sockets(server_without_unix_sockets):
    context = mock.Mock(
        server=mock.Mock(fd=None, port=1234, ip="127.0.0.1", processes=1)
    )
    with mock.patch.object(server_without_unix_sockets, "HTTPServer") as http:
        server_without_unix_sockets.run_server(mock.Mock(), context)

    http.return_value.bind.assert_called_once_with(1234, "127.0.0.1")
    http.return_value.start.assert_called_once_with(1)
    http.return_value.add_socket.assert_not_called()


@pytest.mark.parametrize("non_blocking", [False, True])
def test_can_use_fd_without_unix_sockets(
    server_without_unix_sockets, non_blocking
):
    context = mock.Mock(
        server=mock.Mock(fd="11", processes=1),
        config=Config(NON_BLOCKING_SOCKETS=non_blocking),
    )
    with (
        mock.patch.object(server_without_unix_sockets, "HTTPServer") as http,
        mock.patch.object(server_without_unix_sockets, "socket") as socket,
    ):
        server_without_unix_sockets.run_server(mock.Mock(), context)

    socket.assert_called_once_with(fileno=11)
    if non_blocking:
        socket.return_value.setblocking.assert_called_once_with(False)
    else:
        socket.return_value.setblocking.assert_not_called()
    http.return_value.add_socket.assert_called_once_with(socket.return_value)
    http.return_value.start.assert_called_once_with(1)
    http.return_value.bind.assert_not_called()


@pytest.mark.parametrize(
    "upload_enabled,auth_required,upload_max_size,max_body_size",
    [
        (True, True, 1048576, 1048576),
        (True, True, 0, None),
        (True, True, -1, None),
        (True, True, "1048576", None),
        (True, False, 1048576, None),
        (False, True, 1048576, None),
    ],
)
def test_limits_the_request_body_when_uploads_require_a_token(
    upload_enabled, auth_required, upload_max_size, max_body_size
):
    context = mock.Mock(
        server=mock.Mock(fd=None, port=1234, ip="127.0.0.1", processes=1),
        config=Config(
            UPLOAD_ENABLED=upload_enabled,
            UPLOAD_AUTH_REQUIRED=auth_required,
            UPLOAD_MAX_SIZE=upload_max_size,
        ),
    )
    with mock.patch.object(thumbor.server, "HTTPServer") as http:
        run_server(mock.Mock(), context)

    http.assert_called_once_with(
        mock.ANY, xheaders=True, max_body_size=max_body_size
    )


def test_rejects_unavailable_unix_socket(server_without_unix_sockets):
    application = mock.Mock()
    context = mock.Mock(
        server=mock.Mock(fd="/tmp/thumbor.sock"), config=Config()
    )
    with mock.patch.object(server_without_unix_sockets, "HTTPServer") as http:
        with pytest.raises(
            RuntimeError,
            match=(
                "Unix domain sockets are not supported.*"
                "numeric file descriptor to --fd"
            ),
        ):
            server_without_unix_sockets.run_server(application, context)

    http.return_value.bind.assert_not_called()
    http.return_value.add_socket.assert_not_called()
    http.return_value.start.assert_not_called()


class ServerTestCase(TestCase):
    def test_can_get_value_as_integer(self):
        assert get_as_integer("1") == 1
        assert get_as_integer("a") is None
        assert get_as_integer("") is None
        assert get_as_integer(None) is None

    def test_can_get_config_from_path(self):
        config = get_config("./tests/fixtures/thumbor_config_server_test.conf")

        with mock.patch.dict("os.environ", {"ENGINE": "test"}):
            assert config is not None
            assert config.ALLOWED_SOURCES == ["mydomain.com"]
            assert config.ENGINE == "thumbor.engines.pil"

    def test_can_get_config_with_env_enabled(self):
        config = get_config(
            "./tests/fixtures/thumbor_config_server_test.conf", True
        )

        with mock.patch.dict("os.environ", {"ENGINE": "test"}):
            assert config is not None
            assert config.ALLOWED_SOURCES == ["mydomain.com"]
            assert config.ENGINE == "test"

    def test_get_config_passes_prefix_to_derpconf(self):
        prefixes = []

        def allow_with_prefix(prefix=""):
            prefixes.append(prefix)

        with mock.patch.object(
            Config, "allow_environment_variables", allow_with_prefix
        ):
            get_config(SERVER_TEST_CONFIG, True, "THUMBOR_")

        assert prefixes == ["THUMBOR_"]

    def test_get_config_without_prefix_works_with_older_derpconf(self):
        calls = []

        def allow_without_prefix():
            calls.append("called")

        with mock.patch.object(
            Config, "allow_environment_variables", allow_without_prefix
        ):
            get_config(SERVER_TEST_CONFIG, True)

        assert calls == ["called"]

    def test_get_config_rejects_prefix_older_derpconf_cannot_apply(self):
        calls = []

        def allow_without_prefix():
            calls.append("called")

        with (
            mock.patch.object(
                Config, "allow_environment_variables", allow_without_prefix
            ),
            pytest.raises(ConfigurationError, match="newer than 0.8.4"),
        ):
            get_config(SERVER_TEST_CONFIG, True, "THUMBOR_")

        assert not calls

    def test_get_config_ignores_prefix_when_environment_is_off(self):
        with mock.patch.object(
            Config, "allow_environment_variables"
        ) as allow_mock:
            get_config(SERVER_TEST_CONFIG, False, "THUMBOR_")

        allow_mock.assert_not_called()

    @pytest.mark.skipif(
        not DERPCONF_HAS_PREFIX, reason="the installed derpconf has no prefix"
    )
    def test_get_config_reads_only_prefixed_variables(self):
        environment = {"THUMBOR_ENGINE": "prefixed", "ENGINE": "plain"}

        with (
            mock.patch.object(Config, "_allow_environment_variables", False),
            mock.patch.object(Config, "_environment_variables_prefix", ""),
            mock.patch.dict("os.environ", environment),
        ):
            config = get_config(SERVER_TEST_CONFIG, True, "THUMBOR_")

            assert config.ENGINE == "prefixed"

    @pytest.mark.skipif(
        DERPCONF_HAS_PREFIX, reason="the installed derpconf has a prefix"
    )
    def test_get_config_rejects_prefix_with_installed_derpconf(self):
        with (
            mock.patch.object(Config, "_allow_environment_variables", False),
            pytest.raises(ConfigurationError, match="newer than 0.8.4"),
        ):
            get_config(SERVER_TEST_CONFIG, True, "THUMBOR_")

    @mock.patch("logging.basicConfig")
    def test_can_configure_log_from_config(self, basic_config_mock):
        conf = Config()
        configure_log(conf, "DEBUG")

        params = {
            "datefmt": "%Y-%m-%d %H:%M:%S",
            "level": 10,
            "format": "%(asctime)s %(name)s:%(levelname)s %(message)s",
        }

        basic_config_mock.assert_called_with(**params)

    @mock.patch("logging.config.dictConfig")
    def test_can_configure_log_from_dict_config(self, dict_config_mock):
        conf = Config(THUMBOR_LOG_CONFIG={"level": "INFO"})
        configure_log(conf, "DEBUG")

        params = {
            "level": "INFO",
        }

        dict_config_mock.assert_called_with(params)

    def test_can_import_default_modules(self):
        conf = Config()
        importer = get_importer(conf)

        assert importer is not None
        assert importer.filters

    def test_can_import_with_custom_error_handler_class(self):
        conf = Config(
            USE_CUSTOM_ERROR_HANDLING=True,
            ERROR_HANDLER_MODULE="tests.fixtures.custom_error_handler",
        )
        importer = get_importer(conf)

        assert importer is not None
        assert importer.error_handler_class is not None
        assert importer.error_handler_class is CustomErrorHandler

    def test_validate_config_security_key(self):
        server_parameters = mock.Mock(security_key=None)
        conf = Config(SECURITY_KEY=None)

        msg = (
            "No security key was found for this instance of thumbor. "
            "Please provide one using the conf file or a security key file."
        )
        with pytest.raises(RuntimeError, match=msg):
            validate_config(conf, server_parameters)

    def test_validate_config_security_key_from_config(self):
        server_parameters = mock.Mock(security_key=None)
        conf = Config(SECURITY_KEY="something")

        validate_config(conf, server_parameters)
        assert server_parameters.security_key == "something"

    @mock.patch.object(thumbor.server, "warn_legacy_allowed_sources")
    def test_validate_config_warns_about_legacy_allowed_sources(
        self, warning_mock
    ):
        server_parameters = mock.Mock(security_key=None)
        conf = Config(
            SECURITY_KEY="something",
            ALLOWED_SOURCES=[r".+\.glbimg\.com"],
        )

        validate_config(conf, server_parameters)

        warning_mock.assert_called_once_with(conf.ALLOWED_SOURCES)

    @mock.patch.object(thumbor.server, "validate_allowed_sizes")
    def test_validate_config_validates_allowed_sizes(self, validation_mock):
        server_parameters = mock.Mock(security_key=None)
        conf = Config(SECURITY_KEY="something", ALLOWED_SIZES=["400x200"])

        validate_config(conf, server_parameters)

        validation_mock.assert_called_once_with(["400x200"])

    @mock.patch.object(thumbor.server, "validate_upload_auth")
    def test_validate_config_validates_upload_auth(self, validation_mock):
        server_parameters = mock.Mock(security_key=None)
        conf = Config(SECURITY_KEY="something")

        validate_config(conf, server_parameters)

        validation_mock.assert_called_once_with(conf)

    @mock.patch.object(
        thumbor.server, "validate_format_filter_allowed_conversions"
    )
    def test_validate_config_validates_format_filter_allowed_conversions(
        self, validation_mock
    ):
        server_parameters = mock.Mock(security_key=None)
        conf = Config(
            SECURITY_KEY="something",
            FORMAT_FILTER_ALLOWED_CONVERSIONS={"svg": ["png"]},
        )

        validate_config(conf, server_parameters)

        validation_mock.assert_called_once_with({"svg": ["png"]})

    @mock.patch.object(thumbor.server, "which")
    def test_validate_gifsicle_path(self, which_mock):
        server_parameters = mock.Mock(security_key=None)
        conf = Config(SECURITY_KEY="test", USE_GIFSICLE_ENGINE=True)

        which_mock.return_value = "/usr/bin/gifsicle"

        validate_config(conf, server_parameters)
        assert server_parameters.gifsicle_path == "/usr/bin/gifsicle"

    @mock.patch.object(thumbor.server, "which")
    def test_validate_null_gifsicle_path(self, which_mock):
        server_parameters = mock.Mock(security_key=None)
        conf = Config(SECURITY_KEY="test", USE_GIFSICLE_ENGINE=True)

        which_mock.return_value = None

        msg = (
            "If using USE_GIFSICLE_ENGINE configuration to True, "
            "the `gifsicle` binary must be in the PATH and must be an executable."
        )
        with pytest.raises(RuntimeError, match=msg):
            validate_config(conf, server_parameters)

    def test_get_context(self):
        server_parameters = mock.Mock(
            security_key=None, app_class="thumbor.app.ThumborServiceApp"
        )
        conf = Config(SECURITY_KEY="test")
        importer = get_importer(conf)
        context = get_context(server_parameters, conf, importer)
        assert context.server == server_parameters

    def test_get_application(self):
        server_parameters = mock.Mock(
            security_key=None, app_class="thumbor.app.ThumborServiceApp"
        )
        conf = Config(SECURITY_KEY="test")
        importer = get_importer(conf)
        context = get_context(server_parameters, conf, importer)
        app = get_application(context)

        assert isinstance(app, ThumborServiceApp)

    @mock.patch.object(thumbor.server, "HTTPServer")
    def test_can_run_server_with_default_params(self, server_mock):
        application = mock.Mock()
        context = mock.Mock()
        context.server = mock.Mock(
            fd=None, port=1234, ip="0.0.0.0", processes=1
        )

        server_instance_mock = mock.Mock()
        server_mock.return_value = server_instance_mock

        run_server(application, context)

        server_instance_mock.bind.assert_called_with(1234, "0.0.0.0")
        server_instance_mock.start.assert_called_with(1)

    @mock.patch.object(thumbor.server, "HTTPServer")
    def test_can_run_server_with_multiple_processes(self, server_mock):
        application = mock.Mock()
        context = mock.Mock()
        context.server = mock.Mock(
            fd=None, port=1234, ip="0.0.0.0", processes=5
        )

        server_instance_mock = mock.Mock()
        server_mock.return_value = server_instance_mock

        run_server(application, context)

        server_instance_mock.start.assert_called_with(5)

    @mock.patch.object(thumbor.server, "HTTPServer")
    @mock.patch.object(thumbor.server, "socket", autospec=True)
    def test_can_run_server_with_fd(self, socket_mock, server_mock):
        application = mock.Mock()
        context = mock.Mock()
        context.server = mock.Mock(fd=11, port=1234, ip="0.0.0.0", processes=1)

        server_instance_mock = mock.Mock()
        server_mock.return_value = server_instance_mock

        run_server(application, context)
        socket_mock.assert_called_with(fileno=11)
        server_instance_mock.add_socket.assert_called_with(
            socket_mock.return_value
        )
        server_instance_mock.start.assert_called_with(1)

    @mock.patch.object(thumbor.server, "HTTPServer")
    @mock.patch.object(thumbor.server, "socket", autospec=True)
    def test_can_run_server_with_fd_non_blocking(
        self, socket_mock, server_mock
    ):
        server_parameters = mock.Mock(security_key=None)
        conf = Config(SECURITY_KEY="test", NON_BLOCKING_SOCKETS=True)
        importer = get_importer(conf)
        context = get_context(server_parameters, conf, importer)

        context.server = mock.Mock(fd=11, port=1234, ip="0.0.0.0", processes=1)

        server_instance_mock = mock.Mock()
        server_mock.return_value = server_instance_mock

        application = mock.Mock()
        run_server(application, context)
        socket_mock.assert_called_with(fileno=11)
        socket_mock.return_value.setblocking.assert_called_with(False)
        server_instance_mock.add_socket.assert_called_with(
            socket_mock.return_value
        )
        server_instance_mock.start.assert_called_with(1)

    @mock.patch.object(thumbor.server, "HTTPServer")
    @mock.patch.object(netutil, "bind_unix_socket", create=True)
    def test_can_run_server_with_unix_socket(
        self, bind_unix_socket, server_mock
    ):
        application = mock.Mock()
        context = mock.Mock()
        context.server = mock.Mock(
            fd="/path/bin", port=1234, ip="0.0.0.0", processes=1
        )

        server_instance_mock = mock.Mock()
        server_mock.return_value = server_instance_mock

        bind_unix_socket.return_value = "socket mock"

        run_server(application, context)

        bind_unix_socket.assert_called_with("/path/bin")
        server_instance_mock.add_socket.assert_called_with("socket mock")
        server_instance_mock.start.assert_called_with(1)

    @mock.patch.object(thumbor.server, "HTTPServer")
    def test_run_server_returns_server(self, server_mock):
        application = mock.Mock()
        context = mock.Mock()
        context.server = mock.Mock(fd=None, port=1234, ip="0.0.0.0")

        server_instance_mock = mock.Mock()
        server_mock.return_value = server_instance_mock

        server = run_server(application, context)

        self.assertEqual(server, server_instance_mock)

    @mock.patch.object(thumbor.server, "setup_signal_handler")
    @mock.patch.object(thumbor.server, "HTTPServer")
    @mock.patch.object(thumbor.server, "get_server_parameters")
    @mock.patch("tornado.ioloop.IOLoop.instance", create=True)
    def test_can_run_main(
        self,
        ioloop_mock,
        get_server_parameters_mock,
        server_mock,
        setup_signal_handler_mock,
    ):
        server_parameters = mock.Mock(
            config_path="./tests/fixtures/thumbor_config_server_test.conf",
            log_level="DEBUG",
            debug=False,
            security_key="sec",
            app_class="thumbor.app.ThumborServiceApp",
            fd=None,
            ip="0.0.0.0",
            port=1234,
            environment_prefix="",
        )
        get_server_parameters_mock.return_value = server_parameters

        ioloop_instance_mock = mock.Mock()
        ioloop_mock.return_value = ioloop_instance_mock
        main()
        ioloop_instance_mock.start.assert_any_call()
        self.assertTrue(setup_signal_handler_mock.called)
        self.assertTrue(server_mock.called)

    def cleanup(self):
        ServerTestCase.cleanup_called = True


@pytest.mark.parametrize(
    "allowed_sizes",
    [
        [],
        (),
        ["400x200", "0x0", "400x0", "0x200"],
        ("origx200", "400xorig", "origxorig"),
        {"400x200", "1200x0"},
    ],
)
def test_validate_allowed_sizes_accepts_valid_sizes(allowed_sizes):
    validate_allowed_sizes(allowed_sizes)


@pytest.mark.parametrize(
    "allowed_sizes",
    ["400x200", "", 400, 0, None, {"400x200": 1}, {}],
)
def test_validate_allowed_sizes_requires_a_list(allowed_sizes):
    with pytest.raises(RuntimeError, match="must be a list of sizes"):
        validate_allowed_sizes(allowed_sizes)


@pytest.mark.parametrize(
    "size",
    [
        "400",
        "400x",
        "x200",
        "0400x200",
        "400x00",
        "400X200",
        " 400x200",
        "400x200 ",
        "-400x200",
        "400.5x200",
        "ORIGx200",
        "4\u0660\u0660x200",
        "400x2\uff10\uff10",
        400,
        (400, 200),
    ],
)
def test_validate_allowed_sizes_rejects_invalid_entries(size):
    with pytest.raises(RuntimeError, match="Invalid ALLOWED_SIZES entry"):
        validate_allowed_sizes(["400x200", size])


UPLOAD_TOKEN = "a" * 32


def test_validate_upload_auth_ignores_disabled_uploads(caplog):
    conf = Config(
        UPLOAD_ENABLED=False, UPLOAD_AUTH_REQUIRED=True, UPLOAD_AUTH_TOKENS=[]
    )

    validate_upload_auth(conf)

    assert caplog.records == []


def test_validate_upload_auth_warns_without_authentication(caplog):
    conf = Config(UPLOAD_ENABLED=True, UPLOAD_AUTH_REQUIRED=False)

    validate_upload_auth(conf)

    assert [record.levelname for record in caplog.records] == ["WARNING"]
    assert "without authentication" in caplog.text


@pytest.mark.parametrize(
    "tokens",
    [
        [UPLOAD_TOKEN],
        (UPLOAD_TOKEN, "b" * 40),
        [f" {UPLOAD_TOKEN} "],
        f"{UPLOAD_TOKEN},{'b' * 40}",
    ],
)
def test_validate_upload_auth_accepts_valid_tokens(tokens, caplog):
    conf = Config(
        UPLOAD_ENABLED=True,
        UPLOAD_AUTH_REQUIRED=True,
        UPLOAD_AUTH_TOKENS=tokens,
    )

    validate_upload_auth(conf)

    assert caplog.records == []


@pytest.mark.parametrize("tokens", [[], ()])
def test_validate_upload_auth_requires_tokens(tokens):
    conf = Config(
        UPLOAD_ENABLED=True,
        UPLOAD_AUTH_REQUIRED=True,
        UPLOAD_AUTH_TOKENS=tokens,
    )

    with pytest.raises(RuntimeError, match="UPLOAD_AUTH_TOKENS is empty"):
        validate_upload_auth(conf)


@pytest.mark.parametrize(
    "tokens",
    [
        None,
        123,
        {"token": 1},
        b"token",
        {UPLOAD_TOKEN},
        frozenset({UPLOAD_TOKEN}),
    ],
)
def test_validate_upload_auth_requires_a_list(tokens):
    conf = Config(
        UPLOAD_ENABLED=True,
        UPLOAD_AUTH_REQUIRED=True,
        UPLOAD_AUTH_TOKENS=tokens,
    )

    with pytest.raises(RuntimeError, match="must be a list of tokens or a"):
        validate_upload_auth(conf)


@pytest.mark.parametrize(
    "token",
    [
        "",
        "   ",
        "secret with-space",
        "secret\twith-tab",
        "s\u00e9cret-non-ascii",
        123,
        b"secret-bytes",
    ],
)
def test_validate_upload_auth_rejects_invalid_tokens(token):
    conf = Config(
        UPLOAD_ENABLED=True,
        UPLOAD_AUTH_REQUIRED=True,
        UPLOAD_AUTH_TOKENS=[UPLOAD_TOKEN, token],
    )

    with pytest.raises(
        RuntimeError, match="entry at index 1 is invalid"
    ) as error:
        validate_upload_auth(conf)

    assert "secret" not in str(error.value)


def test_validate_upload_auth_rejects_empty_comma_separated_tokens():
    conf = Config(
        UPLOAD_ENABLED=True,
        UPLOAD_AUTH_REQUIRED=True,
        UPLOAD_AUTH_TOKENS=f"{UPLOAD_TOKEN},",
    )

    with pytest.raises(RuntimeError, match="entry at index 1 is invalid"):
        validate_upload_auth(conf)


def test_validate_upload_auth_warns_about_short_tokens(caplog):
    conf = Config(
        UPLOAD_ENABLED=True,
        UPLOAD_AUTH_REQUIRED=True,
        UPLOAD_AUTH_TOKENS=[UPLOAD_TOKEN, "short-secret"],
    )

    validate_upload_auth(conf)

    assert [record.levelname for record in caplog.records] == ["WARNING"]
    assert "shorter than 32 characters" in caplog.text
    assert "short-secret" not in caplog.text


def test_config_template_token_placeholder_is_refused():
    template = Path(thumbor.__file__).parent / "thumbor.conf"
    lines = template.read_text(encoding="utf-8").splitlines()
    line = next(
        line for line in lines if line.startswith("# UPLOAD_AUTH_TOKENS = ")
    )
    tokens = ast.literal_eval(line.split(" = ", 1)[1])
    conf = Config(
        UPLOAD_ENABLED=True,
        UPLOAD_AUTH_REQUIRED=True,
        UPLOAD_AUTH_TOKENS=tokens,
    )

    with pytest.raises(RuntimeError, match="entry at index 0 is invalid"):
        validate_upload_auth(conf)


@pytest.mark.parametrize(
    "conversions",
    [
        {},
        {"svg": ["png"], "png": ["png", "webp"]},
        {"SVG": ("PNG",), ".jpg": {"jpeg", "heif"}},
        {"tiff": frozenset(["jpg"]), "gif": []},
        {"pdf": ["png"]},
    ],
)
def test_validate_format_filter_allowed_conversions_accepts_valid_values(
    conversions, caplog
):
    with caplog.at_level(logging.WARNING):
        validate_format_filter_allowed_conversions(conversions)

    unknown = [source for source in conversions if source == "pdf"]
    assert ("is not a format thumbor reports" in caplog.text) == bool(unknown)


@pytest.mark.parametrize("source", ["pdf", "bmp", "jp2", "JP2"])
def test_validate_format_filter_allowed_conversions_warns_about_unknown_sources(
    source, caplog
):
    with caplog.at_level(logging.WARNING):
        validate_format_filter_allowed_conversions({source: ["png"]})

    assert "is not a format thumbor reports" in caplog.text
    assert "is checked as 'jpg'" in caplog.text
    assert repr(source) in caplog.text


@pytest.mark.parametrize(
    "conversions",
    ["svg", "", [], None, 0, [("svg", ["png"])]],
)
def test_validate_format_filter_allowed_conversions_requires_a_dict(
    conversions,
):
    with pytest.raises(RuntimeError, match="must be a dict"):
        validate_format_filter_allowed_conversions(conversions)


@pytest.mark.parametrize(
    "source",
    ["", ".", "*", " svg", "svg\x00", "ｓvg", "image/png", 1, None, ("svg",)],
)
def test_validate_format_filter_allowed_conversions_rejects_invalid_sources(
    source,
):
    with pytest.raises(RuntimeError, match="source"):
        validate_format_filter_allowed_conversions({source: ["png"]})


@pytest.mark.parametrize(
    "conversions",
    [
        {"jpg": ["jpg"], "JPEG": ["webp"]},
        {"tif": [], "tiff": ["png"]},
        {"heic": [], ".heif": []},
    ],
)
def test_validate_format_filter_allowed_conversions_rejects_duplicates(
    conversions,
):
    with pytest.raises(RuntimeError, match="Duplicate"):
        validate_format_filter_allowed_conversions(conversions)


@pytest.mark.parametrize("targets", ["png", None, {}, {"png": 1}, 1])
def test_validate_format_filter_allowed_conversions_requires_a_list(targets):
    with pytest.raises(RuntimeError, match="must be a list"):
        validate_format_filter_allowed_conversions({"svg": targets})


@pytest.mark.parametrize("target", ["bmp", "svg", "tif", "", 1, None])
def test_validate_format_filter_allowed_conversions_rejects_invalid_targets(
    target,
):
    with pytest.raises(RuntimeError, match="output format"):
        validate_format_filter_allowed_conversions({"svg": ["png", target]})


def test_get_config_looks_up_etc_before_home_and_working_directory():
    with mock.patch.object(thumbor.server.Config, "load") as load_mock:
        get_config(None)

    assert load_mock.call_args.kwargs["lookup_paths"] == [
        "/etc/",
        os.path.expanduser("~"),
        os.curdir,
        os.path.dirname(thumbor.server.__file__),
    ]


@pytest.fixture(name="config_dirs")
def fixture_config_dirs(tmp_path, monkeypatch):
    etc = tmp_path / "etc"
    home = tmp_path / "home"
    working = tmp_path / "working"
    for directory in (etc, home, working):
        directory.mkdir()

    get_config_directories = thumbor.server.get_config_directories

    def get_config_directories_with_temporary_etc():
        return [
            str(etc) if directory == "/etc/" else directory
            for directory in get_config_directories()
        ]

    monkeypatch.setattr(
        thumbor.server,
        "get_config_directories",
        get_config_directories_with_temporary_etc,
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(working)
    return etc, home, working


def test_get_config_prefers_etc_over_home_and_working_directory(config_dirs):
    etc, home, working = config_dirs
    (etc / "thumbor.conf").write_text('ALLOWED_SOURCES = ["etc"]\n')
    (home / "thumbor.conf").write_text('ALLOWED_SOURCES = ["home"]\n')
    (working / "thumbor.conf").write_text('ALLOWED_SOURCES = ["working"]\n')

    config = get_config(None)

    assert config.ALLOWED_SOURCES == ["etc"]


def test_get_config_prefers_home_over_working_directory(config_dirs):
    _, home, working = config_dirs
    (home / "thumbor.conf").write_text('ALLOWED_SOURCES = ["home"]\n')
    (working / "thumbor.conf").write_text('ALLOWED_SOURCES = ["working"]\n')

    config = get_config(None)

    assert config.ALLOWED_SOURCES == ["home"]


def test_get_config_falls_back_to_working_directory(config_dirs):
    _, _, working = config_dirs
    (working / "thumbor.conf").write_text('ALLOWED_SOURCES = ["working"]\n')

    config = get_config(None)

    assert config.ALLOWED_SOURCES == ["working"]


def test_ignored_config_warning_names_every_file(config_dirs):
    etc, home, working = config_dirs
    for directory in config_dirs:
        (directory / "thumbor.conf").touch()

    warning = thumbor.server.get_ignored_config_warning(None)

    assert warning.startswith(
        f"Using {etc / 'thumbor.conf'} and ignoring "
        f"{home / 'thumbor.conf'}, {working / 'thumbor.conf'}: "
    )
    assert "--conf" in warning


@pytest.mark.parametrize("with_file", [[], [0], [1], [2]])
def test_no_ignored_config_warning_without_a_second_file(
    config_dirs, with_file
):
    for index in with_file:
        (config_dirs[index] / "thumbor.conf").touch()

    assert thumbor.server.get_ignored_config_warning(None) is None


def test_no_ignored_config_warning_for_an_explicit_path(config_dirs):
    for directory in config_dirs:
        (directory / "thumbor.conf").touch()

    assert thumbor.server.get_ignored_config_warning("my.conf") is None


def test_no_ignored_config_warning_when_started_from_home(
    config_dirs, monkeypatch
):
    _, home, _ = config_dirs
    (home / "thumbor.conf").touch()
    monkeypatch.chdir(home)

    assert thumbor.server.get_ignored_config_warning(None) is None


def test_no_ignored_config_warning_for_a_link_to_the_used_file(config_dirs):
    _, home, working = config_dirs
    (home / "thumbor.conf").touch()
    (working / "thumbor.conf").symlink_to(home / "thumbor.conf")

    assert thumbor.server.get_ignored_config_warning(None) is None


def test_main_warns_about_ignored_config_files(config_dirs, caplog):
    etc, _, working = config_dirs
    (etc / "thumbor.conf").touch()
    (working / "thumbor.conf").touch()
    server_parameters = mock.Mock(
        config_path=None,
        use_environment=False,
        log_level="warning",
        debug=False,
        security_key="sec",
        app_class="thumbor.app.ThumborServiceApp",
        fd=None,
        ip="0.0.0.0",
        port=1234,
    )

    with (
        mock.patch.object(
            thumbor.server,
            "get_server_parameters",
            return_value=server_parameters,
        ),
        mock.patch.object(thumbor.server, "HTTPServer"),
        mock.patch.object(thumbor.server, "setup_signal_handler"),
        mock.patch("tornado.ioloop.IOLoop.instance", create=True),
    ):
        main()

    assert thumbor.server.get_ignored_config_warning(None) in caplog.messages
