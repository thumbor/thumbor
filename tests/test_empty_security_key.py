# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import pytest

from thumbor.config import Config
from thumbor.context import ServerParameters
from thumbor.server import get_config, validate_config


@pytest.fixture(name="load_keys")
def fixture_load_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "_allow_environment_variables", False)

    def load_keys(allow_unsafe_url, conf_key="key", env_key=None, file=None):
        config_path = tmp_path / "thumbor.conf"
        config_path.write_text(
            f"SECURITY_KEY = {conf_key!r}\n"
            f"ALLOW_UNSAFE_URL = {allow_unsafe_url}\n"
        )
        if env_key is not None:
            monkeypatch.setenv("SECURITY_KEY", env_key)

        keyfile = None
        if file is not None:
            keyfile = tmp_path / "thumbor.key"
            keyfile.write_bytes(file)

        server_parameters = ServerParameters(
            port=8888,
            ip="127.0.0.1",
            config_path=str(config_path),
            keyfile=keyfile and str(keyfile),
            log_level="debug",
            app_class="app",
        )

        return (
            get_config(str(config_path), env_key is not None),
            server_parameters,
        )

    return load_keys


EMPTY_KEYS = [
    pytest.param({"conf_key": ""}, id="conf"),
    pytest.param({"conf_key": "\x00"}, id="nul conf"),
    pytest.param({"env_key": ""}, id="environment"),
    pytest.param({"file": b""}, id="file"),
    pytest.param({"file": b" \t\r\n\n"}, id="white space file"),
    pytest.param({"file": b"\x00" * 65}, id="nul file"),
]


@pytest.mark.parametrize("keys", EMPTY_KEYS)
def test_an_empty_key_stops_thumbor_with_unsafe_urls_off(load_keys, keys):
    config, server_parameters = load_keys(False, **keys)

    with pytest.raises(RuntimeError, match="is empty"):
        validate_config(config, server_parameters)


@pytest.mark.parametrize("keys", EMPTY_KEYS)
def test_an_empty_key_is_a_warning_with_unsafe_urls_on(
    load_keys, caplog, keys
):
    config, server_parameters = load_keys(True, **keys)

    validate_config(config, server_parameters)

    assert "security key of this instance of thumbor is empty" in caplog.text
    assert server_parameters.security_key != "key"


@pytest.mark.parametrize("allow_unsafe_url", [True, False])
@pytest.mark.parametrize(
    "keys,expected",
    [
        ({"conf_key": "\x00key\x00"}, "\x00key\x00"),
        ({"conf_key": " "}, " "),
        ({"conf_key": "", "env_key": "from-env"}, "from-env"),
        ({"conf_key": "", "file": b"\x00\x01\n"}, b"\x00\x01"),
    ],
    ids=["conf", "white space conf", "environment", "file"],
)
def test_a_key_that_is_not_empty_is_kept(
    load_keys, caplog, allow_unsafe_url, keys, expected
):
    config, server_parameters = load_keys(allow_unsafe_url, **keys)

    validate_config(config, server_parameters)

    assert server_parameters.security_key == expected
    assert not caplog.records
