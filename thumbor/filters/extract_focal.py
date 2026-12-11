# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import re
import sys
from urllib.parse import quote, unquote

from libthumbor.url import Url

from thumbor.filters import PHASE_PRE_LOAD, BaseFilter, filter_method
from thumbor.point import FocalPoint

MAX_LEVEL = 10


class Filter(BaseFilter):
    phase = PHASE_PRE_LOAD

    domain_regex = re.compile(r"^(https?://)?[^/]*/")
    # Unlike the URL a request is routed by, the unquoted one can hold line
    # breaks.
    url_regex = re.compile(Url.regex(), re.DOTALL)

    def parse_url(self, url):
        level = 0
        while level < MAX_LEVEL:
            url = self.domain_regex.sub("", url)
            result = self.url_regex.match(url)
            if not result:
                return None

            parts = result.groupdict()
            image = parts.get("image", None)

            if not (
                image
                and (parts.get("hash", None) or parts.get("unsafe", None))
            ):
                return None

            top, right, left, bottom = (
                parts.get("crop_top", None),
                parts.get("crop_right", None),
                parts.get("crop_left", None),
                parts.get("crop_bottom", None),
            )
            if top and right and left and bottom:
                return (image, top, right, left, bottom)

            url = image
            level += 1

        return None

    @filter_method()
    async def extract_focal(self):
        parts = self.parse_url(unquote(self.context.request.image_url))
        if parts:
            image, top, right, left, bottom = parts
            # The inner thumbor would get this image in a request of its own
            # and decode it once more.
            self.context.request.image_url = quote(
                unquote(image).encode("utf-8")
            )
            try:
                top, right, left, bottom = (
                    int(top),
                    int(right),
                    int(left),
                    int(bottom),
                )
            except ValueError:
                # int() refuses numbers of thousands of digits, and no image
                # reaches that far.
                return

            width = right - left
            height = bottom - top
            # thumbor skips a manual crop with no area, so there is no area
            # to focus on. No image reaches past sys.maxsize either, and far
            # larger numbers overflow the floats that weigh focal points.
            if 0 < width and 0 < height and max(right, bottom) <= sys.maxsize:
                self.context.request.focal_points.append(
                    FocalPoint.from_square(
                        left, top, width, height, origin="Original Extraction"
                    )
                )
