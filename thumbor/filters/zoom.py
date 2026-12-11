# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from thumbor.filters import PHASE_PRE_LOAD, BaseFilter, filter_method


class Filter(BaseFilter):
    phase = PHASE_PRE_LOAD

    Amount = {"regex": r"\d+(?:\.\d*)?|\.\d+", "parse": float}

    @filter_method(Amount)
    async def zoom(self, amount):
        self.context.request.zoom = min(amount, 1.0)
