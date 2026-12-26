# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from thumbor.filters import BaseFilter, filter_method


class Filter(BaseFilter):
    """Grays the first frame it is given and meets an operation the engine
    does not implement at the next one."""

    frames = 0

    @filter_method()
    async def gray_first_frame_only(self):
        self.frames += 1
        if self.frames > 1:
            raise NotImplementedError()
        self.engine.convert_to_grayscale()
