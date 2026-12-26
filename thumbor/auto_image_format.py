# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from collections import namedtuple
from contextlib import suppress

from thumbor.utils import logger

DEFAULT_AUTO_IMAGE_FORMAT_PREFERENCE = ("webp", "avif", "jpg", "heif", "png")
VALID_AUTO_IMAGE_FORMATS = frozenset(DEFAULT_AUTO_IMAGE_FORMAT_PREFERENCE)
AUTO_IMAGE_FORMAT_CACHE_KEY_PREFIX = "auto_format_v1"

AUTO_IMAGE_FORMAT_CONFIG_FLAGS = {
    "webp": "AUTO_WEBP",
    "avif": "AUTO_AVIF",
    "jpg": "AUTO_JPG",
    "heif": "AUTO_HEIF",
    "png": "AUTO_PNG",
}

AUTO_IMAGE_FORMAT_ACCEPT_ATTRS = {
    "webp": "accepts_webp",
    "avif": "accepts_avif",
    "jpg": "accepts_jpeg",
    "heif": "accepts_heif",
    "png": "accepts_png",
}


def _get_raw_auto_image_format_preference(config):
    return tuple(getattr(config, "AUTO_IMAGE_FORMAT_PREFERENCE", ()) or ())


def get_normalized_auto_image_format_preference(config):
    raw_preference = _get_raw_auto_image_format_preference(config)
    cached_preference = getattr(
        config,
        "_AUTO_IMAGE_FORMAT_PREFERENCE_CACHE",
        None,
    )

    if cached_preference is None or cached_preference[0] != raw_preference:
        normalized_preference = []
        invalid_formats = []
        seen_formats = set()

        for image_format in raw_preference:
            if not isinstance(image_format, str):
                invalid_formats.append(image_format)
                continue

            normalized_format = image_format.strip().lower()

            if normalized_format not in VALID_AUTO_IMAGE_FORMATS:
                invalid_formats.append(image_format)
                continue

            if normalized_format in seen_formats:
                continue

            seen_formats.add(normalized_format)
            normalized_preference.append(normalized_format)

        if invalid_formats:
            logger.warning(
                "Ignoring invalid AUTO_IMAGE_FORMAT_PREFERENCE values: %r. "
                "Valid formats are: %s.",
                invalid_formats,
                ", ".join(DEFAULT_AUTO_IMAGE_FORMAT_PREFERENCE),
            )

        cached_preference = (
            raw_preference,
            tuple(normalized_preference),
        )
        setattr(
            config,
            "_AUTO_IMAGE_FORMAT_PREFERENCE_CACHE",
            cached_preference,
        )

    return cached_preference[1]


def is_auto_image_format_enabled(config, image_format):
    enabled = getattr(
        config, AUTO_IMAGE_FORMAT_CONFIG_FLAGS[image_format], False
    )

    if image_format == "avif":
        # AUTO_AVIF has always asked for the boolean, so the string that an
        # environment variable brings leaves it off, "True" included
        return enabled is True

    return bool(enabled)


class AutoImageFormats(
    namedtuple(
        "AutoImageFormats",
        (
            "preference",
            "active_formats",
            "png_to_jpg",
            "cache_isolation",
            "flags",
        ),
    )
):
    """What the configuration asks of the automatic format negotiation.

    ``flags`` are the formats whose own option is on, with or without a
    preference, and ``active_formats`` the ones the negotiation can pick.
    """

    __slots__ = ()

    def cache_key(self, request):
        if not self.active_formats and not self.cache_isolation:
            return None

        accepted_formats = []

        for image_format in self.active_formats:
            accept_attr = AUTO_IMAGE_FORMAT_ACCEPT_ATTRS[image_format]

            if getattr(request, accept_attr, False):
                accepted_formats.append(image_format)

        if self.cache_isolation:
            policy = "preference" if self.preference else "flags"
            fallback = "png_to_jpg" if self.png_to_jpg else "preserve"
            variant = "-".join(accepted_formats) or "default"
            return (
                f"{AUTO_IMAGE_FORMAT_CACHE_KEY_PREFIX}_{policy}_"
                f"{fallback}_{variant}"
            )

        if not accepted_formats:
            return None

        return "auto_" + "-".join(accepted_formats)


def read_auto_image_formats(config):
    """Read each option of the negotiation from the configuration once."""
    preference = get_normalized_auto_image_format_preference(config)
    png_to_jpg = getattr(config, "AUTO_PNG_TO_JPG", False)
    flags = tuple(
        image_format
        for image_format in DEFAULT_AUTO_IMAGE_FORMAT_PREFERENCE
        if is_auto_image_format_enabled(config, image_format)
    )

    if preference:
        return AutoImageFormats(
            preference, preference, png_to_jpg, True, flags
        )

    cache_isolation = png_to_jpg or any(
        image_format != "webp" for image_format in flags
    )

    return AutoImageFormats((), flags, png_to_jpg, cache_isolation, flags)


def find_auto_image_formats(holder, config):
    """Return what a context or its request read from a configuration.

    Nothing when it read none, or read another configuration.
    """
    read = getattr(holder, "_auto_image_formats", None)

    if not isinstance(read, tuple) or len(read) != 2:
        return None

    source, formats = read

    return formats if source is config else None


def get_auto_image_formats(context):
    """Return what the configuration of a context asks of the negotiation.

    A context lives for one request, and the options are read once for it:
    a request asks this many times, and no option is free to read. The next
    request has its own context, so it sees a configuration that changed.
    The request carries the value too, for what is handed a request and no
    context, beside the configuration it was read from: the same request
    object may meet another configuration.
    """
    config = context.config
    formats = find_auto_image_formats(context, config)

    if formats is None:
        formats = read_auto_image_formats(config)

        for holder in (context, getattr(context, "request", None)):
            # An object that takes no new attribute, a missing request
            # included, only loses the single read
            with suppress(AttributeError):
                setattr(holder, "_auto_image_formats", (config, formats))

    return formats


def get_auto_image_format_cache_key(config, request):
    """Return the cache variant for an auto-format request.

    Result storage implementations can use this helper to keep responses for
    different ``Accept`` capabilities in separate cache namespaces. For a
    request thumbor is answering, with the configuration of its context, it
    goes by the options that request read, which are the ones the format of
    the answer was picked by.
    """
    formats = find_auto_image_formats(request, config)

    if formats is None:
        formats = read_auto_image_formats(config)

    return formats.cache_key(request)


def get_legacy_auto_image_format_cache_key(config, request):
    """Return the cache variant used by the legacy ``v2`` file layout."""
    formats = find_auto_image_formats(request, config)

    if formats is None:
        enabled = getattr(config, "AUTO_WEBP", False)
    else:
        enabled = "webp" in formats.flags

    if enabled and getattr(request, "accepts_webp", False):
        return "auto_webp"

    return None
