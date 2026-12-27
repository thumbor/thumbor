# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import os
import time
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from unittest import mock

from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config
from thumbor.context import RequestParameters
from thumbor.result_storages.file_storage import Storage as FileResultStorage
from thumbor.storages.file_storage import Storage as FileStorage

HOUR = 3600
HALF_A_YEAR = 180
CLOCK_CHANGES = {
    "forward": "STD0DST-1,{half_an_hour_ago},{half_a_year_away}",
    "back": "STD0DST-1,{half_a_year_away},{half_an_hour_ago_in_dst}",
}


def yearly(moment, days=0, hours=0):
    # The date of a POSIX time zone rule: the day of the year from 0, then
    # the local time, where 24 hours and more stay on that day
    local = time.gmtime(moment)
    day = (local.tm_yday - 1 + days) % 366

    return f"{day}/{local.tm_hour + hours}:{time.strftime('%M:%S', local)}"


@contextmanager
def clock_changed_half_an_hour_ago(direction):
    change = time.time() - HOUR / 2
    zone = CLOCK_CHANGES[direction].format(
        half_an_hour_ago=yearly(change),
        half_an_hour_ago_in_dst=yearly(change, hours=1),
        half_a_year_away=yearly(change, HALF_A_YEAR),
    )

    try:
        with mock.patch.dict(os.environ, {"TZ": zone}):
            time.tzset()
            offsets = [
                time.localtime(change + seconds).tm_gmtoff
                for seconds in (-60, 60)
            ]
            assert offsets == (
                [0, HOUR] if direction == "forward" else [HOUR, 0]
            )
            yield
    finally:
        time.tzset()


class ExpirationAcrossAClockChangeTestCase(TestCase):
    def get_config(self):
        directory = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)

        return Config(
            FILE_STORAGE_ROOT_PATH=f"{directory.name}/storage",
            STORAGE_EXPIRATION_SECONDS=2 * HOUR,
            RESULT_STORAGE_FILE_STORAGE_ROOT_PATH=f"{directory.name}/results",
            RESULT_STORAGE_EXPIRATION_SECONDS=2 * HOUR,
        )

    async def stored_images(self, hours_ago):
        storage = FileStorage(self.context)
        await storage.put("image.jpg", b"original")
        self.context.request = RequestParameters(url="/unsafe/10x10/image.jpg")
        result_storage = FileResultStorage(self.context)
        await result_storage.put(b"result")
        stored_at = time.time() - hours_ago * HOUR

        for path in (
            storage.path_on_filesystem("image.jpg"),
            result_storage.normalize_path(self.context.request.url),
        ):
            os.utime(path, (stored_at, stored_at))

        result = await result_storage.get()

        return await storage.get("image.jpg"), result and result.buffer

    @gen_test
    async def test_images_are_kept_until_they_expire(self):
        for direction in CLOCK_CHANGES:
            with (
                self.subTest(direction=direction),
                clock_changed_half_an_hour_ago(direction),
            ):
                images = await self.stored_images(hours_ago=1.5)

                assert images == (b"original", b"result")

    @gen_test
    async def test_images_are_not_kept_longer(self):
        for direction in CLOCK_CHANGES:
            with (
                self.subTest(direction=direction),
                clock_changed_half_an_hour_ago(direction),
            ):
                images = await self.stored_images(hours_ago=2.5)

                assert images == (None, None)
