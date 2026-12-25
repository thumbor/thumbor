# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import json
from io import BytesIO
from itertools import permutations
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageOps
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config
from thumbor.detectors.feature_detector import Detector as FeatureDetector
from thumbor.storages.file_storage import Storage as FileStorage

NEAR, CLOSE = (255, 0, 0), (235, 0, 0)
FLAT, INK = (90, 90, 90), (250, 250, 250)
SQUARE, SQUARES = 5, 4
PATCH = (62, 50)
INKED = SQUARES * SQUARES // 2 * SQUARE * SQUARE
# Each request cuts a strip as wide as the patch and a margin on each side,
# out of the image that starts where its trim says
VIEWS = {
    "30x120/smart": (0, 0),
    "trim/30x110/smart": (30, 10),
    "trim:top-left:50/30x100/smart": (60, 20),
    "trim:top-left:500/30x120/smart": (0, 0),
}
# What a request can give, and the centers of the points that adds
GIVEN = {
    "filters:focal(100x80:110x90):focal(120x30:130x40)": [
        (105, 85),
        (125, 35),
    ],
    "filters:extract_focal()/localhost/unsafe/100x80:110x90": [(105, 85)],
}
NOT_A_TRIM = (
    {},
    {"trim_left": 30},
    {"trim_top": 10},
    {"trim_left": None, "trim_top": 10},
    {"trim_left": 30, "trim_top": "top"},
    {"trim_left": [30], "trim_top": 10},
    {"trim_left": float("inf"), "trim_top": 10},
)


def margins():
    # A trim cuts the outer margin, one with a tolerance the inner one too,
    # and one whose tolerance takes the whole image cuts nothing
    image = Image.new("RGB", (200, 120), NEAR)
    image.paste(CLOSE, (30, 10, 200, 120))
    image.paste(FLAT, (60, 20, 200, 120))
    left, top = PATCH
    for row in range(SQUARES):
        for column in range(row % 2, SQUARES, 2):
            corner = (left + column * SQUARE, top + row * SQUARE)
            image.paste(INK, (*corner, corner[0] + SQUARE, corner[1] + SQUARE))

    return image


def stored_point(x, y, **trim):
    return {
        "x": x,
        "y": y,
        "z": 1,
        "height": 1,
        "width": 1,
        "origin": "alignment",
        **trim,
    }


def is_on_the_patch(point):
    left, top = PATCH
    side = SQUARE * SQUARES

    return (
        left <= point["x"] + point["trim_left"] <= left + side
        and top <= point["y"] + point["trim_top"] <= top + side
    )


class DetectorDataAfterTrimTestCase(TestCase):
    name = "margins.png"

    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        self.storage_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.storage_path)
        self.save(self.loader_path / self.name)
        super().setUp()

    def save(self, path):
        margins().save(path)

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.file_storage",
            FILE_STORAGE_ROOT_PATH=str(self.storage_path),
            RESULT_STORAGE="thumbor.result_storages.no_storage",
            DETECTORS=["thumbor.detectors.feature_detector"],
        )

    def forget(self):
        rmtree(self.storage_path)
        self.storage_path.mkdir()

    async def store(self, points):
        await FileStorage(self.context).put_detector_data(self.name, points)

    async def stored(self):
        return await FileStorage(self.context).get_detector_data(self.name)

    async def inked(self, view):
        response = await self.async_fetch(f"/unsafe/{view}/{self.name}")
        assert response.code == 200, view
        with Image.open(BytesIO(response.body)) as image:
            colors = image.convert("RGB").getcolors()

        return {color: count for count, color in colors}.get(INK, 0)

    async def focal_points(self, view):
        response = await self.async_fetch(f"/unsafe/meta/{view}/{self.name}")
        assert response.code == 200, view
        points = json.loads(response.body)["thumbor"]["focal_points"]

        return [(point["x"], point["y"]) for point in points]

    @gen_test
    async def test_the_patch_is_found_whichever_request_came_first(self):
        for first, second in permutations(VIEWS, 2):
            with self.subTest(first=first, second=second):
                self.forget()

                assert await self.inked(first) == INKED
                assert await self.inked(second) == INKED

    @gen_test
    async def test_points_are_stored_with_the_trim_they_were_found_after(self):
        for view, origin in VIEWS.items():
            with self.subTest(view=view):
                self.forget()
                await self.inked(view)
                points = await self.stored()
                trims = {
                    (point["trim_left"], point["trim_top"]) for point in points
                }

                assert trims == {origin}
                assert all(is_on_the_patch(point) for point in points)

    @gen_test
    async def test_a_stored_point_moves_to_the_image_each_trim_leaves(self):
        for left, top in set(VIEWS.values()):
            await self.store(
                [
                    stored_point(
                        72 - left, 60 - top, trim_left=left, trim_top=top
                    )
                ]
            )
            for view, origin in VIEWS.items():
                with self.subTest(stored_after=(left, top), view=view):
                    expected = (72 - origin[0], 60 - origin[1])

                    assert await self.focal_points(view) == [expected]

    @gen_test
    async def test_a_point_stored_without_a_whole_trim_is_read_as_it_is(self):
        for trim in NOT_A_TRIM:
            await self.store([stored_point(12, 40, **trim)])
            for view in VIEWS:
                with self.subTest(trim=trim, view=view):
                    assert await self.focal_points(view) == [(12, 40)]

    @gen_test
    async def test_points_the_request_gave_are_not_stored(self):
        for view in VIEWS:
            self.forget()
            await self.inked(view)
            found = await self.stored()
            for given in GIVEN:
                with self.subTest(given=given, view=view):
                    self.forget()
                    await self.inked(f"{view}/{given}")

                    assert found
                    assert await self.stored() == found

    @gen_test
    async def test_points_a_request_gave_do_not_reach_another_request(self):
        for given in GIVEN:
            for view in VIEWS:
                self.forget()
                alone = await self.focal_points(view)
                self.forget()
                await self.focal_points(f"{view}/{given}")
                with self.subTest(given=given, view=view):
                    assert await self.focal_points(view) == alone

    @gen_test
    async def test_a_request_counts_the_points_it_gave_once(self):
        for given, centers in GIVEN.items():
            for view in VIEWS:
                self.forget()
                first = await self.focal_points(f"{view}/{given}")
                with self.subTest(given=given, view=view):
                    counts = [first.count(center) for center in centers]

                    assert counts == [1] * len(centers)
                    assert await self.focal_points(f"{view}/{given}") == first

    @gen_test
    async def test_nothing_is_stored_when_only_the_request_gave_points(self):
        # A queued detector answers with no points, and so does a local one
        # that finds nothing
        detect = AsyncMock(return_value=[])
        with patch.object(FeatureDetector, "detect", detect):
            for given, centers in GIVEN.items():
                with self.subTest(given=given):
                    self.forget()
                    calls = detect.await_count
                    points = await self.focal_points(f"30x120/smart/{given}")

                    assert points == centers
                    assert await self.stored() is None

                    await self.focal_points("30x120/smart")

                    assert detect.await_count == calls + 2


class AnimatedDetectorDataAfterTrimTestCase(DetectorDataAfterTrimTestCase):
    name = "margins.gif"

    def save(self, path):
        # Only the first frame has the margins and the patch where the
        # requests look for them
        first, second = (
            frame.quantize(8, dither=Image.Dither.NONE)
            for frame in (margins(), ImageOps.mirror(margins()))
        )
        first.save(path, save_all=True, append_images=[second])
