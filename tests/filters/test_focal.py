# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

from tornado.testing import gen_test

from tests.base import FilterTestCase


class FocalFilterTestCase(FilterTestCase):
    @gen_test
    async def test_focal_filter_valid(self):
        await self.get_filtered(
            "source.jpg", "thumbor.filters.focal", "focal(146x156:279x208)"
        )

        assert self.context.request.focal_points[0].origin == "Explicit"
        assert self.context.request.focal_points[0].height == 52
        assert self.context.request.focal_points[0].width == 133
        assert self.context.request.focal_points[0].y == 182
        assert self.context.request.focal_points[0].x == 212

    @gen_test
    async def test_focal_filter_takes_the_corners_in_any_order(self):
        for corners in (
            "146x156:279x208",
            "279x208:146x156",
            "279x156:146x208",
            "146x208:279x156",
        ):
            with self.subTest(corners=corners):
                await self.get_filtered(
                    "source.jpg", "thumbor.filters.focal", f"focal({corners})"
                )

                points = [
                    point.to_dict()
                    for point in self.context.request.focal_points
                ]
                assert points == [
                    {
                        "x": 212,
                        "y": 182,
                        "z": 133 * 52,
                        "height": 52,
                        "width": 133,
                        "origin": "Explicit",
                    }
                ]

    @gen_test
    async def test_focal_filter_ignores_an_area_with_no_size(self):
        for corners in ("146x156:146x208", "146x156:279x156"):
            with self.subTest(corners=corners):
                await self.get_filtered(
                    "source.jpg", "thumbor.filters.focal", f"focal({corners})"
                )

                assert not self.context.request.focal_points

    @gen_test
    async def test_focal_filter_no_change(self):
        image = await self.get_filtered(
            "source.jpg",
            "thumbor.filters.focal",
            "focal(0x0:400x600)",
        )
        expected = self.get_fixture("source.jpg")

        ssim = self.get_ssim(image, expected)
        assert ssim > 0.99

    @gen_test
    async def test_focal_filter_pass_through_empty(self):
        image = await self.get_filtered(
            "source.jpg", "thumbor.filters.focal", "focal()"
        )
        expected = self.get_fixture("source.jpg")

        ssim = self.get_ssim(image, expected)
        assert ssim > 0.99

    @gen_test
    async def test_focal_filter_pass_through_invalid(self):
        image = await self.get_filtered(
            "source.jpg", "thumbor.filters.focal", "focal(0x0:0x0)"
        )
        expected = self.get_fixture("source.jpg")

        ssim = self.get_ssim(image, expected)
        assert ssim > 0.99

    @gen_test
    async def test_focal_filter_pass_through_dumb(self):
        image = await self.get_filtered(
            "source.jpg", "thumbor.filters.focal", "focal(lkasjdklfjlkajsfd)"
        )
        expected = self.get_fixture("source.jpg")

        ssim = self.get_ssim(image, expected)
        assert ssim > 0.99
