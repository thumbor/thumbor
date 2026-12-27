# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import os
import time
from datetime import datetime, timedelta
from os.path import dirname
from unittest import TestCase, mock

import pytz
from tornado.testing import gen_test

from tests.base import EAST_OF_UTC, WEST_OF_UTC, local_time_zone
from tests.fixtures.images import default_image
from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.handlers import BaseHandler
from thumbor.handlers.imaging import ImagingHandler
from thumbor.importer import Importer

# pylint: disable=broad-except,abstract-method,attribute-defined-outside-init,line-too-long,too-many-public-methods
# pylint: disable=too-many-lines

HTTP_DATE = "%a, %d %b %Y %H:%M:%S GMT"
OBSOLETE_HTTP_DATES = {
    "RFC 850": lambda date: date.strftime("%A, %d-%b-%y %H:%M:%S GMT"),
    "asctime": lambda date: time.asctime(date.timetuple()),
}
A_SECOND = timedelta(seconds=1)
HALF_A_SECOND = 5 * 10**8
ANOTHER_IMAGE = default_image() + b"\x00"


class ImageOperationsWithoutEtagsTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.ENABLE_ETAGS = False

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    @gen_test
    async def test_can_get_image_without_etags(self):
        response = await self.async_fetch(
            "/unsafe/image.jpg", headers={"Accept": "image/webp,*/*;q=0.8"}
        )

        assert response.code == 200
        assert "Etag" not in response.headers


class ImageOperationsWithoutCorsHeaderTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.ENABLE_ETAGS = False

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    @gen_test
    async def test_can_get_image_cors_header(self):
        response = await self.async_fetch(
            "/unsafe/image.jpg", headers={"Accept": "image/webp,*/*;q=0.8"}
        )

        assert response.code == 200
        assert "Access-Control-Allow-Origin" not in response.headers


class ImageOperationsWithCorsHeaderTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(
            SECURITY_KEY="ACME-SEC", ACCESS_CONTROL_ALLOW_ORIGIN_HEADER="*"
        )
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.ENABLE_ETAGS = False

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    @gen_test
    async def test_can_get_image_with_cors_header(self):
        response = await self.async_fetch(
            "/unsafe/image.jpg", headers={"Accept": "image/webp,*/*;q=0.8"}
        )

        assert response.code == 200
        assert "Access-Control-Allow-Origin" in response.headers
        assert response.headers["Access-Control-Allow-Origin"] == "*"


class HttpDateTestCase(TestCase):
    def test_date_with_no_zone_is_utc_in_any_local_time_zone(self):
        http_date = BaseHandler._http_date  # pylint: disable=protected-access

        for name in (EAST_OF_UTC, WEST_OF_UTC):
            with self.subTest(time_zone=name), local_time_zone(name):
                date = http_date("Sun Nov  6 08:49:37 1994")

                assert date == datetime(
                    1994, 11, 6, 8, 49, 37, tzinfo=pytz.utc
                )

    def test_date_with_a_zone_is_read_in_that_zone(self):
        http_date = BaseHandler._http_date  # pylint: disable=protected-access

        for zone in ("EST", "-0500"):
            with self.subTest(zone=zone):
                date = http_date(f"Sun, 06 Nov 1994 03:49:37 {zone}")

                assert date == datetime(
                    1994, 11, 6, 8, 49, 37, tzinfo=pytz.utc
                )


class ImageOperationsWithLastModifiedTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path

        cfg.RESULT_STORAGE = "thumbor.result_storages.file_storage"
        cfg.RESULT_STORAGE_EXPIRATION_SECONDS = 60
        cfg.RESULT_STORAGE_FILE_STORAGE_ROOT_PATH = self.root_path

        cfg.SEND_IF_MODIFIED_LAST_MODIFIED_HEADERS = True

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    @property
    def result_storage(self):
        return self.context.modules.result_storage

    def write_image(self):
        expected_path = self.result_storage.normalize_path(
            "/_wIUeSaeHw8dricKG2MGhqu5thk=/smart/image.jpg"
        )

        if not os.path.exists(dirname(expected_path)):
            os.makedirs(dirname(expected_path))

        if not os.path.exists(expected_path):
            with open(expected_path, "wb") as img:
                img.write(default_image())

        return expected_path

    async def fetch_modified_since(self, date, method="GET"):
        return await self.async_fetch(
            "/_wIUeSaeHw8dricKG2MGhqu5thk=/smart/image.jpg",
            method=method,
            headers={"If-Modified-Since": date},
        )

    async def fetch_with_both_validators(self, etag, date):
        return await self.async_fetch(
            "/_wIUeSaeHw8dricKG2MGhqu5thk=/smart/image.jpg",
            headers={"If-None-Match": etag, "If-Modified-Since": date},
        )

    async def fetch_image_stored(self, fraction_of_a_second=0):
        stored_at = int(time.time()) * 10**9 + fraction_of_a_second
        os.utime(self.write_image(), ns=(stored_at, stored_at))

        return await self.async_fetch(
            "/_wIUeSaeHw8dricKG2MGhqu5thk=/smart/image.jpg"
        )

    def store_another_image_half_a_second_later(self):
        path = self.write_image()
        stored_at = os.stat(path).st_mtime_ns + HALF_A_SECOND

        with open(path, "wb") as img:
            img.write(ANOTHER_IMAGE)

        os.utime(path, ns=(stored_at, stored_at))

    async def last_modified_of_image_stored(self, fraction_of_a_second=0):
        response = await self.fetch_image_stored(fraction_of_a_second)

        return datetime.strptime(response.headers["Last-Modified"], HTTP_DATE)

    @gen_test
    async def test_can_get_304_with_the_date_of_last_modified(self):
        last_modified = await self.last_modified_of_image_stored(HALF_A_SECOND)

        response = await self.fetch_modified_since(
            last_modified.strftime(HTTP_DATE)
        )

        assert response.code == 304
        assert response.body == b""

    @gen_test
    async def test_head_gets_304_with_the_date_of_last_modified(self):
        last_modified = await self.last_modified_of_image_stored(HALF_A_SECOND)

        response = await self.fetch_modified_since(
            last_modified.strftime(HTTP_DATE), method="HEAD"
        )

        assert response.code == 304

    @gen_test
    async def test_date_cant_tell_an_image_stored_again_in_its_second(self):
        stored = await self.fetch_image_stored()
        self.store_another_image_half_a_second_later()

        response = await self.fetch_modified_since(
            stored.headers["Last-Modified"]
        )

        assert response.code == 304

    @gen_test
    async def test_etag_tells_an_image_stored_again_in_its_second(self):
        stored = await self.fetch_image_stored()
        self.store_another_image_half_a_second_later()

        response = await self.fetch_with_both_validators(
            stored.headers["Etag"], stored.headers["Last-Modified"]
        )

        assert response.code == 200
        assert response.body == ANOTHER_IMAGE

    @gen_test
    async def test_can_get_image_stored_a_second_after_the_date(self):
        last_modified = await self.last_modified_of_image_stored()

        response = await self.fetch_modified_since(
            (last_modified - A_SECOND).strftime(HTTP_DATE)
        )

        assert response.code == 200
        assert response.body == default_image()

    @gen_test
    async def test_reads_the_obsolete_date_formats(self):
        last_modified = await self.last_modified_of_image_stored()

        for name, obsolete in OBSOLETE_HTTP_DATES.items():
            with self.subTest(date_format=name):
                response = await self.fetch_modified_since(
                    obsolete(last_modified)
                )
                assert response.code == 304

                response = await self.fetch_modified_since(
                    obsolete(last_modified - A_SECOND)
                )
                assert response.code == 200

    @gen_test
    async def test_ignores_if_modified_since_that_is_not_a_date(self):
        self.write_image()

        for date in (
            "",
            "yesterday",
            "Sat, 31 Feb 2026 10:00:00 GMT",
            "Sat, 01 Jan 99999999999 00:00:00 GMT",
        ):
            with self.subTest(date=date):
                response = await self.fetch_modified_since(date)

                assert response.code == 200
                assert response.body == default_image()
                assert "Last-Modified" in response.headers

    @gen_test
    async def test_matching_if_none_match_is_answered_before_the_date(self):
        stored = await self.fetch_image_stored(HALF_A_SECOND)

        response = await self.fetch_with_both_validators(
            stored.headers["Etag"], stored.headers["Last-Modified"]
        )

        assert response.code == 304
        assert response.headers["Etag"] == stored.headers["Etag"]
        assert "Cache-Control" in response.headers

    @gen_test
    async def test_other_if_none_match_gets_the_image_whatever_the_date(self):
        stored = await self.fetch_image_stored(HALF_A_SECOND)

        response = await self.fetch_with_both_validators(
            '"another"', stored.headers["Last-Modified"]
        )

        assert response.code == 200
        assert response.body == default_image()

    @gen_test
    async def test_date_is_compared_beside_an_empty_if_none_match(self):
        stored = await self.fetch_image_stored(HALF_A_SECOND)

        response = await self.fetch_with_both_validators(
            "", stored.headers["Last-Modified"]
        )

        assert response.code == 304

    @gen_test
    async def test_date_is_compared_beside_if_none_match_with_etags_off(self):
        self.context.config.ENABLE_ETAGS = False
        stored = await self.fetch_image_stored(HALF_A_SECOND)

        response = await self.fetch_with_both_validators(
            '"another"', stored.headers["Last-Modified"]
        )

        assert "Etag" not in stored.headers
        assert response.code == 304

    @gen_test
    async def test_can_get_304_with_last_modified(self):
        self.write_image()
        response = await self.async_fetch(
            "/_wIUeSaeHw8dricKG2MGhqu5thk=/smart/image.jpg",
            headers={
                "Accept": "image/webp,*/*;q=0.8",
                "If-Modified-Since": (datetime.utcnow() + timedelta(seconds=1))
                .replace(tzinfo=pytz.utc)
                .strftime("%a, %d %b %Y %H:%M:%S GMT"),  # NOW +1 sec UTC
            },
        )

        assert response.code == 304

    @gen_test
    async def test_304_with_last_modified_is_the_whole_answer(self):
        self.write_image()

        with self.assertNoLogs("thumbor", "ERROR"):
            response = await self.async_fetch(
                "/_wIUeSaeHw8dricKG2MGhqu5thk=/smart/image.jpg",
                headers={
                    "If-Modified-Since": (
                        datetime.utcnow() + timedelta(days=1)
                    )
                    .replace(tzinfo=pytz.utc)
                    .strftime("%a, %d %b %Y %H:%M:%S GMT"),
                },
            )

        assert response.code == 304
        assert response.body == b""

    @gen_test
    async def test_can_get_image_with_last_modified(self):
        self.write_image()
        response = await self.async_fetch(
            "/_wIUeSaeHw8dricKG2MGhqu5thk=/smart/image.jpg",
            headers={
                "Accept": "image/webp,*/*;q=0.8",
                "If-Modified-Since": (datetime.utcnow() - timedelta(days=365))
                .replace(tzinfo=pytz.utc)
                .strftime("%a, %d %b %Y %H:%M:%S GMT"),  # Last Year
            },
        )

        assert response.code == 200
        assert "Last-Modified" in response.headers
        assert response.body == default_image()


class NotModifiedHeadersTestCase(BaseImagingTestCase):
    enable_etags = True

    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.RESULT_STORAGE = "thumbor.result_storages.file_storage"
        cfg.RESULT_STORAGE_FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.RESULT_STORAGE_STORES_UNSAFE = True
        cfg.SEND_IF_MODIFIED_LAST_MODIFIED_HEADERS = True
        cfg.ENABLE_ETAGS = self.enable_etags
        cfg.ACCESS_CONTROL_ALLOW_ORIGIN_HEADER = "*"
        cfg.AUTO_WEBP = True

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    async def fetch_stored_and_not_modified(self):
        await self.async_fetch("/unsafe/image.jpg")
        stored = await self.async_fetch("/unsafe/image.jpg")
        not_modified = await self.async_fetch(
            "/unsafe/image.jpg",
            headers={"If-Modified-Since": stored.headers["Last-Modified"]},
        )
        assert stored.code == 200
        assert not_modified.code == 304
        assert not_modified.body == b""

        return stored.headers, not_modified.headers

    @gen_test
    async def test_304_by_date_carries_the_headers_of_the_image(self):
        stored, not_modified = await self.fetch_stored_and_not_modified()

        for name in (
            "Access-Control-Allow-Origin",
            "Cache-Control",
            "Last-Modified",
            "Server",
            "Vary",
        ):
            with self.subTest(header=name):
                assert not_modified[name] == stored[name]

        assert "Expires" in not_modified
        assert not_modified.get("Etag") == stored.get("Etag")
        assert ("Etag" in not_modified) is self.enable_etags

    @gen_test
    async def test_304_by_date_does_not_describe_a_body(self):
        _, not_modified = await self.fetch_stored_and_not_modified()

        assert "Content-Type" not in not_modified
        assert "Content-Length" not in not_modified

    @gen_test
    async def test_304_by_date_from_handlers_that_override_methods(self):
        # pylint: disable=protected-access
        write_results = ImagingHandler._write_results_to_client
        finish_request = ImagingHandler.finish_request

        async def write_two_arguments(handler, results, content_type):
            await write_results(handler, results, content_type)

        async def finish_when_modified(handler, result_from_storage=None):
            if result_from_storage is None:
                await finish_request(handler)
            elif not await handler._process_result_from_storage(
                result_from_storage
            ):
                await finish_request(handler, result_from_storage)

        for name, override in (
            ("_write_results_to_client", write_two_arguments),
            ("finish_request", finish_when_modified),
        ):
            with (
                self.subTest(method=name),
                mock.patch.object(ImagingHandler, name, override),
            ):
                stored, not_modified = (
                    await self.fetch_stored_and_not_modified()
                )

                assert not_modified["Cache-Control"] == stored["Cache-Control"]

    @gen_test
    async def test_304_by_date_keeps_the_etag_a_handler_sets(self):
        prepare = ImagingHandler.prepare

        def prepare_with_etag(handler):
            prepare(handler)
            handler.set_header("Etag", '"custom"')

        with mock.patch.object(ImagingHandler, "prepare", prepare_with_etag):
            stored, not_modified = await self.fetch_stored_and_not_modified()

        assert stored["Etag"] == '"custom"'
        assert not_modified["Etag"] == '"custom"'


class NotModifiedHeadersWithoutEtagsTestCase(NotModifiedHeadersTestCase):
    enable_etags = False
