# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import tornado.web

from thumbor.filters import BaseFilter, filter_method
from thumbor.utils import logger

ALLOWED_FORMATS = [
    "png",
    "jpeg",
    "jpg",
    "gif",
    "webp",
    "avif",
    "heic",
    "heif",
    "jxl",
]
FORMAT_ALIASES = {"jpeg": "jpg", "tiff": "tif", "heif": "heic"}


def normalize_format(image_format):
    image_format = image_format.lower().lstrip(".")
    return FORMAT_ALIASES.get(image_format, image_format)


def get_allowed_conversions(conversions, source_extension):
    if not source_extension:
        return None

    source = normalize_format(source_extension)
    for configured_source, targets in conversions.items():
        if normalize_format(configured_source) == source:
            return {normalize_format(target) for target in targets}

    return None


class Filter(BaseFilter):
    @filter_method(BaseFilter.String)
    async def format(self, file_format):
        if self.is_gif_for_gifv():
            logger.debug("Format left to gifv(): %s", file_format.lower())
            return

        self.validate_conversion(file_format)

        if file_format.lower() not in ALLOWED_FORMATS:
            logger.debug("Format not allowed: %s", file_format.lower())
            self.context.request.format = None
        elif (
            file_format.lower() in ("jpeg", "jpg", "jxl")
            and self.is_source_an_animated_gif()
        ):
            logger.debug(
                "Format cannot hold multiple frames: %s", file_format.lower()
            )
            self.context.request.format = None
        else:
            logger.debug("Format specified: %s", file_format.lower())
            self.context.request.format = file_format.lower()

    def is_source_an_animated_gif(self):
        engine = self.context.request.engine

        # An engine that hands its image to another one can answer False to
        # is_multiple() while the other one holds the frames
        return engine.extension == ".gif" and (
            engine.is_multiple()
            or getattr(engine, "multiple_engine", None) is not None
        )

    def validate_conversion(self, file_format):
        conversions = self.context.config.FORMAT_FILTER_ALLOWED_CONVERSIONS
        if not conversions:
            return

        source_extension = getattr(self.context.request, "extension", None)
        allowed = get_allowed_conversions(conversions, source_extension)
        if allowed is None:
            return

        requested = file_format.lower()
        if (
            requested in ALLOWED_FORMATS
            and normalize_format(requested) in allowed
        ):
            return

        raise tornado.web.HTTPError(
            400,
            "Conversion from %s to %r is not allowed by "
            "FORMAT_FILTER_ALLOWED_CONVERSIONS",
            source_extension,
            file_format,
        )

    def is_gif_for_gifv(self):
        # The gifv optimizer only makes its video from the bytes of a GIF,
        # and up to 7.8.0 format() left them as they were. The optimizer
        # looks for "gifv" anywhere in the filters, but in the argument of
        # another filter it asks for no video
        request = self.context.request

        return getattr(request, "extension", None) == ".gif" and any(
            entry.startswith("gifv(")
            for entry in (request.filters or "").split("):")
        )
