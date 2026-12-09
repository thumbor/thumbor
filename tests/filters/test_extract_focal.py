# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from urllib.parse import quote

from tornado.testing import gen_test

from tests.base import FilterTestCase

ORIGINAL = "https://github.com/thumbor/thumbor/raw/master/example.jpg"


class ExtractFocalFilterTestCase(FilterTestCase):
    async def extract_focal(self, image):
        fltr = self.get_filter(
            "thumbor.filters.extract_focal", "extract_focal()"
        )
        self.context.request.image_url = quote(image.encode("utf-8"))
        await fltr.run()
        points = [
            point.to_dict() for point in self.context.request.focal_points
        ]
        return self.context.request.image_url, points

    @gen_test
    async def test_extracts_the_manual_crop_of_the_quoted_url(self):
        for image in (
            f"localhost:8888/unsafe/240x220:480x260/{ORIGINAL}",
            f"https://localhost:8888/unsafe/240x220:480x260/{ORIGINAL}",
            f"localhost:8888/unsafe/fit-in/localhost:8888/unsafe/"
            f"240x220:480x260/{ORIGINAL}",
            f"localhost:8888/unsafe/240x220:480x260/{quote(ORIGINAL, safe='')}",
        ):
            with self.subTest(image=image):
                image_url, points = await self.extract_focal(image)

                assert image_url == quote(ORIGINAL.encode("utf-8"))
                assert points == [
                    {
                        "x": 360,
                        "y": 240,
                        "z": 240 * 40,
                        "height": 40,
                        "width": 240,
                        "origin": "Original Extraction",
                    }
                ]

    @gen_test
    async def test_keeps_an_image_without_a_manual_crop(self):
        for image in (
            ORIGINAL,
            f"localhost:8888/unsafe/300x200/{ORIGINAL}",
        ):
            with self.subTest(image=image):
                image_url, points = await self.extract_focal(image)

                assert image_url == quote(image.encode("utf-8"))
                assert not points

    @gen_test
    async def test_adds_no_focal_point_for_a_crop_with_no_area(self):
        for crop in ("480x260:240x220", "240x220:240x260", "240x220:480x220"):
            with self.subTest(crop=crop):
                image_url, points = await self.extract_focal(
                    f"localhost:8888/unsafe/{crop}/{ORIGINAL}"
                )

                assert image_url == quote(ORIGINAL.encode("utf-8"))
                assert not points

    @gen_test
    async def test_adds_no_focal_point_for_a_crop_past_any_image(self):
        for digits in (400, 5000):
            huge = "9" * digits
            for crop in (
                f"0x0:{huge}x100",
                f"0x0:100x{huge}",
                f"{huge}x0:100x100",
                f"0x{huge}:100x100",
            ):
                with self.subTest(digits=digits, crop=crop[:12]):
                    image_url, points = await self.extract_focal(
                        f"localhost:8888/unsafe/{crop}/{ORIGINAL}"
                    )

                    assert image_url == quote(ORIGINAL.encode("utf-8"))
                    assert not points

    @gen_test
    async def test_matches_a_url_with_a_line_break(self):
        original = f"{ORIGINAL}\njunk"
        for image in (
            f"localhost:8888/unsafe/240x220:480x260/{original}",
            f"local\nhost:8888/unsafe/240x220:480x260/{original}",
        ):
            with self.subTest(image=image):
                image_url, points = await self.extract_focal(image)

                assert image_url == quote(original.encode("utf-8"))
                assert len(points) == 1
