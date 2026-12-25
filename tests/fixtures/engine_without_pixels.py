# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from thumbor.engines import BaseEngine
from thumbor.engines.pil import Engine as PilEngine


class Engine(PilEngine):
    """Transforms and writes, and gives no pixels, as an engine that hands
    the image to another program does."""

    def image_data_as_rgb(self, update_image=True):
        return BaseEngine.image_data_as_rgb(self, update_image)

    def set_image_data(self, data):
        return BaseEngine.set_image_data(self, data)
