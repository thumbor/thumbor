# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from os.path import dirname, exists, join
from urllib.parse import quote

from thumbor.auto_image_format import get_auto_image_format_cache_key
from thumbor.result_storages import BaseStorage, ResultStorageResult


class Storage(BaseStorage):
    """Keeps each answer in a namespace, as docs/custom_result_storages.md
    asks of a result storage that does not come with thumbor."""

    def path(self):
        namespace = get_auto_image_format_cache_key(
            self.context.config, self.context.request
        )
        root_path = self.context.config.RESULT_STORAGE_FILE_STORAGE_ROOT_PATH

        return join(
            root_path,
            namespace or "default",
            quote(self.context.request.url, safe=""),
        )

    async def put(self, image_bytes):
        path = self.path()
        self.ensure_dir(dirname(path))

        with open(path, "wb") as result:
            result.write(image_bytes)

    async def get(self):
        path = self.path()

        if not exists(path):
            return None

        with open(path, "rb") as result:
            return ResultStorageResult(buffer=result.read(), metadata={})
