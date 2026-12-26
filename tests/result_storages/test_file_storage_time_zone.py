# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import os
from datetime import datetime

import pytz
from tornado.testing import gen_test

from tests.base import EAST_OF_UTC, WEST_OF_UTC, local_time_zone
from tests.result_storages.test_file_storage import BaseFileStorageTestCase
from thumbor.context import RequestParameters

STORED_AT = 1700000000
STORED_AT_IN_UTC = datetime(2023, 11, 14, 22, 13, 20, tzinfo=pytz.utc)


class FileStorageTimeZoneTestCase(BaseFileStorageTestCase):
    def get_request(self):  # pylint: disable=arguments-differ
        return RequestParameters(url="/unsafe/10x10/image.jpg")

    async def store_image(self):
        await self.file_storage.put(self.read_image_fixture("image.jpg"))
        path = self.file_storage.normalize_path(self.context.request.url)
        os.utime(path, (STORED_AT, STORED_AT))

    @gen_test
    async def test_last_modified_is_utc_in_any_local_time_zone(self):
        await self.store_image()

        for name in (EAST_OF_UTC, WEST_OF_UTC):
            with self.subTest(time_zone=name), local_time_zone(name):
                result = await self.file_storage.get()

                assert result.last_modified == STORED_AT_IN_UTC

    @gen_test
    async def test_last_updated_is_utc_in_any_local_time_zone(self):
        await self.store_image()

        for name in (EAST_OF_UTC, WEST_OF_UTC):
            with self.subTest(time_zone=name), local_time_zone(name):
                last_updated = self.file_storage.last_updated()

                assert last_updated == STORED_AT_IN_UTC
