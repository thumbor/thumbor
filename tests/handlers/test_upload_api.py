# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

# pylint: disable=too-many-lines

import contextlib
import logging
import re
import tempfile
from os.path import exists, join
from pathlib import Path
from shutil import rmtree
from unittest import mock

import pytest
from tornado.httpserver import HTTPServer
from tornado.httputil import (
    HTTPHeaders,
    HTTPServerRequest,
    RequestStartLine,
)
from tornado.testing import gen_test

from tests.base import (
    TestCase,
    assert_exists,
    assert_same_as,
    assert_similar_to,
    skip_unless_jxl,
)
from tests.fixtures.images import (
    TOO_SMALL_IMAGE_PATH,
    VALID_IMAGE_PATH,
    get_abs_path,
    get_image,
    svg_image,
    too_heavy_image,
    too_small_image,
    valid_image,
)
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.handlers import ImageApiHandler
from thumbor.importer import Importer
from thumbor.server import run_server
from thumbor.upload_auth import UnauthorizedUpload

UPLOAD_TOKEN = "first-upload-token-0123456789abcdef"
SECOND_UPLOAD_TOKEN = "second-upload-token-0123456789abcdef"

# The id as it goes in the URL and the storage key it would reach.
OTHER_SHAPE_IDS = (
    ("image.jpg", "image.jpg"),
    ("blacklist.txt", "blacklist.txt"),
    ("a/b", "a/b"),
    ("a%2Fb", "a/b"),
    ("http://example.com/image.jpg", "http://example.com/image.jpg"),
    ("..", ".."),
    ("a%20b", "a b"),
    ("", ""),
)


class UploadTestCase(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root_path = tempfile.mkdtemp()
        cls.base_uri = "/image"

    @classmethod
    def tearDownClass(cls):
        rmtree(cls.root_path)

    @property
    def upload_storage(self):
        return self.context.modules.upload_photo_storage

    def get_path_from_location(self, location):
        return "/".join(location.lstrip("/").rstrip("/").split("/")[1:-1])

    def get_context(self):
        self.default_filename = "image"

        cfg = Config()
        cfg.UPLOAD_ENABLED = True
        cfg.UPLOAD_PHOTO_STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.UPLOAD_DELETE_ALLOWED = False
        cfg.UPLOAD_PUT_ALLOWED = False
        cfg.UPLOAD_DEFAULT_FILENAME = self.default_filename

        importer = Importer(cfg)
        importer.import_modules()

        return Context(None, cfg, importer)


class UploadAPINewFileTestCase(UploadTestCase):
    @gen_test
    async def test_can_post_image_with_content_type(self):
        filename = "new_image_with_a_filename.jpg"
        response = await self.async_post(
            self.base_uri,
            {"Content-Type": "image/jpeg", "Slug": filename},
            valid_image(),
        )

        assert response.code == 201

        assert "Location" in response.headers
        assert re.search(
            self.base_uri + r"/[^\/]{32}/" + filename,
            response.headers["Location"],
        )

        expected_path = self.get_path_from_location(
            response.headers["Location"]
        )
        expected_path = self.upload_storage.path_on_filesystem(expected_path)
        assert_exists(expected_path)
        assert_same_as(expected_path, VALID_IMAGE_PATH)

    @gen_test
    async def test_posting_svg_image_fails(self):
        response = await self.async_post(
            self.base_uri,
            {"Content-Type": "image/svg+xml", "Slug": "picture.svg"},
            svg_image(),
        )

        assert response.code == 415
        assert "Location" not in response.headers

    @gen_test
    async def test_can_post_image_with_query_string(self):
        response = await self.async_post(
            self.base_uri + "?foo=bar",
            {"Content-Type": "image/jpeg", "Slug": "photo.jpg"},
            valid_image(),
        )

        assert response.code == 201
        location = response.headers["Location"]
        assert re.fullmatch(
            self.base_uri + r"/[0-9a-f]{32}/photo\.jpg", location
        )

        response = await self.async_get(location)
        assert response.code == 200
        assert_similar_to(response.body, valid_image())

    @gen_test
    async def test_can_post_image_with_charset(self):
        filename = self.default_filename + ".jpg"
        response = await self.async_post(
            self.base_uri,
            {"Content-Type": "image/jpeg;charset=UTF-8"},
            valid_image(),
        )

        assert response.code == 201

        assert "Location" in response.headers
        assert re.search(
            self.base_uri + r"/[^\/]{32}/" + filename,
            response.headers["Location"],
        )

        expected_path = self.get_path_from_location(
            response.headers["Location"]
        )
        expected_path = self.upload_storage.path_on_filesystem(expected_path)
        assert_exists(expected_path)
        assert_same_as(expected_path, VALID_IMAGE_PATH)

    @gen_test
    async def test_can_post_image_with_unknown_charset(self):
        filename = self.default_filename + ".jpg"
        response = await self.async_post(
            self.base_uri,
            {"Content-Type": "image/thisIsAUnknwonOrBadlyFormedCHarset"},
            valid_image(),
        )

        assert response.code == 201

        assert "Location" in response.headers
        assert re.search(
            self.base_uri + r"/[^\/]{32}/" + filename,
            response.headers["Location"],
        )

        expected_path = self.get_path_from_location(
            response.headers["Location"]
        )
        expected_path = self.upload_storage.path_on_filesystem(expected_path)
        assert_exists(expected_path)
        assert_same_as(expected_path, VALID_IMAGE_PATH)

    @gen_test
    async def test_can_post_image_without_filename(self):
        filename = self.default_filename + ".jpg"
        response = await self.async_post(
            self.base_uri, {"Content-Type": "image/jpeg"}, valid_image()
        )

        assert response.code == 201

        assert "Location" in response.headers
        assert re.search(
            self.base_uri + r"/[^\/]{32}/" + filename,
            response.headers["Location"],
        )

        expected_path = self.get_path_from_location(
            response.headers["Location"]
        )
        expected_path = self.upload_storage.path_on_filesystem(expected_path)
        assert_exists(expected_path)
        assert_same_as(expected_path, VALID_IMAGE_PATH)

    @gen_test
    async def test_can_post_from_html_form(self):
        filename = "crocodile2.jpg"
        image = ("media", filename, valid_image())
        response = await self.async_post_files(
            self.base_uri, {"Slug": b"another_filename.jpg"}, (image,)
        )

        assert response.code == 201

        assert "Location" in response.headers
        assert re.search(
            self.base_uri + r"/[^\/]{32}/" + filename,
            response.headers["Location"],
        )

        expected_path = self.get_path_from_location(
            response.headers["Location"]
        )
        expected_path = self.upload_storage.path_on_filesystem(expected_path)
        assert_exists(expected_path)
        assert_same_as(expected_path, VALID_IMAGE_PATH)

    @gen_test
    async def test_can_post_from_html_form_with_url_encoded_filename(self):
        filenames = (
            ("gru\u0308n.jpg", "gru%CC%88n.jpg"),
            ("grün.jpg", "gr%C3%BCn.jpg"),
            ("猫.jpg", "%E7%8C%AB.jpg"),
            ("photo #1?100%/crop.jpg", "photo%20%231%3F100%25%2Fcrop.jpg"),
            ("photo%20name.jpg", "photo%2520name.jpg"),
        )
        for filename, encoded_filename in filenames:
            with self.subTest(filename=filename):
                response = await self.async_post_files(
                    self.base_uri,
                    files=(("media", filename, valid_image()),),
                )

                assert response.code == 201
                location = response.headers["Location"]
                assert re.fullmatch(
                    self.base_uri
                    + r"/[0-9a-f]{32}/"
                    + re.escape(encoded_filename),
                    location,
                )

                response = await self.async_get(location)
                assert response.code == 200
                assert_similar_to(response.body, valid_image())

    @gen_test
    async def test_can_post_from_html_form_with_unencodable_filename(self):
        # UTF-7 "+2AA-" decodes to the lone surrogate U+D800.
        body = (
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="media"; '
            b"filename*=utf-7''%2B2AA-.jpg\r\n"
            b"Content-Type: image/jpeg\r\n\r\n"
            + valid_image()
            + b"\r\n--boundary--\r\n"
        )
        response = await self.async_fetch(
            self.base_uri,
            method="POST",
            body=body,
            headers={"Content-Type": "multipart/form-data; boundary=boundary"},
        )

        assert response.code == 201
        location = response.headers["Location"]
        assert re.fullmatch(
            self.base_uri + r"/[0-9a-f]{32}/%3F\.jpg", location
        )

        response = await self.async_get(location)
        assert response.code == 200
        assert_similar_to(response.body, valid_image())

    @gen_test
    async def test_can_post_image_with_non_ascii_slug(self):
        slugs = (
            ("gr%C3%BCn.jpg", "gr%C3%BCn.jpg"),
            ("grün.jpg".encode("utf-8").decode("latin1"), "gr%C3%BCn.jpg"),
            ("gr\xfcn.jpg", "gr%EF%BF%BDn.jpg"),
            ("gr%FCn.jpg", "gr%EF%BF%BDn.jpg"),
            ("photo #1?100%.jpg", "photo%20%231%3F100%25.jpg"),
        )
        for slug, encoded_filename in slugs:
            with self.subTest(slug=slug):
                response = await self.async_post(
                    self.base_uri,
                    {"Content-Type": "image/jpeg", "Slug": slug},
                    valid_image(),
                )

                assert response.code == 201
                location = response.headers["Location"]
                assert re.fullmatch(
                    self.base_uri
                    + r"/[0-9a-f]{32}/"
                    + re.escape(encoded_filename),
                    location,
                )

                response = await self.async_get(location)
                assert response.code == 200
                assert_similar_to(response.body, valid_image())

    @gen_test
    async def test_can_post_image_with_dot_segment_slug(self):
        for slug in (".", "..", "%2E%2E"):
            with self.subTest(slug=slug):
                response = await self.async_post(
                    self.base_uri,
                    {"Content-Type": "image/jpeg", "Slug": slug},
                    valid_image(),
                )

                assert response.code == 201
                assert re.fullmatch(
                    self.base_uri
                    + r"/[0-9a-f]{32}/"
                    + re.escape(self.default_filename + ".jpg"),
                    response.headers["Location"],
                )


class UploadAPIUpdateFileTestCase(UploadTestCase):
    def get_context(self):
        self.default_filename = "image"

        cfg = Config()
        cfg.UPLOAD_ENABLED = True
        cfg.UPLOAD_PHOTO_STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.UPLOAD_DELETE_ALLOWED = False
        cfg.UPLOAD_PUT_ALLOWED = True
        cfg.UPLOAD_DEFAULT_FILENAME = self.default_filename

        importer = Importer(cfg)
        importer.import_modules()

        return Context(None, cfg, importer)

    @gen_test
    async def test_can_modify_existing_image(self):
        filename = self.default_filename + ".jpg"
        response = await self.async_post(
            self.base_uri, {"Content-Type": "image/jpeg"}, valid_image()
        )
        location = response.headers["Location"]
        response = await self.async_put(
            location, {"Content-Type": "image/jpeg"}, too_small_image()
        )

        assert response.code == 204

        id_should_exist = (
            re.compile(self.base_uri + r"/([^\/]{32})/" + filename)
            .search(location)
            .group(1)
        )
        expected_path = self.upload_storage.path_on_filesystem(id_should_exist)
        assert_exists(expected_path)
        assert_same_as(expected_path, TOO_SMALL_IMAGE_PATH)

        id_shouldnt_exist = (
            re.compile(self.base_uri + r"/(.*)").search(location).group(1)
        )
        expected_path = self.upload_storage.path_on_filesystem(
            id_shouldnt_exist
        )
        assert not exists(expected_path)


class UploadAPIUpdateSmallIdFileTestCase(UploadTestCase):
    def get_context(self):
        self.default_filename = "image"

        cfg = Config()
        cfg.UPLOAD_ENABLED = True
        cfg.UPLOAD_PHOTO_STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.UPLOAD_DELETE_ALLOWED = False
        cfg.UPLOAD_PUT_ALLOWED = True
        cfg.UPLOAD_DEFAULT_FILENAME = self.default_filename
        cfg.MAX_ID_LENGTH = 36

        importer = Importer(cfg)
        importer.import_modules()

        return Context(None, cfg, importer)

    @gen_test
    async def test_cant_get_truncated_id_when_stored_with_large_id(self):
        image_id = "e5bcf126-791b-4375-9f73-925ab8b9fb5f"
        path = f"/image/{image_id}"

        response = await self.async_put(
            path, {"Content-Type": "image/jpeg"}, valid_image()
        )
        assert response.code == 204

        response = await self.async_get(
            path[: 7 + 32], {"Accept": "image/jpeg"}
        )
        assert response.code == 404

    @gen_test
    async def test_can_get_actual_id_when_stored_with_large_id(self):
        path = "/image/e5bcf126-791b-4375-9f73-925ab8b9fb5g"

        await self.async_put(
            path, {"Content-Type": "image/jpeg"}, valid_image()
        )
        response = await self.async_get(
            path + "123456", {"Accept": "image/jpeg"}
        )

        assert response.code == 200

        assert_similar_to(response.body, valid_image())


class UploadAPIDeleteTestCase(UploadTestCase):
    def get_context(self):
        self.default_filename = "image"

        cfg = Config()
        cfg.UPLOAD_ENABLED = True
        cfg.UPLOAD_PHOTO_STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.UPLOAD_DELETE_ALLOWED = True
        cfg.UPLOAD_PUT_ALLOWED = False
        cfg.UPLOAD_DEFAULT_FILENAME = self.default_filename

        importer = Importer(cfg)
        importer.import_modules()

        return Context(None, cfg, importer)

    @gen_test
    async def test_can_delete_existing_image(self):
        filename = self.default_filename + ".jpg"
        response = await self.async_post(
            self.base_uri, {"Content-Type": "image/jpeg"}, valid_image()
        )
        assert response.code == 201

        location = response.headers["Location"]
        image_id = (
            re.compile(self.base_uri + r"/([^\/]{32})/" + filename)
            .search(location)
            .group(1)
        )
        image_location = self.upload_storage.path_on_filesystem(image_id)
        assert_exists(image_location)

        response = await self.async_delete(location, {})
        assert response.code == 204

        assert not exists(image_location)

    @gen_test
    async def test_deleting_unknown_image_returns_not_found(self):
        uri = self.base_uri + "/an/unknown/image"
        response = await self.async_delete(uri, {})
        assert response.code == 404


class UploadAPIDeleteFromMixedStorageTestCase(UploadAPIDeleteTestCase):
    def get_context(self):
        self.default_filename = "image"

        cfg = Config()
        cfg.UPLOAD_ENABLED = True
        cfg.UPLOAD_PHOTO_STORAGE = "thumbor.storages.file_storage"
        cfg.STORAGE = "thumbor.storages.mixed_storage"
        cfg.MIXED_STORAGE_FILE_STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.UPLOAD_DELETE_ALLOWED = True
        cfg.UPLOAD_PUT_ALLOWED = False
        cfg.UPLOAD_DEFAULT_FILENAME = self.default_filename

        importer = Importer(cfg)
        importer.import_modules()

        return Context(None, cfg, importer)


class UploadAPIRetrieveTestCase(UploadTestCase):
    def get_context(self):
        self.default_filename = "image"

        cfg = Config()
        cfg.UPLOAD_ENABLED = True
        cfg.UPLOAD_PHOTO_STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.UPLOAD_DELETE_ALLOWED = True
        cfg.UPLOAD_PUT_ALLOWED = False
        cfg.UPLOAD_DEFAULT_FILENAME = self.default_filename

        importer = Importer(cfg)
        importer.import_modules()

        return Context(None, cfg, importer)

    @gen_test
    async def test_can_retrieve_existing_image(self):
        response = await self.async_post(
            self.base_uri, {"Content-Type": "image/jpeg"}, valid_image()
        )
        assert response.code == 201

        location = response.headers["Location"]
        response = await self.async_get(location, {"Accept": "image/jpeg"})
        assert response.code == 200
        assert_similar_to(response.body, valid_image())
        assert response.headers["Content-Type"] == "image/jpeg"

    @gen_test
    async def test_retrieving_unknown_image_returns_not_found(self):
        uri = self.base_uri + "/an/unknown/image"
        response = await self.async_get(uri, {"Accept": "image/jpeg"})
        assert response.code == 404


class UploadAPIValidationTestCase(UploadTestCase):
    """
    Validation :
        - Invalid image
        - Size constraints
        - Weight constraints
    """

    def get_context(self):
        self.default_filename = "image"

        cfg = Config()
        cfg.UPLOAD_ENABLED = True
        cfg.UPLOAD_PUT_ALLOWED = True
        cfg.UPLOAD_PHOTO_STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.UPLOAD_DEFAULT_FILENAME = self.default_filename
        cfg.MIN_WIDTH = 40
        cfg.MIN_HEIGHT = 40
        cfg.UPLOAD_MAX_SIZE = 72000

        importer = Importer(cfg)
        importer.import_modules()
        return Context(None, cfg, importer)

    @gen_test
    async def test_posting_invalid_image_fails(self):
        response = await self.async_post(
            self.base_uri, {"Content-Type": "image/jpeg"}, "invalid image"
        )
        assert response.code == 415

    @gen_test
    async def test_posting_jxl_with_an_unreadable_header_fails(self):
        response = await self.async_post(
            self.base_uri, {"Content-Type": "image/jxl"}, b"\xff\x0a"
        )
        assert response.code == 415

    @skip_unless_jxl
    @gen_test
    async def test_posting_truncated_jxl_fails(self):
        response = await self.async_post(
            self.base_uri,
            {"Content-Type": "image/jxl"},
            get_image(get_abs_path("image-truncated.jxl")),
        )
        assert response.code == 415

    @skip_unless_jxl
    @gen_test
    async def test_posting_jxl(self):
        response = await self.async_post(
            self.base_uri,
            {"Content-Type": "image/jxl"},
            get_image(get_abs_path("image.jxl")),
        )
        assert response.code == 201
        assert response.headers["Location"].endswith("/image.jxl")

    @skip_unless_jxl
    @gen_test
    async def test_names_a_jxl_the_host_has_no_mime_type_for(self):
        with mock.patch("mimetypes.guess_extension", return_value=None):
            response = await self.async_post(
                self.base_uri,
                {"Content-Type": "image/jxl"},
                get_image(get_abs_path("image.jxl")),
            )
        assert response.code == 201
        assert response.headers["Location"].endswith("/image.jxl")

    @gen_test
    async def test_names_an_image_after_its_content(self):
        def guess_extension(mime, _strict):
            return {"image/jp2": ".jp2"}.get(mime)

        with mock.patch("mimetypes.guess_extension", guess_extension):
            response = await self.async_post(
                self.base_uri,
                {"Content-Type": "application/x-thumbor-test"},
                get_image(get_abs_path("image.jp2")),
            )
        assert response.code == 201
        assert response.headers["Location"].endswith("/image.jp2")

    @gen_test
    async def test_posting_animated_jxl_fails(self):
        response = await self.async_post(
            self.base_uri,
            {"Content-Type": "image/jxl"},
            get_image(get_abs_path("animated.jxl")),
        )
        assert response.code == 415

    @gen_test
    async def test_posting_what_only_the_plugin_takes_for_jxl_fails(self):
        body = b"ABCD" + get_image(get_abs_path("image-container.jxl"))[4:]
        response = await self.async_post(
            self.base_uri, {"Content-Type": "image/jxl"}, body
        )
        assert response.code == 415

    @gen_test
    async def test_posting_invalid_image_through_html_form_fails(self):
        image = ("media", "crocodile9999.jpg", b"invalid image")
        response = await self.async_post_files(self.base_uri, {}, (image,))
        assert response.code == 415

    @gen_test
    async def test_modifying_existing_image_to_invalid_image(self):
        response = await self.async_post(
            self.base_uri, {"Content-Type": "image/jpeg"}, valid_image()
        )
        assert response.code == 201
        location = response.headers["Location"]

        response = await self.async_put(
            location, {"Content-Type": "image/jpeg"}, "invalid image"
        )
        assert response.code == 415

        expected_path = self.get_path_from_location(location)
        expected_path = self.upload_storage.path_on_filesystem(expected_path)
        assert_exists(expected_path)
        assert_same_as(expected_path, VALID_IMAGE_PATH)

    @gen_test
    async def test_posting_a_too_small_image_fails(self):
        response = await self.async_post(
            self.base_uri, {"Content-Type": "image/jpeg"}, too_small_image()
        )
        assert response.code == 412

    @gen_test
    async def test_posting_a_too_small_image_from_html_form_fails(self):
        image = ("media", "crocodile9999.jpg", too_small_image())
        response = await self.async_post_files(self.base_uri, {}, (image,))
        assert response.code == 412

    @gen_test
    async def test_modifying_existing_image_to_small_image(self):
        response = await self.async_post(
            self.base_uri, {"Content-Type": "image/jpeg"}, valid_image()
        )
        assert response.code == 201

        location = response.headers["Location"]
        response = await self.async_put(
            location, {"Content-Type": "image/jpeg"}, too_small_image()
        )
        assert response.code == 412

        expected_path = self.get_path_from_location(location)
        expected_path = self.upload_storage.path_on_filesystem(expected_path)
        assert_exists(expected_path)
        assert_same_as(expected_path, VALID_IMAGE_PATH)

    @gen_test
    async def test_posting_an_image_too_heavy_fails(self):
        response = await self.async_post(
            self.base_uri, {"Content-Type": "image/jpeg"}, too_heavy_image()
        )
        assert response.code == 412

    @gen_test
    async def test_posting_an_image_too_heavy_through_an_html_form_fails(self):
        image = ("media", "oversized9999.jpg", too_heavy_image())
        response = await self.async_post_files(self.base_uri, {}, (image,))
        assert response.code == 412

    @gen_test
    async def test_modifying_existing_image_to_heavy_image_fails(self):
        response = await self.async_post(
            self.base_uri, {"Content-Type": "image/jpeg"}, valid_image()
        )
        location = response.headers["Location"]

        response = await self.async_put(
            location, {"Content-Type": "image/jpeg"}, too_heavy_image()
        )
        assert response.code == 412

        expected_path = self.get_path_from_location(location)
        expected_path = self.upload_storage.path_on_filesystem(expected_path)
        assert_exists(expected_path)
        assert_same_as(expected_path, VALID_IMAGE_PATH)


class UploadAPIImageIdTestCase(UploadTestCase):
    def get_context(self):
        cfg = Config()
        cfg.UPLOAD_ENABLED = True
        cfg.UPLOAD_PHOTO_STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.UPLOAD_PUT_ALLOWED = True
        cfg.UPLOAD_DELETE_ALLOWED = True

        importer = Importer(cfg)
        importer.import_modules()

        return Context(None, cfg, importer)

    @gen_test
    async def test_accepts_ids_made_of_letters_digits_hyphen_and_underscore(
        self,
    ):
        for image_id in (
            "a" * 32,
            "e5bcf126-791b-4375-9f73-925ab8b9fb",
            "My_Image-1",
        ):
            with self.subTest(image_id=image_id):
                path = f"{self.base_uri}/{image_id}"

                response = await self.async_put(
                    path, {"Content-Type": "image/jpeg"}, valid_image()
                )
                assert response.code == 204

                response = await self.async_get(path, {"Accept": "image/jpeg"})
                assert response.code == 200

                response = await self.async_delete(path, {})
                assert response.code == 204

    async def request_every_method(self, path):
        responses = [
            await self.async_put(
                path, {"Content-Type": "image/jpeg"}, too_small_image()
            ),
            await self.async_get(path, {"Accept": "image/jpeg"}),
            await self.async_fetch(path, method="HEAD"),
            await self.async_delete(path, {}),
        ]
        return [response.code for response in responses]

    @gen_test
    async def test_keys_of_another_shape_are_not_served_changed_or_removed(
        self,
    ):
        storage = self.context.modules.storage

        for image_id, key in OTHER_SHAPE_IDS:
            with self.subTest(image_id=image_id):
                await storage.put(key, valid_image())

                codes = await self.request_every_method(
                    f"{self.base_uri}/{image_id}"
                )

                assert codes == [404] * 4
                assert await storage.get(key) == valid_image()

    @gen_test
    async def test_other_ids_are_not_found_without_touching_the_storage(self):
        # Every request builds its own storage objects, so the spies go on
        # the class, and the accepted id proves that they are reached.
        storage_class = type(self.context.modules.storage)
        with contextlib.ExitStack() as stack:
            spies = [
                stack.enter_context(
                    mock.patch.object(
                        storage_class,
                        name,
                        autospec=True,
                        side_effect=getattr(storage_class, name),
                    )
                )
                for name in ("put", "exists", "get", "remove")
            ]

            codes = await self.request_every_method(
                f"{self.base_uri}/{'a' * 32}"
            )
            assert codes == [204, 200, 200, 204]
            assert all(spy.call_count > 0 for spy in spies)

            for spy in spies:
                spy.reset_mock()
            for image_id, _ in OTHER_SHAPE_IDS:
                with self.subTest(image_id=image_id):
                    codes = await self.request_every_method(
                        f"{self.base_uri}/{image_id}"
                    )

                    assert codes == [404] * 4
                    assert [spy.call_count for spy in spies] == [0] * 4

    @gen_test
    async def test_deleting_an_image_that_does_not_exist_is_not_found(self):
        response = await self.async_delete(f"{self.base_uri}/{'b' * 32}", {})

        assert response.code == 404


class UploadAPIAuthTestCase(UploadTestCase):
    upload_put_allowed = True
    upload_delete_allowed = True
    upload_auth_tokens = (UPLOAD_TOKEN, SECOND_UPLOAD_TOKEN)

    def get_context(self):
        cfg = Config()
        cfg.UPLOAD_ENABLED = True
        cfg.UPLOAD_PHOTO_STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.UPLOAD_PUT_ALLOWED = self.upload_put_allowed
        cfg.UPLOAD_DELETE_ALLOWED = self.upload_delete_allowed
        cfg.UPLOAD_AUTH_REQUIRED = True
        cfg.UPLOAD_AUTH_TOKENS = list(self.upload_auth_tokens)
        cfg.SECURITY_KEY = "upload-auth-test-security-key"

        importer = Importer(cfg)
        importer.import_modules()

        return Context(self.server, cfg, importer)

    def stored_files(self):
        return sorted(
            path for path in Path(self.root_path).rglob("*") if path.is_file()
        )

    async def post_image(self, authorization=None):
        headers = {"Content-Type": "image/jpeg"}
        if authorization is not None:
            headers["Authorization"] = authorization
        return await self.async_post(self.base_uri, headers, valid_image())

    async def post_authorized_image(self):
        response = await self.post_image(f"Bearer {UPLOAD_TOKEN}")
        assert response.code == 201
        return response.headers["Location"]

    def assert_unauthorized(self, response, invalid_token=False):
        assert response.code == 401
        challenge = 'Bearer realm="thumbor-upload"'
        if invalid_token:
            challenge += ', error="invalid_token"'
        assert response.headers["WWW-Authenticate"] == challenge
        assert response.body == b""


class UploadAPIRequiredAuthTestCase(UploadAPIAuthTestCase):
    @gen_test
    async def test_post_without_token_is_unauthorized(self):
        files_before = self.stored_files()

        response = await self.post_image()

        self.assert_unauthorized(response)
        assert self.stored_files() == files_before

    @gen_test
    async def test_form_post_without_token_is_unauthorized(self):
        files_before = self.stored_files()
        image = ("media", "croco.jpg", valid_image())

        response = await self.async_post_files(self.base_uri, {}, (image,))

        self.assert_unauthorized(response)
        assert self.stored_files() == files_before

    @gen_test
    async def test_post_with_wrong_token_is_unauthorized(self):
        files_before = self.stored_files()

        response = await self.post_image("Bearer wrong-upload-token")

        self.assert_unauthorized(response, invalid_token=True)
        assert self.stored_files() == files_before

    @gen_test
    async def test_post_with_another_scheme_is_unauthorized(self):
        for authorization in (f"Basic {UPLOAD_TOKEN}", UPLOAD_TOKEN, "Bearer"):
            with self.subTest(authorization=authorization):
                response = await self.post_image(authorization)

                self.assert_unauthorized(response)

    @gen_test
    async def test_post_with_non_ascii_token_is_unauthorized(self):
        response = await self.post_image("Bearer tok\u00e9n")

        self.assert_unauthorized(response, invalid_token=True)

    @gen_test
    async def test_post_with_security_key_is_unauthorized(self):
        security_key = self.context.config.SECURITY_KEY
        for authorization in (security_key, f"Bearer {security_key}"):
            with self.subTest(authorization=authorization):
                response = await self.post_image(authorization)

                assert response.code == 401

    @gen_test
    async def test_post_with_any_configured_token(self):
        for authorization in (
            f"Bearer {UPLOAD_TOKEN}",
            f"Bearer {SECOND_UPLOAD_TOKEN}",
            f"bearer {UPLOAD_TOKEN}",
        ):
            with self.subTest(authorization=authorization):
                response = await self.post_image(authorization)

                assert response.code == 201
                assert "WWW-Authenticate" not in response.headers

    @gen_test
    async def test_unauthorized_post_does_not_load_the_image(self):
        # Every request builds its own engine, so the spy goes on the class,
        # and the authorized request proves that it is reached.
        engine_class = type(self.context.modules.engine)
        with mock.patch.object(
            engine_class, "load", autospec=True, side_effect=engine_class.load
        ) as load_mock:
            response = await self.post_image("Bearer wrong-upload-token")
            loads_when_unauthorized = load_mock.call_count
            authorized = await self.post_image(f"Bearer {UPLOAD_TOKEN}")

        assert response.code == 401
        assert loads_when_unauthorized == 0
        assert authorized.code == 201
        assert load_mock.call_count == 1

    @gen_test
    async def test_other_errors_are_answered_without_a_challenge(self):
        storage_class = type(self.upload_storage)
        with mock.patch.object(
            storage_class, "put", side_effect=RuntimeError("disk full")
        ):
            response = await self.post_image(f"Bearer {UPLOAD_TOKEN}")

        assert response.code == 500
        assert "WWW-Authenticate" not in response.headers
        assert b"500: Internal Server Error" in response.body

    @gen_test
    async def test_token_is_not_logged(self):
        with self.assertLogs(level=logging.DEBUG) as logs:
            response = await self.post_image("Bearer wrong-upload-token")

        assert response.code == 401
        output = "\n".join(logs.output)
        assert "wrong-upload-token" not in output
        assert UPLOAD_TOKEN not in output

    @gen_test
    async def test_unauthorized_request_is_logged(self):
        with self.assertLogs(level=logging.WARNING) as logs:
            response = await self.post_image("Bearer wrong-upload-token")

        assert response.code == 401
        assert any(
            "Unauthorized POST request to the upload API" in line
            for line in logs.output
        )

    @gen_test
    async def test_authorized_request_logs_the_token_index(self):
        with self.assertLogs("thumbor", level=logging.DEBUG) as logs:
            response = await self.post_image(f"Bearer {SECOND_UPLOAD_TOKEN}")

        assert response.code == 201
        output = "\n".join(logs.output)
        assert (
            "Authorized POST request to the upload API with "
            "UPLOAD_AUTH_TOKENS entry 1"
        ) in output
        assert SECOND_UPLOAD_TOKEN not in output

    def test_prepare_raises_instead_of_finishing(self):
        request = HTTPServerRequest(
            start_line=RequestStartLine("POST", self.base_uri, "HTTP/1.1"),
            headers=HTTPHeaders({"Host": "localhost"}),
            connection=mock.Mock(),
        )
        handler = ImageApiHandler(self._app, request, context=self.context)

        with pytest.raises(UnauthorizedUpload) as error:
            handler.prepare()

        assert error.value.status_code == 401
        assert not handler._finished  # pylint: disable=protected-access

    @gen_test
    async def test_put_requires_a_token(self):
        location = await self.post_authorized_image()
        image_path = self.upload_storage.path_on_filesystem(
            self.get_path_from_location(location)
        )

        for authorization in (None, "Bearer wrong-upload-token"):
            with self.subTest(authorization=authorization):
                headers = {"Content-Type": "image/jpeg"}
                if authorization is not None:
                    headers["Authorization"] = authorization
                response = await self.async_put(
                    location, headers, too_small_image()
                )

                assert response.code == 401
                assert_same_as(image_path, VALID_IMAGE_PATH)

        response = await self.async_put(
            location,
            {
                "Content-Type": "image/jpeg",
                "Authorization": f"Bearer {SECOND_UPLOAD_TOKEN}",
            },
            too_small_image(),
        )

        assert response.code == 204
        assert_same_as(image_path, TOO_SMALL_IMAGE_PATH)

    @gen_test
    async def test_delete_requires_a_token(self):
        location = await self.post_authorized_image()
        image_path = self.upload_storage.path_on_filesystem(
            self.get_path_from_location(location)
        )

        for headers in ({}, {"Authorization": "Bearer wrong-upload-token"}):
            with self.subTest(headers=headers):
                response = await self.async_delete(location, headers)

                assert response.code == 401
                assert_exists(image_path)

        response = await self.async_delete(
            location, {"Authorization": f"Bearer {UPLOAD_TOKEN}"}
        )

        assert response.code == 204
        assert not exists(image_path)

    @gen_test
    async def test_get_and_head_do_not_require_a_token(self):
        location = await self.post_authorized_image()

        response = await self.async_get(location, {"Accept": "image/jpeg"})
        assert response.code == 200
        assert_similar_to(response.body, valid_image())

        response = await self.async_fetch(location, method="HEAD")
        assert response.code == 200


class UploadAPIAuthBeforeMethodChecksTestCase(UploadAPIAuthTestCase):
    upload_put_allowed = False
    upload_delete_allowed = False

    @gen_test
    async def test_put_and_delete_without_token_are_unauthorized(self):
        location = self.base_uri + "/" + "a" * 32

        response = await self.async_put(
            location, {"Content-Type": "image/jpeg"}, valid_image()
        )
        self.assert_unauthorized(response)

        response = await self.async_delete(location, {})
        self.assert_unauthorized(response)

    @gen_test
    async def test_put_and_delete_with_token_are_not_allowed(self):
        location = self.base_uri + "/" + "a" * 32
        authorization = {"Authorization": f"Bearer {UPLOAD_TOKEN}"}

        response = await self.async_put(
            location,
            {"Content-Type": "image/jpeg", **authorization},
            valid_image(),
        )
        assert response.code == 405

        response = await self.async_delete(location, authorization)
        assert response.code == 405


class UploadAPIAuthWithKeyfileTestCase(UploadAPIAuthTestCase):
    def get_server(self):
        keyfile = join(self.root_path, "thumbor.key")
        with open(keyfile, "w", encoding="utf-8") as keyfile_handle:
            keyfile_handle.write("keyfile-security-key")
        return ServerParameters(
            8888, "localhost", "thumbor.conf", keyfile, "info", None
        )

    @gen_test
    async def test_keyfile_security_key_is_not_a_token(self):
        assert self.context.server.security_key == b"keyfile-security-key"

        for authorization in (
            "keyfile-security-key",
            "Bearer keyfile-security-key",
            "MY_SECURE_KEY",
            "Bearer MY_SECURE_KEY",
        ):
            with self.subTest(authorization=authorization):
                response = await self.post_image(authorization)

                assert response.code == 401

        response = await self.post_image(f"Bearer {UPLOAD_TOKEN}")
        assert response.code == 201


class UploadAPIAuthWithoutValidTokensTestCase(UploadAPIAuthTestCase):
    upload_auth_tokens = ("", "tok\u00e9n", "with space")

    @gen_test
    async def test_invalid_configured_tokens_reject_every_request(self):
        files_before = self.stored_files()

        for authorization in (
            None,
            "Bearer ",
            "Bearer tok\u00e9n",
            "Bearer with space",
            "Bearer with",
        ):
            with self.subTest(authorization=authorization):
                response = await self.post_image(authorization)

                assert response.code == 401

        assert self.stored_files() == files_before


class UploadAPIAuthDisabledTestCase(UploadAPIAuthTestCase):
    def get_context(self):
        context = super().get_context()
        context.config.UPLOAD_AUTH_REQUIRED = False
        return context

    @gen_test
    async def test_post_without_token_when_auth_is_disabled(self):
        response = await self.post_image()

        assert response.code == 201
        assert "WWW-Authenticate" not in response.headers


class UploadAPIServerBodyLimitTestCase(UploadTestCase):
    upload_auth_required = True

    def get_server(self):
        return ServerParameters(
            8888, "localhost", "thumbor.conf", None, "info", None
        )

    def get_context(self):
        cfg = Config()
        cfg.UPLOAD_ENABLED = True
        cfg.UPLOAD_PHOTO_STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.UPLOAD_MAX_SIZE = 72000
        cfg.UPLOAD_AUTH_REQUIRED = self.upload_auth_required
        cfg.UPLOAD_AUTH_TOKENS = [UPLOAD_TOKEN]

        importer = Importer(cfg)
        importer.import_modules()

        return Context(self.server, cfg, importer)

    def get_http_server(self):
        # The harness listens on its own socket, so run_server() only has to
        # build the server with the options that thumbor gives it.
        with (
            mock.patch.object(HTTPServer, "bind"),
            mock.patch.object(HTTPServer, "start"),
        ):
            return run_server(self._app, self.context)

    async def post_image(self, body):
        return await self.async_post(
            self.base_uri, {"Content-Type": "image/jpeg"}, body
        )


class UploadAPIServerBodyLimitWithAuthTestCase(
    UploadAPIServerBodyLimitTestCase
):
    @gen_test
    async def test_too_heavy_request_does_not_reach_the_handler(self):
        response = await self.post_image(valid_image())
        assert response.code == 401

        # Tornado answers 400 and closes the connection without reading the
        # body, so the client sees one or the other.
        response = await self.post_image(too_heavy_image())
        assert response.code in (400, 599)


class UploadAPIServerBodyLimitWithoutAuthTestCase(
    UploadAPIServerBodyLimitTestCase
):
    upload_auth_required = False

    @gen_test
    async def test_too_heavy_image_is_answered_by_the_handler(self):
        response = await self.post_image(too_heavy_image())

        assert response.code == 412
