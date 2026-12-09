# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import json
from io import BytesIO
from pathlib import Path
from shutil import copyfile, rmtree
from tempfile import mkdtemp
from unittest import mock

from PIL import Image
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config
from thumbor.detectors.face_detector import Detector as FaceDetector

RED = (255, 0, 0)
SQUARE = "filters:focal(400x100:500x200)"
PORTRAIT = (
    Path(__file__).parent.parent
    / "fixtures"
    / "images"
    / "Giunchedi%2C_Filippo_January_2015_01.jpg"
)


class ZoomFilterTestCase(TestCase):
    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        image = Image.new("RGB", (600, 400), "white")
        image.paste(RED, (400, 100, 500, 200))
        image.save(self.loader_path / "square.png")
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
        )

    async def get_operations(self, options):
        response = await self.async_fetch(
            f"/unsafe/meta/100x100/{options}/square.png"
        )
        assert response.code == 200
        return json.loads(response.body)["thumbor"]["operations"]

    @gen_test
    async def test_zoom_crops_around_the_focal_point(self):
        for zoom, crop in [
            ("", (200, 0, 600, 400)),
            (":zoom(0)", (200, 0, 600, 400)),
            (":zoom(0.5)", (325, 25, 575, 275)),
            (":zoom(1)", (400, 100, 500, 200)),
        ]:
            with self.subTest(zoom=zoom):
                operations = await self.get_operations(SQUARE + zoom)

                left, top, right, bottom = crop
                assert operations[0] == {
                    "type": "crop",
                    "left": left,
                    "top": top,
                    "right": right,
                    "bottom": bottom,
                }
                crops = [op for op in operations if op["type"] == "crop"]
                assert len(crops) == 1

    @gen_test
    async def test_full_zoom_returns_only_the_focal_area(self):
        response = await self.async_fetch(
            f"/unsafe/100x100/{SQUARE}:zoom(1)/square.png"
        )

        assert response.code == 200
        image = Image.open(BytesIO(response.body)).convert("RGB")
        assert image.size == (100, 100)
        assert image.getcolors() == [(100 * 100, RED)]

    @gen_test
    async def test_zoom_without_focal_points_keeps_the_centered_crop(self):
        operations = await self.get_operations("filters:zoom(1)")

        assert operations[0]["left"] == 100
        assert operations[0]["right"] == 500


class SmartZoomTestCase(TestCase):
    def setUp(self):
        self.root_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.root_path)
        (self.root_path / "images").mkdir()
        copyfile(PORTRAIT, self.root_path / "images" / "portrait.jpg")
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.root_path / "images"),
            STORAGE="thumbor.storages.file_storage",
            FILE_STORAGE_ROOT_PATH=str(self.root_path / "storage"),
            RESULT_STORAGE="thumbor.result_storages.no_storage",
            DETECTORS=["thumbor.detectors.face_detector"],
        )

    async def get_meta(self):
        response = await self.async_fetch(
            "/unsafe/meta/100x100/smart/filters:zoom(1)/portrait.jpg"
        )
        assert response.code == 200
        return json.loads(response.body)["thumbor"]

    @gen_test
    async def test_zoom_frames_the_detected_face_and_the_stored_one(self):
        detected = await self.get_meta()
        with mock.patch.object(
            FaceDetector, "detect", side_effect=AssertionError("detected")
        ):
            stored = await self.get_meta()

        face = detected["focal_points"][0]
        assert face["width"] == face["height"] >= 100
        left = face["x"] - face["width"] // 2
        top = face["y"] - face["height"] // 2
        assert detected["operations"][0] == {
            "type": "crop",
            "left": left,
            "top": top,
            "right": left + face["width"],
            "bottom": top + face["height"],
        }
        assert stored["operations"] == detected["operations"]
