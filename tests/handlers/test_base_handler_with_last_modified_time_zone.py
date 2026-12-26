# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import os
import time
from email.utils import formatdate

from tornado.testing import gen_test

from tests.base import EAST_OF_UTC, WEST_OF_UTC, local_time_zone
from tests.fixtures.images import default_image
from tests.handlers import test_base_handler_with_http_headers as http_headers
from tests.handlers.test_base_handler import BaseImagingTestCase

IMAGE_URL = "/_wIUeSaeHw8dricKG2MGhqu5thk=/smart/image.jpg"


class LastModifiedTimeZoneTestCase(BaseImagingTestCase):
    get_context = (
        http_headers.ImageOperationsWithLastModifiedTestCase.get_context
    )

    def store_image(self):
        path = self.context.modules.result_storage.normalize_path(IMAGE_URL)
        os.makedirs(os.path.dirname(path))
        with open(path, "wb") as image:
            image.write(default_image())

        stored_at = int(time.time())
        os.utime(path, (stored_at, stored_at))

        return stored_at

    async def fetch_modified_since(self, name, timestamp):
        with local_time_zone(name):
            return await self.async_fetch(
                IMAGE_URL,
                headers={
                    "If-Modified-Since": formatdate(timestamp, usegmt=True)
                },
            )

    @gen_test
    async def test_last_modified_header_is_utc_in_any_local_time_zone(self):
        stored_at = self.store_image()

        for name in (EAST_OF_UTC, WEST_OF_UTC):
            with self.subTest(time_zone=name), local_time_zone(name):
                response = await self.async_fetch(IMAGE_URL)

                assert response.headers["Last-Modified"] == formatdate(
                    stored_at, usegmt=True
                )

    @gen_test
    async def test_304_to_a_later_date_east_of_utc(self):
        stored_at = self.store_image()

        response = await self.fetch_modified_since(EAST_OF_UTC, stored_at + 1)

        assert response.code == 304

    @gen_test
    async def test_image_modified_after_the_date_is_sent_west_of_utc(self):
        stored_at = self.store_image()

        response = await self.fetch_modified_since(
            WEST_OF_UTC, stored_at - 3600
        )

        assert response.code == 200
        assert response.body == default_image()
