# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import tornado.web

from thumbor.ext.filters import _nine_patch
from thumbor.filters import BaseFilter, filter_method
from thumbor.loaders import LoaderResult
from thumbor.utils import logger


class Filter(BaseFilter):
    regex = r"(?:frame\((?P<url>.*?))"
    nine_patch_buffer = None

    async def on_image_ready(self, buffer):
        self.nine_patch_engine.load(buffer, None)
        self.nine_patch_engine.enable_alpha()
        self.engine.enable_alpha()

        (
            nine_patch_mode,
            nine_patch_data,
        ) = self.nine_patch_engine.image_data_as_rgb()
        padding = _nine_patch.get_padding(
            nine_patch_mode,
            nine_patch_data,
            self.nine_patch_engine.size[0],
            self.nine_patch_engine.size[1],
        )

        self.handle_padding(padding)

        mode, data = self.engine.image_data_as_rgb()

        if mode != nine_patch_mode:
            raise RuntimeError(
                f"Image mode mismatch: {mode} != {nine_patch_mode}"
            )

        imgdata = _nine_patch.apply(
            mode,
            data,
            self.engine.size[0],
            self.engine.size[1],
            nine_patch_data,
            self.nine_patch_engine.size[0],
            self.nine_patch_engine.size[1],
        )
        self.engine.set_image_data(imgdata)

    def handle_padding(self, padding):
        """Pads the image with transparent pixels if necessary."""
        left = padding[0]
        top = padding[1]
        right = padding[2]
        bottom = padding[3]

        offset_x = 0
        offset_y = 0
        new_width = self.engine.size[0]
        new_height = self.engine.size[1]

        if left > 0:
            offset_x = left
            new_width += left
        if top > 0:
            offset_y = top
            new_height += top
        if right > 0:
            new_width += right
        if bottom > 0:
            new_height += bottom

        if self.padding_exceeds_limits(new_width, new_height):
            raise tornado.web.HTTPError(
                400, reason="Frame padding exceeds configured image limits"
            )

        new_engine = self.context.modules.engine.__class__(self.context)
        new_engine.image = new_engine.gen_image(
            (new_width, new_height), "#fff"
        )
        new_engine.enable_alpha()
        new_engine.paste(self.engine, (offset_x, offset_y))
        self.engine.image = new_engine.image

    def padding_exceeds_limits(self, new_width, new_height):
        # Only the sides the padding grows are checked: a proportional side
        # or an upscale can already leave thumbor past these limits, and the
        # frame should not start rejecting those images on its own.
        width, height = self.engine.size
        max_width = self.context.config.MAX_WIDTH
        max_height = self.context.config.MAX_HEIGHT
        max_pixels = self.context.config.MAX_PIXELS

        if new_width > width and max_width and new_width > max_width:
            return True
        if new_height > height and max_height and new_height > max_height:
            return True
        grows = (new_width, new_height) != (width, height)
        return bool(
            grows and max_pixels and new_width * new_height > max_pixels
        )

    async def on_fetch_done(self, result):
        if isinstance(result, LoaderResult):
            if not result.successful:
                logger.warning(
                    "bad frame result error=%s metadata=%s",
                    result.error,
                    result.metadata,
                )
                raise tornado.web.HTTPError(400)

            buffer = result.buffer
        else:
            buffer = result

        self.nine_patch_engine.load(buffer, None)
        await self.storage.put(self.url, self.nine_patch_engine.read())
        await self.storage.put_crypto(self.url)
        self.nine_patch_buffer = buffer
        await self.on_image_ready(buffer)

    @filter_method(BaseFilter.String)
    async def frame(self, url):
        self.url = url
        self.nine_patch_engine = self.context.modules.engine.__class__(
            self.context
        )
        self.storage = self.context.modules.storage

        buffer = self.nine_patch_buffer
        if buffer is None:
            buffer = await self.storage.get(self.url)
        if buffer is not None:
            self.nine_patch_buffer = buffer
            await self.on_image_ready(buffer)
            return

        if not self.validate(self.url):
            raise tornado.web.HTTPError(400)

        result = await self.context.modules.loader.load(self.context, self.url)
        await self.on_fetch_done(result)

    def validate(self, url):
        if not hasattr(self.context.modules.loader, "validate"):
            return True

        if not self.context.modules.loader.validate(self.context, url):
            logger.warning('frame source not allowed: "%s"', url)
            return False
        return True
