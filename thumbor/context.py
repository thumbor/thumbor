# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import os
import stat
from pathlib import Path

from thumbor.filters import FiltersFactory
from thumbor.metrics.logger_metrics import Metrics
from thumbor.threadpool import ThreadPool

# Browsers send image/* even for formats they cannot decode (no WebP in
# Safari before macOS Big Sur, no HEIF in Chrome or Firefox), so the
# wildcard only stands for formats every browser decodes.
IMAGE_WILDCARD_MEDIA_TYPES = frozenset(
    ("image/gif", "image/jpeg", "image/jpg", "image/png")
)


def _split_http_header(value, delimiter):
    parts = []
    current_part = []
    quoted = False
    escaped = False

    for character in value:
        if escaped:
            current_part.append(character)
            escaped = False
            continue

        if quoted and character == "\\":
            current_part.append(character)
            escaped = True
            continue

        if character == '"':
            quoted = not quoted
        elif character == delimiter and not quoted:
            parts.append("".join(current_part))
            current_part = []
            continue

        current_part.append(character)

    parts.append("".join(current_part))
    return parts


def _parse_accept_quality(value):
    try:
        quality = float(value.strip())
    except ValueError:
        return 0.0

    return quality if 0 <= quality <= 1 else 0.0


def _parse_accept_media_range(media_range):
    parts = [part.strip() for part in _split_http_header(media_range, ";")]
    media_type = parts[0].lower()

    if not media_type:
        return None

    for parameter in parts[1:]:
        name, separator, value = parameter.partition("=")
        if not separator:
            continue

        if name.strip().lower() == "q":
            return media_type, _parse_accept_quality(value)

        # Parameters before q apply to the media type itself. Since thumbor
        # cannot match those variants, the media range is not applicable.
        return None

    return media_type, 1.0


def _parse_accept_header(accept_header):
    accepted_media_types = {}

    for media_range in _split_http_header(accept_header or "", ","):
        parsed_media_range = _parse_accept_media_range(media_range)
        if parsed_media_range is None:
            continue

        media_type, quality = parsed_media_range
        accepted_media_types[media_type] = max(
            quality,
            accepted_media_types.get(media_type, 0.0),
        )

    return accepted_media_types


def _accepts_media_type(accepted_media_types, *media_types, allow_any=False):
    for media_type in media_types:
        if media_type in accepted_media_types:
            return accepted_media_types[media_type] > 0

    if not IMAGE_WILDCARD_MEDIA_TYPES.issuperset(media_types):
        return False

    if "image/*" in accepted_media_types:
        return accepted_media_types["image/*"] > 0

    return allow_any and accepted_media_types.get("*/*", 0) > 0


# Same logic as Importer. This class is very useful and will remain like so for now
class Context:  # pylint: disable=too-many-instance-attributes
    """
    Class responsible for containing:
    * Server Configuration Parameters (port, ip, key, etc);
    * Configurations read from config file (or defaults);
    * Importer with imported modules (engine, filters, detectors, etc);
    * Request Parameters (width, height, smart, meta, etc).

    Each instance of this class MUST be unique per request.
    This class should not be cached in the server.
    """

    def __init__(
        self, server=None, config=None, importer=None, request_handler=None
    ):
        self.server = server
        self.config = config

        if importer:
            self.modules = ContextImporter(self, importer)

            if importer.metrics:
                self.metrics = importer.metrics(config)
            else:
                self.metrics = Metrics(config)
        else:
            self.modules = None
            self.metrics = Metrics(config)

        self.app_class = "thumbor.app.ThumborServiceApp"

        if hasattr(self.config, "APP_CLASS"):
            self.app_class = self.config.APP_CLASS

        if (
            hasattr(self.server, "app_class")
            and self.server.app_class != "thumbor.app.ThumborServiceApp"
        ):
            self.app_class = self.server.app_class

        self.filters_factory = FiltersFactory(
            self.modules.filters if self.modules else []
        )
        self.request_handler = request_handler
        self.thread_pool = ThreadPool.instance(
            getattr(config, "ENGINE_THREADPOOL_SIZE", 0)
        )
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, exception_type, value, traceback):
        if self.modules:
            self.modules.cleanup()

        self.thread_pool.cleanup()


# As many links as Linux follows in one path before it gives up
MAX_SYMLINKS = 40


def _resolve_key_file(path, allowed_directory):
    """Return where the key file lives and what its key is read from."""
    try:
        resolved = path.resolve(strict=True)
    except (FileNotFoundError, PermissionError):
        # A pipe can be opened but has no path of its own to resolve to, and
        # neither has a file that was deleted after it was opened. A file in
        # a directory that thumbor may not enter has one that it cannot follow
        descriptor = _own_descriptor(path)

        if descriptor is None:
            raise
    else:
        inside = resolved.is_relative_to(allowed_directory)
        descriptor = None if inside else _own_descriptor(path)

    if descriptor is None:
        return resolved, resolved

    # What thumbor is handed on a descriptor (/dev/stdin, the /dev/fd/N of a
    # process substitution) was chosen by whoever started it, so where it
    # lives is not checked: the entry stands for it. The key is read from
    # the descriptor, since a link that led to it may lead elsewhere by then
    return path.parent.resolve(strict=True) / path.name, descriptor


def _own_descriptor(path):
    # The descriptor of another process is not thumbor's to read, and a link
    # to it would pass for a file in the directory of the key
    own_descriptors = Path("/dev/fd").resolve()
    entry = path

    for _ in range(MAX_SYMLINKS):
        if entry.parent.resolve() == own_descriptors:
            if _is_behind_descriptor(path, entry.name):
                return own_descriptors / entry.name

            break

        if not entry.is_symlink():
            break

        entry = entry.parent / entry.readlink()

    return None


def _is_behind_descriptor(path, name):
    # The text of a link is not always where the kernel goes: the entry of a
    # deleted file in /proc/PID/fd reads as a name that anyone can create, so
    # the file the path opens has to be the one thumbor holds
    if not name.isdecimal():
        return False

    try:
        held = os.fstat(int(name))
    except OverflowError:
        # No descriptor has a number that long
        return False

    if not os.path.samestat(os.stat(path), held):
        return False

    # Not imported with the module: fcntl is missing where there is no
    # /dev/fd either, and thumbor has to load there
    import fcntl  # pylint: disable=import-outside-toplevel

    descriptor = int(name)

    # A close-on-exec descriptor did not come with thumbor from whoever
    # started it. This process opened it, as ctypes does with the program
    # of the interpreter, and nobody chose that file as the key. A pipe has
    # only what was written to it, so a program that runs thumbor in its own
    # process may hand the key over in one
    opened_here = fcntl.fcntl(descriptor, fcntl.F_GETFD) & fcntl.FD_CLOEXEC

    if opened_here and not stat.S_ISFIFO(held.st_mode):
        return False

    # What thumbor cannot read from, a log on the standard output for
    # instance, was not handed to it to be read as a key
    flags = fcntl.fcntl(descriptor, fcntl.F_GETFL)
    readable = flags & os.O_ACCMODE in (os.O_RDONLY, os.O_RDWR)

    return readable and not flags & getattr(os, "O_PATH", 0)


class ServerParameters:  # pylint: disable=too-many-instance-attributes
    def __init__(  # pylint: disable=too-many-positional-arguments
        self,
        port,
        ip,  # pylint: disable=invalid-name
        config_path,
        keyfile,
        log_level,
        app_class,
        debug=False,
        fd=None,  # pylint: disable=invalid-name
        gifsicle_path=None,
        use_environment=False,
        processes=1,
        environment_prefix="",
    ):
        self.port = port
        self.ip = (  # Other people may depend on this pylint: disable=invalid-name
            ip
        )
        self.config_path = config_path
        self.keyfile = keyfile
        self.log_level = log_level
        self.app_class = app_class
        self.debug = debug
        self._security_key = None
        self.load_security_key()
        self.fd = (  # Other people may depend on this pylint: disable=invalid-name
            fd
        )
        self.gifsicle_path = gifsicle_path
        self.use_environment = use_environment
        self.processes = processes
        self.environment_prefix = environment_prefix

    @property
    def security_key(self):
        return self._security_key

    @security_key.setter
    def security_key(self, key):
        self._security_key = key

    def load_security_key(self):
        if not self.keyfile:
            return

        configured_path = Path(self.keyfile)
        path = configured_path

        try:
            if configured_path.is_absolute():
                allowed_directory = configured_path.parent.resolve(strict=True)
                path = allowed_directory / configured_path.name
            else:
                allowed_directory = Path.cwd().resolve(strict=True)
                path = allowed_directory / configured_path

            path, key_file = _resolve_key_file(path, allowed_directory)
        except (OSError, RuntimeError) as error:
            raise ValueError(
                (
                    f"Could not find security key file at {path.absolute()}. "
                    "Please verify the keypath argument."
                )
            ) from error

        if not path.is_relative_to(allowed_directory):
            raise ValueError(
                (
                    f"Security key file path {configured_path} resolves "
                    "outside its allowed directory. Please verify the "
                    "keypath argument."
                )
            )

        if not key_file.is_file() and not key_file.is_fifo():
            raise ValueError(
                (
                    f"Could not find security key file at {path}. "
                    "Please verify the keypath argument."
                )
            )

        with key_file.open("rb") as security_key_file:
            security_key = security_key_file.read().strip()

        self.security_key = security_key


def is_empty_security_key(security_key):
    # HMAC pads a short key with NUL bytes, so a key of nothing but NUL bytes
    # signs like an empty one
    nul = "\x00" if isinstance(security_key, str) else b"\x00"

    return not security_key or not security_key.strip(nul)


class RequestParameters:  # pylint: disable=too-few-public-methods,too-many-instance-attributes,too-many-locals
    def __init__(  # pylint: disable=too-many-positional-arguments
        self,
        debug=False,
        meta=False,
        trim=None,
        crop_left=None,
        crop_top=None,
        crop_right=None,
        crop_bottom=None,
        crop=None,
        adaptive=False,
        full=False,
        fit_in=False,
        stretch=False,
        width=0,
        height=0,
        horizontal_flip=False,
        vertical_flip=False,
        halign="center",
        valign="middle",
        filters=None,
        smart=False,
        quality=80,
        image=None,
        url=None,
        extension=None,  # pylint: disable=unused-argument
        buffer=None,  # pylint: disable=unused-argument
        focal_points=None,
        unsafe=False,
        hash=None,  # pylint: disable=unused-argument,redefined-builtin
        accepts_webp=False,
        request=None,
        max_age=None,
        auto_png_to_jpg=None,
        accepts_avif=False,
        accepts_heif=False,
        accepts_png=False,
        accepts_jpeg=False,
    ):
        self.debug = bool(debug)
        self.meta = bool(meta)
        self.trim = trim

        if trim is not None:
            trim_parts = trim.split(":")
            self.trim_pos = (
                trim_parts[1] if len(trim_parts) > 1 else "top-left"
            )
            self.trim_tolerance = (
                int(trim_parts[2]) if len(trim_parts) > 2 else 0
            )

        if crop is not None:
            self.crop = {k: self.int_or_0(v) for k, v in crop.items()}
        else:
            self.crop = {
                "left": self.int_or_0(crop_left),
                "right": self.int_or_0(crop_right),
                "top": self.int_or_0(crop_top),
                "bottom": self.int_or_0(crop_bottom),
            }

        self.should_crop = (
            self.crop["left"] > 0
            or self.crop["top"] > 0
            or self.crop["right"] > 0
            or self.crop["bottom"] > 0
        )

        self.adaptive = bool(adaptive)
        self.full = bool(full)
        self.fit_in = bool(fit_in)
        self.stretch = bool(stretch)

        self.width = "orig" if width == "orig" else self.int_or_0(width)
        self.height = "orig" if height == "orig" else self.int_or_0(height)
        self.horizontal_flip = bool(horizontal_flip)
        self.vertical_flip = bool(vertical_flip)
        self.halign = halign or "center"
        self.valign = valign or "middle"
        self.smart = bool(smart)

        if filters is None:
            filters = []

        self.filters = filters
        self.image_url = image
        self.url = url
        self.detection_error = None
        self.quality = quality
        self.buffer = None

        if focal_points is None:
            focal_points = []

        self.focal_points = focal_points
        self.hash = hash
        self.prevent_result_storage = False
        self.unsafe = unsafe == "unsafe" or unsafe is True
        self.format = None
        self._set_accepted_image_formats(
            (
                accepts_webp,
                accepts_avif,
                accepts_heif,
                accepts_png,
                accepts_jpeg,
            )
        )
        self.max_bytes = None
        self.no_upscale = False
        self.zoom = 0.0
        self.max_age = max_age
        self.auto_png_to_jpg = auto_png_to_jpg
        self.headers = None
        self._accepted_media_types = {}

        if request:
            self._set_request_headers(request)

    def _set_request_headers(self, request):
        accept_header = ""
        self.url = request.path
        if request.headers:
            self.headers = request.headers
            accept_header = request.headers.get("Accept", "")

        self._set_accepted_image_formats_from_header(accept_header)

    def _set_accepted_image_formats_from_header(self, accept_header):
        accepted_media_types = _parse_accept_header(accept_header)
        self._accepted_media_types = accepted_media_types
        self._set_accepted_image_formats(
            (
                _accepts_media_type(accepted_media_types, "image/webp"),
                _accepts_media_type(accepted_media_types, "image/avif"),
                _accepts_media_type(accepted_media_types, "image/heif"),
                _accepts_media_type(accepted_media_types, "image/png"),
                _accepts_media_type(
                    accepted_media_types,
                    "image/jpeg",
                    "image/jpg",
                    allow_any=True,
                ),
            )
        )

    def _set_accepted_image_formats(self, accepted_formats):
        (
            self.accepts_webp,
            self.accepts_avif,
            self.accepts_heif,
            self.accepts_png,
            self.accepts_jpeg,
        ) = accepted_formats

    @staticmethod
    def int_or_0(value):
        return 0 if value is None else int(value)


class ContextImporter:  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    def __init__(self, context, importer):
        self.context = context
        self.importer = importer

        self.engine = None

        if importer.engine:
            self.engine = importer.engine(context)

        self.gif_engine = None

        if importer.gif_engine:
            self.gif_engine = importer.gif_engine(context)

        self.storage = None

        if importer.storage:
            self.storage = importer.storage(context)

        self.result_storage = None

        if importer.result_storage:
            self.result_storage = importer.result_storage(context)

        self.upload_photo_storage = None

        if importer.upload_photo_storage:
            self.upload_photo_storage = importer.upload_photo_storage(context)

        self.loader = importer.loader
        self.detectors = importer.detectors
        self.filters = importer.filters
        self.optimizers = importer.optimizers
        self.url_signer = importer.url_signer

        self.compatibility_legacy_loader = importer.compatibility_legacy_loader

        self.compatibility_legacy_storage = None

        if importer.compatibility_legacy_storage is not None:
            self.compatibility_legacy_storage = (
                importer.compatibility_legacy_storage(context)
            )

        self.compatibility_legacy_result_storage = None

        if importer.compatibility_legacy_result_storage is not None:
            self.compatibility_legacy_result_storage = (
                importer.compatibility_legacy_result_storage(context)
            )

    def cleanup(self):
        if self.engine:
            self.engine.cleanup()
