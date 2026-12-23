#!/usr/bin/python
# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import logging
import logging.config
import os
import re
import sys
import warnings
from inspect import signature
from os.path import dirname, expanduser
from shutil import which
from socket import socket

import tornado.ioloop
from derpconf.config import ConfigurationError
from PIL import Image
from tornado import netutil
from tornado.httpserver import HTTPServer

from thumbor.config import Config
from thumbor.console import get_server_parameters
from thumbor.context import Context, is_empty_security_key
from thumbor.filters.format import ALLOWED_FORMATS, normalize_format
from thumbor.importer import Importer
from thumbor.loaders import warn_legacy_allowed_sources
from thumbor.signal_handler import setup_signal_handler
from thumbor.upload_auth import is_valid_token, split_tokens
from thumbor.utils import EXTENSION

# The handler compares entries with the size it parsed from the URL as text,
# so a leading zero such as "0400x200" or a non-ASCII digit would never
# match. re.ASCII keeps \d to 0-9.
ALLOWED_SIZE_RE = re.compile(
    r"(?:0|[1-9]\d*|orig)x(?:0|[1-9]\d*|orig)", re.ASCII
)

MIN_UPLOAD_AUTH_TOKEN_LENGTH = 32

FORMAT_FILTER_OUTPUT_FORMATS = {
    normalize_format(fmt) for fmt in ALLOWED_FORMATS
}
KNOWN_SOURCE_FORMATS = {ext.lstrip(".") for ext in EXTENSION.values()}
SOURCE_FORMAT_RE = re.compile(r"[a-z0-9]+", re.ASCII)


def get_as_integer(value):
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def derpconf_takes_prefix():
    parameters = signature(Config.allow_environment_variables).parameters

    return "prefix" in parameters


def allow_environment_variables(prefix=""):
    if not prefix:
        Config.allow_environment_variables()
        return

    # derpconf 0.8.4, which thumbor still accepts, takes no prefix.
    if not derpconf_takes_prefix():
        raise ConfigurationError(
            "--environment-prefix needs a derpconf newer than 0.8.4: the "
            "installed one cannot read environment variables under a prefix."
        )

    Config.allow_environment_variables(  # pylint: disable=unexpected-keyword-arg
        prefix=prefix
    )


def get_config(config_path, use_environment=False, environment_prefix=""):
    if use_environment:
        allow_environment_variables(environment_prefix)

    lookup_paths = [*get_config_directories(), dirname(__file__)]

    return Config.load(
        config_path, conf_name="thumbor.conf", lookup_paths=lookup_paths
    )


def get_config_directories():
    return ["/etc/", expanduser("~"), os.curdir]


def find_config_files():
    found = {}
    for directory in get_config_directories():
        path = os.path.abspath(os.path.join(directory, "thumbor.conf"))
        if os.path.exists(path):
            # Started from the home directory, thumbor reaches one file twice.
            found.setdefault(os.path.realpath(path), path)

    return list(found.values())


def get_ignored_config_warning(config_path):
    if config_path is not None:
        return None

    files = find_config_files()
    if len(files) < 2:
        return None

    return (
        f"Using {files[0]} and ignoring {', '.join(files[1:])}: thumbor.conf "
        "is looked up in /etc, the home directory and the working directory, "
        "in this order, and only the first one found is loaded. Pass -c or "
        "--conf to load a specific file."
    )


def configure_log(config, log_level):
    if config.THUMBOR_LOG_CONFIG and config.THUMBOR_LOG_CONFIG != "":
        logging.config.dictConfig(config.THUMBOR_LOG_CONFIG)
    else:
        logging.basicConfig(
            level=getattr(logging, log_level),
            format=config.THUMBOR_LOG_FORMAT,
            datefmt=config.THUMBOR_LOG_DATE_FORMAT,
        )


def get_importer(config):
    importer = Importer(config)
    importer.import_modules()

    if importer.error_handler_class is not None:
        importer.error_handler = (
            importer.error_handler_class(  # pylint: disable=not-callable
                config
            )
        )

    return importer


def validate_allowed_sizes(allowed_sizes):
    if not isinstance(allowed_sizes, (list, tuple, set, frozenset)):
        raise RuntimeError(
            "ALLOWED_SIZES must be a list of sizes, such as ['400x200']."
        )

    for size in allowed_sizes:
        if not isinstance(size, str) or not ALLOWED_SIZE_RE.fullmatch(size):
            raise RuntimeError(
                f"Invalid ALLOWED_SIZES entry {size!r}. Sizes must look like "
                "'400x200', with 0 for a proportional dimension and 'orig' "
                "for the original one."
            )


def validate_upload_auth(config):
    if not config.UPLOAD_ENABLED:
        return

    if not config.UPLOAD_AUTH_REQUIRED:
        logging.warning(
            "The upload API is enabled without authentication, so any "
            "client can upload images. Set UPLOAD_AUTH_REQUIRED and "
            "UPLOAD_AUTH_TOKENS to require a bearer token."
        )
        return

    tokens = split_tokens(config.UPLOAD_AUTH_TOKENS)
    if tokens is None:
        raise RuntimeError(
            "UPLOAD_AUTH_TOKENS must be a list of tokens or a "
            "comma-separated string."
        )

    if not tokens:
        raise RuntimeError(
            "UPLOAD_AUTH_REQUIRED is enabled but UPLOAD_AUTH_TOKENS is empty."
        )

    for index, token in enumerate(tokens):
        if not is_valid_token(token):
            raise RuntimeError(
                f"UPLOAD_AUTH_TOKENS entry at index {index} is invalid. "
                "Tokens must be non-empty ASCII strings without whitespace."
            )

    if any(len(token) < MIN_UPLOAD_AUTH_TOKEN_LENGTH for token in tokens):
        logging.warning(
            "UPLOAD_AUTH_TOKENS has a token shorter than %d characters; use "
            "a long random value such as the output of "
            "secrets.token_urlsafe(32)",
            MIN_UPLOAD_AUTH_TOKEN_LENGTH,
        )


def validate_format_filter_allowed_conversions(conversions):
    if not isinstance(conversions, dict):
        raise RuntimeError(
            "FORMAT_FILTER_ALLOWED_CONVERSIONS must be a dict of source "
            "formats to lists of output formats, such as {'svg': ['png']}."
        )

    sources = set()
    for source, targets in conversions.items():
        normalized = validate_conversion_source(source)
        if normalized in sources:
            raise RuntimeError(
                f"Duplicate FORMAT_FILTER_ALLOWED_CONVERSIONS source "
                f"{source!r}. Sources are case-insensitive, and jpeg, tiff "
                "and heif match jpg, tif and heic."
            )
        sources.add(normalized)
        validate_conversion_targets(source, targets)


def validate_conversion_source(source):
    normalized = normalize_format(source) if isinstance(source, str) else ""
    if not SOURCE_FORMAT_RE.fullmatch(normalized):
        raise RuntimeError(
            f"Invalid FORMAT_FILTER_ALLOWED_CONVERSIONS source {source!r}. "
            "Sources must be format names such as 'svg', and there is no "
            "wildcard: content in any format thumbor does not report is "
            "checked as 'jpg'."
        )

    # Sources stay free-form: the handler reports the source through
    # thumbor.utils.EXTENSION, which plugins imported after this check can
    # extend. The configured engine never changes it.
    if normalized not in KNOWN_SOURCE_FORMATS:
        logging.warning(
            "FORMAT_FILTER_ALLOWED_CONVERSIONS source %r is not a format "
            "thumbor reports, so it only matches if a plugin adds it to "
            "thumbor.utils.EXTENSION. Content in any other format, JPEG 2000 "
            "and PSD included, is checked as 'jpg'.",
            source,
        )

    return normalized


def validate_conversion_targets(source, targets):
    if not isinstance(targets, (list, tuple, set, frozenset)):
        raise RuntimeError(
            f"Invalid FORMAT_FILTER_ALLOWED_CONVERSIONS entry for "
            f"{source!r}. Output formats must be a list such as ['png'], "
            "or [] to reject every format() call for this source."
        )

    for target in targets:
        if (
            not isinstance(target, str)
            or normalize_format(target) not in FORMAT_FILTER_OUTPUT_FORMATS
        ):
            raise RuntimeError(
                f"Invalid FORMAT_FILTER_ALLOWED_CONVERSIONS output format "
                f"{target!r} for {source!r}. The format() filter supports "
                f"{', '.join(ALLOWED_FORMATS)}."
            )


def validate_config(config, server_parameters):
    if server_parameters.security_key is None:
        server_parameters.security_key = config.SECURITY_KEY

    if not isinstance(server_parameters.security_key, (bytes, str)):
        raise RuntimeError(
            "No security key was found for this instance of thumbor. "
            + "Please provide one using the conf file or a security key file."
        )

    if is_empty_security_key(server_parameters.security_key):
        message = (
            "The security key of this instance of thumbor is empty or holds "
            "only NUL bytes, so anyone can sign URLs. Please check the "
            "security key file, or SECURITY_KEY in the conf file and its "
            "environment variable when --use-environment is set."
        )
        if not config.ALLOW_UNSAFE_URL:
            raise RuntimeError(message)

        logging.warning(message)

    if config.ENGINE or config.USE_GIFSICLE_ENGINE:
        # Error on Image.open when image pixel count is above MAX_IMAGE_PIXELS
        warnings.simplefilter("error", Image.DecompressionBombWarning)

    warn_legacy_allowed_sources(config.ALLOWED_SOURCES)
    validate_allowed_sizes(config.ALLOWED_SIZES)
    validate_upload_auth(config)
    validate_format_filter_allowed_conversions(
        config.FORMAT_FILTER_ALLOWED_CONVERSIONS
    )

    if config.USE_GIFSICLE_ENGINE:
        server_parameters.gifsicle_path = which("gifsicle")

        if server_parameters.gifsicle_path is None:
            raise RuntimeError(
                "If using USE_GIFSICLE_ENGINE configuration to True,"
                " the `gifsicle` binary must be in the PATH "
                "and must be an executable."
            )


def get_context(server_parameters, config, importer):
    return Context(server=server_parameters, config=config, importer=importer)


def get_application(context):
    return context.modules.importer.import_class(context.app_class)(context)


def get_socket_from_fd(fname_or_fd, *, non_blocking=False):
    fd_number = get_as_integer(fname_or_fd)

    if fd_number is not None:
        sock = socket(fileno=fd_number)
        if non_blocking:
            sock.setblocking(False)
    else:
        bind_unix_socket = getattr(netutil, "bind_unix_socket", None)
        if bind_unix_socket is None:
            raise RuntimeError(
                "Unix domain sockets are not supported on this platform. "
                "Use --ip and --port to listen on TCP, or pass a numeric "
                "file descriptor to --fd."
            )
        sock = bind_unix_socket(fname_or_fd)

    return sock


def get_max_body_size(config):
    # Tornado enforces this limit with a bare 400 and a closed connection,
    # which a client that is still sending the body sees as a reset. That is
    # only worth it to keep thumbor from buffering the body of a client
    # without a valid upload token; without authentication the handler
    # answers a large upload with a 412.
    if not (config.UPLOAD_ENABLED and config.UPLOAD_AUTH_REQUIRED):
        return None

    # Tornado compares the limit with the Content-Length of every request, so
    # the string that --use-environment yields would fail requests that have
    # nothing to do with uploads.
    max_size = config.UPLOAD_MAX_SIZE
    if isinstance(max_size, int) and max_size > 0:
        return max_size

    return None


def run_server(application, context):
    server = HTTPServer(
        application,
        xheaders=True,
        max_body_size=get_max_body_size(context.config),
    )

    if context.server.fd is not None:
        sock = get_socket_from_fd(
            context.server.fd,
            non_blocking=context.config.NON_BLOCKING_SOCKETS,
        )
        server.add_socket(sock)

        logging.debug("thumbor starting at fd %s", context.server.fd)
    else:
        server.bind(context.server.port, context.server.ip)

        logging.debug(
            "thumbor starting at %s:%d", context.server.ip, context.server.port
        )

    server.start(context.server.processes)

    return server


def main(arguments=None):
    """Runs thumbor server with the specified arguments."""

    if arguments is None:
        arguments = sys.argv[1:]

    server_parameters = get_server_parameters(arguments)
    config = get_config(
        server_parameters.config_path,
        server_parameters.use_environment,
        server_parameters.environment_prefix,
    )
    configure_log(config, server_parameters.log_level.upper())

    ignored_config_warning = get_ignored_config_warning(
        server_parameters.config_path
    )
    if ignored_config_warning:
        logging.warning(ignored_config_warning)

    validate_config(config, server_parameters)

    importer = get_importer(config)

    with get_context(server_parameters, config, importer) as context:
        application = get_application(context)
        server = run_server(application, context)
        setup_signal_handler(server, config)
        tornado.ioloop.IOLoop.instance().start()


if __name__ == "__main__":
    main(sys.argv[1:])
