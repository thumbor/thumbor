# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

# pylint: disable=too-many-lines

import builtins
import errno
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase, mock

import pytest

import thumbor.context
from thumbor.config import Config
from thumbor.context import (
    Context,
    ContextImporter,
    RequestParameters,
    ServerParameters,
    ThreadPool,
)
from thumbor.filters import FiltersFactory
from thumbor.importer import Importer
from thumbor.metrics.logger_metrics import Metrics


class ContextTestCase(TestCase):
    @staticmethod
    def test_can_create_context():
        ctx = Context()

        assert ctx.server is None
        assert ctx.config is None
        assert ctx.modules is None

        assert ctx.metrics is not None
        assert isinstance(ctx.metrics, Metrics)

        assert isinstance(ctx.filters_factory, FiltersFactory)
        assert not ctx.filters_factory.filter_classes_map
        assert ctx.request_handler is None
        assert isinstance(ctx.thread_pool, ThreadPool)
        assert isinstance(ctx.headers, dict)
        assert not ctx.headers

    @staticmethod
    def test_can_create_context_with_importer():
        cfg = Config()
        importer = Importer(cfg)
        importer.import_modules()
        ctx = Context(config=cfg, importer=importer)

        assert ctx.modules is not None
        assert ctx.modules.importer == importer

    @staticmethod
    def test_can_create_context_without_importer_metrics():
        cfg = Config(
            METRICS="",
        )
        importer = Importer(cfg)
        ctx = Context(config=cfg, importer=importer)

        assert ctx.modules is not None
        assert ctx.modules.importer == importer

    @staticmethod
    def test_can_config_define_app_class():
        server = ServerParameters(
            port=8888,
            ip="0.0.0.0",
            config_path="/my/config_path.conf",
            keyfile="./tests/fixtures/thumbor.key",
            log_level="debug",
            app_class="thumbor.app.ThumborServiceApp",
        )

        cfg = Config(
            APP_CLASS="config.app",
        )
        importer = Importer(cfg)
        ctx = Context(config=cfg, importer=importer, server=server)

        assert ctx.app_class == "config.app"

    @staticmethod
    def test_can_server_app_class_override_config():
        server = ServerParameters(
            port=8888,
            ip="0.0.0.0",
            config_path="/my/config_path.conf",
            keyfile="./tests/fixtures/thumbor.key",
            log_level="debug",
            app_class="server.app",
        )

        cfg = Config(
            APP_CLASS="config.app",
        )
        importer = Importer(cfg)
        ctx = Context(config=cfg, importer=importer, server=server)

        assert ctx.app_class == "server.app"


class ServerParametersTestCase(TestCase):
    @staticmethod
    def test_can_create_server_parameters():
        params = ServerParameters(
            port=8888,
            ip="0.0.0.0",
            config_path="/my/config_path.conf",
            keyfile="./tests/fixtures/thumbor.key",
            log_level="debug",
            app_class="app",
            fd="fd",
            gifsicle_path="gifsicle_path",
        )

        assert params.port == 8888
        assert params.ip == "0.0.0.0"
        assert params.config_path == "/my/config_path.conf"
        assert params.keyfile == "./tests/fixtures/thumbor.key"
        assert params.log_level == "debug"
        assert params.app_class == "app"
        assert getattr(params, "_security_key") == b"SECURITY_KEY_FILE"
        assert params.fd == "fd"
        assert params.gifsicle_path == "gifsicle_path"

        assert params.security_key == b"SECURITY_KEY_FILE"

    @staticmethod
    def test_can_set_security_key():
        params = ServerParameters(
            port=8888,
            ip="0.0.0.0",
            config_path="/my/config_path.conf",
            keyfile="./tests/fixtures/thumbor.key",
            log_level="debug",
            app_class="app",
            fd="fd",
            gifsicle_path="gifsicle_path",
        )

        params.security_key = "testé"
        assert params.security_key == "testé"

    @staticmethod
    def test_loading_does_nothing_if_no_keyfile():
        params = ServerParameters(
            port=8888,
            ip="0.0.0.0",
            config_path="/my/config_path.conf",
            keyfile=None,
            log_level="debug",
            app_class="app",
            fd="fd",
            gifsicle_path="gifsicle_path",
        )
        assert params.security_key is None

    @staticmethod
    def test_cant_load_invalid_security_key_file():
        expected_msg = (
            "Could not find security key file at /bogus."
            " Please verify the keypath argument."
        )
        with pytest.raises(ValueError, match=re.escape(expected_msg)):
            ServerParameters(
                port=8888,
                ip="0.0.0.0",
                config_path="/my/config_path.conf",
                keyfile="/bogus",
                log_level="debug",
                app_class="app",
                fd="fd",
                gifsicle_path="gifsicle_path",
            )

    @staticmethod
    def test_cant_load_relative_security_key_outside_working_directory():
        with TemporaryDirectory() as temporary_directory:
            temporary_path = Path(temporary_directory)
            working_directory = temporary_path / "working-directory"
            working_directory.mkdir()
            (temporary_path / "thumbor.key").write_text(
                "SECURITY_KEY_FILE", encoding="utf-8"
            )

            expected_msg = (
                "Security key file path ../thumbor.key resolves outside "
                "its allowed directory. Please verify the keypath argument."
            )

            with mock.patch(
                "thumbor.context.Path.cwd", return_value=working_directory
            ):
                with pytest.raises(ValueError) as error:
                    ServerParameters(
                        port=8888,
                        ip="0.0.0.0",
                        config_path="/my/config_path.conf",
                        keyfile="../thumbor.key",
                        log_level="debug",
                        app_class="app",
                        fd="fd",
                        gifsicle_path="gifsicle_path",
                    )

            assert str(error.value) == expected_msg

    @staticmethod
    def test_can_load_absolute_security_key_outside_working_directory():
        with TemporaryDirectory() as temporary_directory:
            temporary_path = Path(temporary_directory)
            working_directory = temporary_path / "working-directory"
            working_directory.mkdir()
            keyfile = temporary_path / "thumbor.key"
            keyfile.write_text("SECURITY_KEY_FILE", encoding="utf-8")

            with mock.patch(
                "thumbor.context.Path.cwd", return_value=working_directory
            ):
                params = ServerParameters(
                    port=8888,
                    ip="0.0.0.0",
                    config_path="/my/config_path.conf",
                    keyfile=str(keyfile),
                    log_level="debug",
                    app_class="app",
                    fd="fd",
                    gifsicle_path="gifsicle_path",
                )

            assert params.security_key == b"SECURITY_KEY_FILE"

    @staticmethod
    def test_cant_load_absolute_security_key_symlink_outside_its_directory():
        with TemporaryDirectory() as temporary_directory:
            temporary_path = Path(temporary_directory)
            allowed_directory = temporary_path / "keys"
            allowed_directory.mkdir()
            keyfile = temporary_path / "thumbor.key"
            keyfile.write_text("SECURITY_KEY_FILE", encoding="utf-8")
            keyfile_symlink = allowed_directory / "thumbor.key"
            keyfile_symlink.symlink_to(keyfile)

            expected_msg = (
                f"Security key file path {keyfile_symlink} resolves outside "
                "its allowed directory. Please verify the keypath argument."
            )

            with pytest.raises(ValueError) as error:
                ServerParameters(
                    port=8888,
                    ip="0.0.0.0",
                    config_path="/my/config_path.conf",
                    keyfile=str(keyfile_symlink),
                    log_level="debug",
                    app_class="app",
                    fd="fd",
                    gifsicle_path="gifsicle_path",
                )

            assert str(error.value) == expected_msg


class RequestParametersTestCase(TestCase):
    @staticmethod
    def test_can_create_request_parameters():
        params = RequestParameters()

        assert params.debug is False
        assert params.meta is False
        assert params.trim is None
        assert params.crop == {"top": 0, "right": 0, "bottom": 0, "left": 0}
        assert params.should_crop is False

        assert params.adaptive is False
        assert params.full is False
        assert params.fit_in is False
        assert params.stretch is False

        assert params.width == 0
        assert params.height == 0

        assert params.horizontal_flip is False
        assert params.vertical_flip is False

        assert params.halign == "center"
        assert params.valign == "middle"

        assert params.smart is False

        assert params.filters == []
        assert params.image_url is None
        assert params.url is None
        assert params.detection_error is None
        assert params.quality == 80
        assert params.buffer is None

        assert params.focal_points == []

        assert params.hash is None
        assert params.prevent_result_storage is False
        assert params.unsafe is False
        assert params.format is None
        assert params.accepts_webp is False
        assert params.accepts_avif is False
        assert params.accepts_heif is False
        assert params.accepts_png is False
        assert params.accepts_jpeg is False
        assert params.max_bytes is None
        assert params.max_age is None
        assert params.zoom == 0.0

    @staticmethod
    def test_can_get_params_with_trim():
        params = RequestParameters(trim="trim")
        assert params.trim_pos == "top-left"
        assert params.trim_tolerance == 0

    @staticmethod
    def test_can_get_params_with_trim_with_custom_pos():
        params = RequestParameters(trim="trim:bottom-right:10")
        assert params.trim_pos == "bottom-right"
        assert params.trim_tolerance == 10

    @staticmethod
    def test_can_get_params_with_crop():
        params = RequestParameters(
            crop_left=10,
            crop_right=20,
            crop_top=30,
            crop_bottom=40,
        )
        assert params.crop == {
            "top": 30,
            "right": 20,
            "bottom": 40,
            "left": 10,
        }

    @staticmethod
    def test_can_get_params_with_custom_crop():
        params = RequestParameters(
            crop={"top": 30, "right": 20, "bottom": 40, "left": 10}
        )
        assert params.crop == {
            "top": 30,
            "right": 20,
            "bottom": 40,
            "left": 10,
        }
        assert params.should_crop is True

    @staticmethod
    def test_can_get_orig_dimensions():
        params = RequestParameters(
            width="orig",
            height="orig",
        )
        assert params.width == "orig"
        assert params.height == "orig"

    @staticmethod
    def test_can_add_filters():
        params = RequestParameters(filters=["a", "b"])
        assert len(params.filters) == 2

    @staticmethod
    def test_can_add_focal_points():
        params = RequestParameters(focal_points=["a", "b"])
        assert len(params.focal_points) == 2

    @staticmethod
    def test_can_get_params_from_request():
        request = mock.Mock(
            path="/test.jpg",
            headers={
                "Accept": "image/webp,image/avif,image/heif,image/png,image/jpeg"
            },
        )
        params = RequestParameters(request=request, image="/test.jpg")
        assert params.accepts_webp is True
        assert params.accepts_avif is True
        assert params.accepts_heif is True
        assert params.accepts_png is True
        assert params.accepts_jpeg is True
        assert params.image_url == "/test.jpg"

    @staticmethod
    def test_accept_header_respects_quality_and_is_case_insensitive():
        request = mock.Mock(
            path="/test.jpg",
            headers={
                "Accept": "IMAGE/AVIF;Q=0, IMAGE/WEBP;Q=0.8, image/png;q=0"
            },
        )

        params = RequestParameters(request=request)

        assert params.accepts_avif is False
        assert params.accepts_webp is True
        assert params.accepts_png is False

    @staticmethod
    def test_explicit_jpeg_rejection_overrides_accept_any():
        request = mock.Mock(
            path="/test.jpg",
            headers={"Accept": "image/jpeg;q=0,*/*;q=0.8"},
        )

        params = RequestParameters(request=request)

        assert params.accepts_jpeg is False

    @staticmethod
    def test_accept_any_keeps_legacy_jpeg_support():
        request = mock.Mock(
            path="/test.jpg",
            headers={"Accept": "*/*;q=0.8"},
        )

        params = RequestParameters(request=request)

        assert params.accepts_jpeg is True
        assert params.accepts_webp is False

    @staticmethod
    def test_image_wildcard_accepts_only_png_and_jpeg():
        request = mock.Mock(
            path="/test.jpg",
            headers={"Accept": "image/*;q=0.8"},
        )

        params = RequestParameters(request=request)

        assert params.accepts_webp is False
        assert params.accepts_avif is False
        assert params.accepts_heif is False
        assert params.accepts_png is True
        assert params.accepts_jpeg is True

    def test_browser_accept_headers_enable_only_listed_formats(self):
        # Image Accept values from MDN's "List of default Accept values".
        browsers = {
            "Safari before macOS Big Sur": (
                "image/png,image/svg+xml,image/*;q=0.8,video/*;q=0.8,"
                "*/*;q=0.5",
                (False, False, False),
            ),
            "Safari since macOS Big Sur": (
                "image/webp,image/png,image/svg+xml,image/*;q=0.8,"
                "video/*;q=0.8,*/*;q=0.5",
                (True, False, False),
            ),
            "Firefox 128 to 157": (
                "image/avif,image/webp,image/png,image/svg+xml,"
                "image/*;q=0.8,*/*;q=0.5",
                (True, True, False),
            ),
            "Chrome and Edge 121 and later": (
                "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                (True, True, False),
            ),
        }

        for browser, (accept, expected) in browsers.items():
            with self.subTest(browser):
                request = mock.Mock(
                    path="/test.jpg", headers={"Accept": accept}
                )

                params = RequestParameters(request=request)

                assert (
                    params.accepts_webp,
                    params.accepts_avif,
                    params.accepts_heif,
                ) == expected

    @staticmethod
    def test_image_wildcard_rejection_overrides_accept_any():
        request = mock.Mock(
            path="/test.jpg",
            headers={"Accept": "image/*;q=0,*/*;q=0.8"},
        )

        params = RequestParameters(request=request)

        assert params.accepts_webp is False
        assert params.accepts_avif is False
        assert params.accepts_heif is False
        assert params.accepts_png is False
        assert params.accepts_jpeg is False

    @staticmethod
    def test_accept_header_parses_quoted_delimiters_before_quality():
        request = mock.Mock(
            path="/test.jpg",
            headers={"Accept": 'image/webp;profile="a,b;c";q=0,image/jpeg'},
        )

        params = RequestParameters(request=request)

        assert params.accepts_webp is False
        assert params.accepts_jpeg is True

    @staticmethod
    def test_unparameterized_media_range_controls_default_representation():
        request = mock.Mock(
            path="/test.jpg",
            headers={"Accept": "image/webp;profile=foo;q=1,image/webp;q=0"},
        )

        params = RequestParameters(request=request)

        assert params.accepts_webp is False

    @staticmethod
    def test_canonical_jpeg_rejection_takes_precedence_over_jpg_alias():
        request = mock.Mock(
            path="/test.jpg",
            headers={"Accept": "image/jpeg;q=0,image/jpg;q=1"},
        )

        params = RequestParameters(request=request)

        assert params.accepts_jpeg is False

    @staticmethod
    def test_preserves_legacy_positional_arguments():
        request = mock.Mock(
            path="/legacy.jpg",
            headers={"Accept": "image/webp"},
        )
        legacy_positional_arguments = [None] * 32
        legacy_positional_arguments[28:] = [True, request, 3600, False]

        params = RequestParameters(*legacy_positional_arguments)

        assert params.url == "/legacy.jpg"
        assert params.accepts_webp is True
        assert params.max_age == 3600
        assert params.auto_png_to_jpg is False


class ContextImporterTestCase(TestCase):
    @staticmethod
    def test_can_create_context_importer():
        cfg = Config(
            RESULT_STORAGE="thumbor.result_storages.file_storage",
        )
        importer = Importer(cfg)
        importer.import_modules()
        ctx = Context(config=cfg, importer=importer)

        ctx_importer = ContextImporter(ctx, importer)
        assert ctx_importer.context == ctx
        assert ctx_importer.importer == importer

        assert ctx_importer.engine.__class__ == importer.engine
        assert ctx_importer.gif_engine.__class__ == importer.gif_engine

        assert ctx_importer.storage.__class__ == importer.storage
        assert ctx_importer.result_storage.__class__ == importer.result_storage
        assert (
            ctx_importer.upload_photo_storage.__class__
            == importer.upload_photo_storage
        )

        assert ctx_importer.loader == importer.loader
        assert ctx_importer.detectors == importer.detectors
        assert ctx_importer.filters == importer.filters
        assert ctx_importer.optimizers == importer.optimizers
        assert ctx_importer.url_signer == importer.url_signer


def chain_of_links(directory, target, length):
    directory.mkdir()
    for number in range(length):
        link = directory / f"link-{number}"
        link.symlink_to(target)
        target = link

    return target


def handed_over(descriptor):
    # What thumbor inherits from whoever starts it is not close-on-exec,
    # unlike what a process opens
    os.set_inheritable(descriptor, True)

    return descriptor


def open_elsewhere(tmp_path, flags):
    keyfile = tmp_path / "elsewhere" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.write_bytes(b"SECURITY_KEY_FILE\n")

    return os.open(keyfile, flags)


def link_replaced_after_the_check(tmp_path, descriptor, replacement):
    keyfile = tmp_path / "keys" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.symlink_to(f"/dev/fd/{descriptor}")
    (tmp_path / "another-file").write_bytes(b"ANOTHER_FILE\n")
    (tmp_path / "a-directory").mkdir()
    # pylint: disable-next=protected-access
    resolve_key_file = thumbor.context._resolve_key_file

    def resolve_then_replace(*args):
        resolved = resolve_key_file(*args)
        keyfile.unlink()
        keyfile.symlink_to(tmp_path / replacement)

        return resolved

    return keyfile, mock.patch.object(
        thumbor.context, "_resolve_key_file", side_effect=resolve_then_replace
    )


def server_parameters(keyfile):
    return ServerParameters(
        port=8888,
        ip="0.0.0.0",
        config_path="/my/config_path.conf",
        keyfile=str(keyfile),
        log_level="debug",
        app_class="app",
    )


@pytest.fixture(name="pipe_it_opened_itself")
def fixture_pipe_it_opened_itself():
    reader, writer = os.pipe()
    os.write(writer, b"SECURITY_KEY_FILE\n")
    os.close(writer)
    yield reader
    os.close(reader)


@pytest.fixture(name="pipe")
def fixture_pipe(pipe_it_opened_itself):
    return handed_over(pipe_it_opened_itself)


@pytest.fixture(name="piped_stdin")
def fixture_piped_stdin(pipe):
    stdin = os.dup(0)
    os.dup2(pipe, 0)
    yield
    os.dup2(stdin, 0)
    os.close(stdin)


@pytest.fixture(name="pipe_of_another_process")
def fixture_pipe_of_another_process():
    with subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.PIPE,
    ) as process:
        process.stdin.write(b"SECURITY_KEY_FILE\n")
        process.stdin.close()
        yield f"/proc/{process.pid}/fd/0"
        process.kill()


@pytest.fixture(name="file_it_opened_itself")
def fixture_file_it_opened_itself(tmp_path):
    descriptor = open_elsewhere(tmp_path, os.O_RDONLY)
    yield descriptor
    os.close(descriptor)


@pytest.fixture(name="open_file")
def fixture_open_file(file_it_opened_itself):
    return handed_over(file_it_opened_itself)


@pytest.fixture(
    name="file_it_cant_read_from",
    params=[
        pytest.param(
            getattr(os, "O_PATH", 0),
            id="a descriptor that only names the file",
            marks=pytest.mark.skipif(
                not hasattr(os, "O_PATH"), reason="the platform has no O_PATH"
            ),
        ),
        pytest.param(
            os.O_WRONLY | os.O_RDWR,
            id="the access mode that neither reads nor writes",
            marks=pytest.mark.skipif(
                sys.platform != "linux", reason="only Linux has the mode"
            ),
        ),
    ],
)
def fixture_file_it_cant_read_from(request, tmp_path):
    descriptor = handed_over(open_elsewhere(tmp_path, request.param))
    yield descriptor
    os.close(descriptor)


@pytest.fixture(name="file_on_stdin")
def fixture_file_on_stdin(open_file):
    stdin = os.dup(0)
    os.dup2(open_file, 0)
    yield
    os.dup2(stdin, 0)
    os.close(stdin)


@pytest.fixture(name="file_of_another_process")
def fixture_file_of_another_process(tmp_path):
    keyfile = tmp_path / "elsewhere" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.write_bytes(b"SECURITY_KEY_FILE\n")
    with (
        keyfile.open("rb") as stdin,
        subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"], stdin=stdin
        ) as process,
    ):
        yield f"/proc/{process.pid}/fd/0"
        process.kill()


@pytest.fixture(name="deleted_file_of_another_process")
def fixture_deleted_file_of_another_process(tmp_path):
    keyfile = tmp_path / "other" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.write_bytes(b"KEY_OF_ANOTHER_PROCESS\n")
    with (
        keyfile.open("rb") as stdin,
        subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"], stdin=stdin
        ) as process,
    ):
        keyfile.unlink()
        yield f"/proc/{process.pid}/fd/0", f"{keyfile} (deleted)"
        process.kill()


@pytest.fixture(name="deleted_pipe_of_another_process")
def fixture_deleted_pipe_of_another_process(tmp_path):
    pipe = tmp_path / "other" / "thumbor.key"
    pipe.parent.mkdir()
    os.mkfifo(pipe)
    descriptor = os.open(pipe, os.O_RDWR)
    os.write(descriptor, b"KEY_OF_ANOTHER_PROCESS\n")
    # The process leaves by itself, so whoever reads its pipe gets to the end
    with subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(3)"], stdin=descriptor
    ) as process:
        os.close(descriptor)
        pipe.unlink()
        yield f"/proc/{process.pid}/fd/0", f"{pipe} (deleted)"
        process.kill()


@pytest.fixture(name="file_in_a_closed_directory")
def fixture_file_in_a_closed_directory(tmp_path):
    keyfile = tmp_path / "closed" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.write_bytes(b"SECURITY_KEY_FILE\n")
    descriptor = handed_over(os.open(keyfile, os.O_RDONLY))
    keyfile.parent.chmod(0)
    yield descriptor
    keyfile.parent.chmod(0o700)
    os.close(descriptor)


@pytest.fixture(name="file_open_to_read_and_write")
def fixture_file_open_to_read_and_write(tmp_path):
    descriptor = handed_over(open_elsewhere(tmp_path, os.O_RDWR))
    yield descriptor
    os.close(descriptor)


@pytest.fixture(name="log_file")
def fixture_log_file(tmp_path):
    log = tmp_path / "elsewhere" / "thumbor.log"
    log.parent.mkdir()
    log.write_bytes(b"WHAT_THUMBOR_LOGGED\n")
    descriptor = handed_over(os.open(log, os.O_WRONLY | os.O_APPEND))
    yield descriptor
    os.close(descriptor)


@pytest.fixture(name="deleted_file")
def fixture_deleted_file(tmp_path):
    keyfile = tmp_path / "thumbor.key"
    keyfile.write_bytes(b"SECURITY_KEY_FILE")
    descriptor = handed_over(os.open(keyfile, os.O_RDONLY))
    keyfile.unlink()
    yield descriptor
    os.close(descriptor)


@pytest.fixture(name="terminal")
def fixture_terminal():
    controller, terminal = os.openpty()
    yield handed_over(terminal)
    os.close(controller)
    os.close(terminal)


def test_can_load_security_key_from_a_process_substitution(pipe):
    params = server_parameters(f"/dev/fd/{pipe}")

    assert params.security_key == b"SECURITY_KEY_FILE"


@pytest.mark.usefixtures("piped_stdin")
def test_can_load_security_key_from_the_standard_input():
    params = server_parameters("/dev/stdin")

    assert params.security_key == b"SECURITY_KEY_FILE"


def test_can_load_security_key_from_a_named_pipe(tmp_path):
    keyfile = tmp_path / "thumbor.key"
    os.mkfifo(keyfile)
    writer = Thread(
        target=keyfile.write_bytes, args=(b"SECURITY_KEY_FILE",), daemon=True
    )
    writer.start()

    params = server_parameters(keyfile)
    writer.join(timeout=5)

    assert params.security_key == b"SECURITY_KEY_FILE"


def test_cant_load_security_key_from_a_named_pipe_outside_its_directory(
    tmp_path,
):
    os.mkfifo(tmp_path / "pipe")
    keyfile = tmp_path / "keys" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.symlink_to(tmp_path / "pipe")

    with pytest.raises(ValueError, match="resolves outside"):
        server_parameters(keyfile)


def test_cant_load_security_key_from_a_relative_path_to_another_pipe(
    pipe, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    keyfile = os.path.relpath(f"/dev/fd/{pipe}", tmp_path)

    with pytest.raises(ValueError, match="resolves outside"):
        server_parameters(keyfile)


def test_missing_security_key_outside_the_working_directory_is_not_found(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)

    with pytest.raises(ValueError, match="Could not find security key file"):
        server_parameters("../missing.key")


def test_cant_load_security_key_from_a_link_to_the_pipe_of_another_process(
    pipe_of_another_process, tmp_path
):
    keyfile = tmp_path / "thumbor.key"
    keyfile.symlink_to(pipe_of_another_process)

    with pytest.raises(ValueError, match="Could not find security key file"):
        server_parameters(keyfile)


@pytest.mark.usefixtures("file_on_stdin")
def test_can_load_security_key_from_a_file_on_the_standard_input():
    params = server_parameters("/dev/stdin")

    assert params.security_key == b"SECURITY_KEY_FILE"


def test_can_load_security_key_from_a_file_behind_a_descriptor(open_file):
    params = server_parameters(f"/dev/fd/{open_file}")

    assert params.security_key == b"SECURITY_KEY_FILE"


@pytest.mark.usefixtures("file_on_stdin")
def test_can_load_security_key_from_a_link_to_the_standard_input(tmp_path):
    keyfile = tmp_path / "keys" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.symlink_to("/dev/stdin")

    params = server_parameters(keyfile)

    assert params.security_key == b"SECURITY_KEY_FILE"


@pytest.mark.usefixtures("file_on_stdin")
def test_can_load_security_key_from_a_relative_link_to_the_standard_input(
    tmp_path,
):
    keyfile = tmp_path / "keys" / "thumbor.key"
    keyfile.parent.mkdir()
    (keyfile.parent / "stdin").symlink_to("/dev/stdin")
    keyfile.symlink_to("stdin")

    params = server_parameters(keyfile)

    assert params.security_key == b"SECURITY_KEY_FILE"


@pytest.mark.usefixtures("file_on_stdin")
def test_can_load_security_key_through_a_chain_of_links_to_the_standard_input(
    tmp_path,
):
    keyfile = chain_of_links(tmp_path / "keys", "/dev/stdin", 10)

    params = server_parameters(keyfile)

    assert params.security_key == b"SECURITY_KEY_FILE"


@pytest.mark.parametrize("handed_to_thumbor", ["open_file", "pipe"])
@pytest.mark.parametrize("replacement", ["another-file", "a-directory"])
def test_reads_the_descriptor_that_a_link_led_to_when_it_was_checked(
    handed_to_thumbor, replacement, request, tmp_path
):
    keyfile, replaced_after_the_check = link_replaced_after_the_check(
        tmp_path, request.getfixturevalue(handed_to_thumbor), replacement
    )

    with replaced_after_the_check:
        params = server_parameters(keyfile)

    assert keyfile.readlink() == tmp_path / replacement
    assert params.security_key == b"SECURITY_KEY_FILE"


@pytest.mark.skipif(os.geteuid() == 0, reason="root enters any directory")
def test_can_load_security_key_from_a_descriptor_in_a_directory_it_cant_enter(
    file_in_a_closed_directory,
):
    params = server_parameters(f"/dev/fd/{file_in_a_closed_directory}")

    assert params.security_key == b"SECURITY_KEY_FILE"


def test_can_load_security_key_from_a_descriptor_whose_path_it_cant_follow(
    open_file,
):
    resolve = Path.resolve

    def resolve_what_it_may(path, strict=False):
        if path.name == str(open_file):
            raise PermissionError(errno.EACCES, "Permission denied", str(path))

        return resolve(path, strict=strict)

    with mock.patch.object(
        Path, "resolve", autospec=True, side_effect=resolve_what_it_may
    ):
        params = server_parameters(f"/dev/fd/{open_file}")

    assert params.security_key == b"SECURITY_KEY_FILE"


def test_can_load_security_key_from_a_descriptor_it_can_also_write_to(
    file_open_to_read_and_write,
):
    params = server_parameters(f"/dev/fd/{file_open_to_read_and_write}")

    assert params.security_key == b"SECURITY_KEY_FILE"


def test_can_load_security_key_from_a_deleted_file_behind_a_descriptor(
    deleted_file,
):
    params = server_parameters(f"/dev/fd/{deleted_file}")

    assert params.security_key == b"SECURITY_KEY_FILE"


def test_cant_load_security_key_from_a_relative_path_to_a_descriptor(
    open_file, tmp_path, monkeypatch
):
    working_directory = tmp_path / "work"
    working_directory.mkdir()
    monkeypatch.chdir(working_directory)
    keyfile = os.path.relpath(f"/dev/fd/{open_file}", working_directory)

    with pytest.raises(ValueError, match="resolves outside"):
        server_parameters(keyfile)


def test_cant_load_security_key_from_a_link_to_the_file_of_another_process(
    file_of_another_process, tmp_path
):
    keyfile = tmp_path / "keys" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.symlink_to(file_of_another_process)

    with pytest.raises(ValueError, match="resolves outside"):
        server_parameters(keyfile)


@pytest.mark.usefixtures("file_on_stdin")
def test_cant_load_security_key_from_the_deleted_file_of_another_process(
    deleted_file_of_another_process, tmp_path
):
    descriptor, name_its_link_reads_as = deleted_file_of_another_process
    Path(name_its_link_reads_as).symlink_to("/dev/stdin")
    keyfile = tmp_path / "keys" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.symlink_to(descriptor)

    with pytest.raises(ValueError, match="resolves outside"):
        server_parameters(keyfile)


def test_cant_load_security_key_from_a_number_no_descriptor_has(
    deleted_file_of_another_process, tmp_path
):
    descriptor, name_its_link_reads_as = deleted_file_of_another_process
    Path(name_its_link_reads_as).symlink_to("/dev/fd/" + "9" * 20)
    keyfile = tmp_path / "keys" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.symlink_to(descriptor)

    with pytest.raises(ValueError, match="Could not find security key file"):
        server_parameters(keyfile)


@pytest.mark.usefixtures("piped_stdin")
def test_cant_load_security_key_from_the_deleted_pipe_of_another_process(
    deleted_pipe_of_another_process, tmp_path
):
    descriptor, name_its_link_reads_as = deleted_pipe_of_another_process
    Path(name_its_link_reads_as).symlink_to("/dev/stdin")
    keyfile = tmp_path / "keys" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.symlink_to(descriptor)

    with pytest.raises(ValueError, match="Could not find"):
        server_parameters(keyfile)


def test_cant_load_security_key_from_a_descriptor_it_opened_itself(
    file_it_opened_itself,
):
    with pytest.raises(ValueError, match="resolves outside"):
        server_parameters(f"/dev/fd/{file_it_opened_itself}")


def test_can_load_security_key_from_a_pipe_it_opened_itself(
    pipe_it_opened_itself,
):
    params = server_parameters(f"/dev/fd/{pipe_it_opened_itself}")

    assert params.security_key == b"SECURITY_KEY_FILE"


def test_can_load_security_key_from_a_link_to_a_pipe_it_opened_itself(
    pipe_it_opened_itself, tmp_path
):
    keyfile = tmp_path / "keys" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.symlink_to(f"/dev/fd/{pipe_it_opened_itself}")

    params = server_parameters(keyfile)

    assert params.security_key == b"SECURITY_KEY_FILE"


def test_cant_load_security_key_from_a_link_to_a_descriptor_it_opened_itself(
    file_it_opened_itself, tmp_path
):
    keyfile = tmp_path / "keys" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.symlink_to(f"/dev/fd/{file_it_opened_itself}")

    with pytest.raises(ValueError, match="resolves outside"):
        server_parameters(keyfile)


def test_cant_load_security_key_from_a_descriptor_it_can_only_write_to(
    log_file,
):
    with pytest.raises(ValueError, match="resolves outside"):
        server_parameters(f"/dev/fd/{log_file}")


def test_cant_load_security_key_from_a_descriptor_it_cant_read_from(
    file_it_cant_read_from,
):
    with pytest.raises(ValueError, match="resolves outside"):
        server_parameters(f"/dev/fd/{file_it_cant_read_from}")


def test_cant_load_security_key_from_a_link_to_a_descriptor_it_can_only_write_to(
    log_file, tmp_path
):
    keyfile = tmp_path / "keys" / "thumbor.key"
    keyfile.parent.mkdir()
    keyfile.symlink_to(f"/dev/fd/{log_file}")

    with pytest.raises(ValueError, match="resolves outside"):
        server_parameters(keyfile)


@pytest.mark.usefixtures("file_on_stdin")
def test_cant_load_security_key_through_more_links_than_linux_follows(
    tmp_path,
):
    keyfile = chain_of_links(tmp_path / "keys", "/dev/stdin", 41)

    with pytest.raises(ValueError, match="resolves outside"):
        server_parameters(keyfile)


def test_cant_load_security_key_from_the_directory_of_the_descriptors():
    with pytest.raises(ValueError, match="resolves outside"):
        server_parameters("/dev/fd/..")


def test_cant_load_security_key_from_a_terminal(terminal):
    with pytest.raises(ValueError, match="Could not find security key file"):
        server_parameters(f"/dev/fd/{terminal}")


def test_cant_load_security_key_from_a_closed_descriptor(open_file):
    closed = os.dup(open_file)
    os.close(closed)

    with pytest.raises(ValueError, match="Could not find security key file"):
        server_parameters(f"/dev/fd/{closed}")


def test_cant_load_security_key_from_a_directory(tmp_path):
    with pytest.raises(ValueError, match="Could not find security key file"):
        server_parameters(tmp_path)


def test_cant_load_security_key_from_a_device():
    with pytest.raises(ValueError, match="Could not find security key file"):
        server_parameters("/dev/null")


def test_can_load_security_key_from_a_file_where_there_is_no_fcntl(tmp_path):
    original_import = builtins.__import__

    def import_without_fcntl(name, *args, **kwargs):
        if name == "fcntl":
            raise ImportError("No module named 'fcntl'")

        return original_import(name, *args, **kwargs)

    keyfile = tmp_path / "thumbor.key"
    keyfile.write_bytes(b"SECURITY_KEY_FILE\n")
    spec = importlib.util.spec_from_file_location(
        "context_without_fcntl", thumbor.context.__file__
    )
    context = importlib.util.module_from_spec(spec)

    with mock.patch("builtins.__import__", side_effect=import_without_fcntl):
        spec.loader.exec_module(context)
        params = context.ServerParameters(
            port=8888,
            ip="0.0.0.0",
            config_path="/my/config_path.conf",
            keyfile=str(keyfile),
            log_level="debug",
            app_class="app",
        )

    assert params.security_key == b"SECURITY_KEY_FILE"
