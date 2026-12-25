# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from thumbor.engines.pil import Engine as PilEngine


class Engine:
    """Hands each image to an engine made at load, as thumbor-video-engine does."""

    def __init__(self, context):
        self.context = context
        self.engine = None

    def load(self, buffer, extension):
        self.engine = PilEngine(self.context)
        self.engine.load(buffer, extension)

    def is_multiple(self):
        return False

    def __getattr__(self, name):
        if self.__dict__.get("engine") is None:
            raise AttributeError(name)

        return getattr(self.engine, name)

    def __setattr__(self, name, value):
        if name in ("context", "engine"):
            self.__dict__[name] = value
        else:
            setattr(self.engine, name, value)
