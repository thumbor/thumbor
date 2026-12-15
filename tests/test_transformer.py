# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import tempfile
from os.path import abspath, dirname, join
from threading import current_thread, main_thread

import pytest
from tornado.testing import gen_test

from tests.base import TestCase
from tests.fixtures.transformer_test_data import (
    FIT_IN_CROP_DATA,
    TESTITEMS,
    MockErrorSyncDetector,
    MockSyncDetector,
    TestData,
)
from thumbor import threadpool
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.importer import Importer
from thumbor.transformer import Transformer


class TransformerTestCase(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root_folder = (
            tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        )
        cls.root_path = cls.root_folder.name
        cls.loader_path = abspath(
            join(dirname(__file__), "../fixtures/images/")
        )
        cls.base_uri = "/image"

    @classmethod
    def tearDownClass(cls):
        if cls.root_folder is not None:
            cls.root_folder.cleanup()

    def setUp(self):
        super().setUp()
        self.has_handled = False

    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    @gen_test
    async def test_invalid_crop(self):
        data = TestData(
            source_width=800,
            source_height=600,
            target_width=800,
            target_height=600,
            halign="right",
            valign="top",
            focal_points=[],
            crop_left=200,
            crop_top=0,
            crop_right=100,
            crop_bottom=100,
        )

        ctx = data.to_context()
        engine = ctx.modules.engine

        trans = Transformer(ctx)

        await trans.transform()
        assert not engine.calls["crop"]

    @staticmethod
    def validate_resize(test_data):
        assert test_data.has_resized_properly()
        assert test_data.has_cropped_properly()

    @gen_test
    async def test_can_resize_images(self):
        for item in TESTITEMS:
            context = item.to_context()
            trans = Transformer(context)
            await trans.transform()
            self.validate_resize(item)

    @gen_test
    async def test_auto_crop_keeps_at_least_one_source_pixel(self):
        for source_width, source_height, target_width, target_height in [
            (1, 1, 50, 25),
            (1, 1, 50, 10),
            (2, 1, 500, 1),
        ]:
            data = TestData(
                source_width=source_width,
                source_height=source_height,
                target_width=target_width,
                target_height=target_height,
                halign="center",
                valign="middle",
                focal_points=[],
                crop_left=None,
                crop_top=None,
                crop_right=None,
                crop_bottom=None,
            )
            context = data.to_context()
            transformer = Transformer(context)

            await transformer.transform()

            assert data.engine.calls["crop"] == [
                {
                    "left": 0,
                    "top": 0,
                    "right": source_width,
                    "bottom": source_height,
                }
            ]
            assert data.engine.calls["resize"] == [
                {"width": target_width, "height": target_height}
            ]

    @gen_test
    async def test_can_resize_images_with_detectors(self):
        for item in TESTITEMS:
            context = item.to_context(detectors=[MockSyncDetector])
            trans = Transformer(context)
            await trans.transform()
            self.validate_resize(item)

    @gen_test
    async def test_can_resize_images_with_detection_error(self):
        test_data = TestData(
            source_width=800,
            source_height=600,
            target_width=400,
            target_height=150,
            halign="center",
            valign="middle",
            focal_points=[],
            crop_left=0,
            crop_top=75,
            crop_right=800,
            crop_bottom=375,
        )
        context = test_data.to_context(
            detectors=[MockErrorSyncDetector], ignore_detector_error=True
        )
        trans = Transformer(context)
        await trans.transform()
        self.validate_resize(test_data)

    @gen_test
    async def test_can_resize_images_with_detection_error_not_ignoring_it(
        self,
    ):
        test_data = TestData(
            source_width=800,
            source_height=600,
            target_width=400,
            target_height=150,
            halign="center",
            valign="middle",
            focal_points=[],
            crop_left=0,
            crop_top=75,
            crop_right=800,
            crop_bottom=375,
        )
        context = test_data.to_context(
            detectors=[MockErrorSyncDetector], ignore_detector_error=False
        )
        trans = Transformer(context)

        with pytest.raises(IOError, match="some-io-error"):
            await trans.transform()

        assert len(test_data.engine.calls["resize"]) == 0

    @gen_test
    async def test_can_fit_in(self):
        for test_data, (width, height, should_resize) in FIT_IN_CROP_DATA:
            context = test_data.to_context()
            engine = context.modules.engine
            trans = Transformer(context)

            await trans.transform()

            assert not engine.calls["crop"]
            if should_resize:
                assert len(engine.calls["resize"]) == 1
                assert engine.calls["resize"][0]["width"] == width
                assert engine.calls["resize"][0]["height"] == height
            else:
                assert not engine.calls["resize"]

    @gen_test
    async def test_can_transform_meta_with_orientation(self):
        data = TestData(
            source_width=800,
            source_height=600,
            target_width=100,
            target_height=100,
            halign="right",
            valign="top",
            focal_points=[],
            crop_left=None,
            crop_top=None,
            crop_right=None,
            crop_bottom=None,
            meta=True,
        )

        ctx = data.to_context()
        ctx.config.RESPECT_ORIENTATION = True
        engine = ctx.modules.engine

        trans = Transformer(ctx)
        await trans.transform()
        assert engine.calls["reorientate"] == 1

    @gen_test
    async def test_can_transform_with_flip(self):
        data = TestData(
            source_width=800,
            source_height=600,
            target_width=-800,
            target_height=-600,
            halign="right",
            valign="top",
            focal_points=[],
            crop_left=None,
            crop_top=None,
            crop_right=None,
            crop_bottom=None,
        )
        ctx = data.to_context()
        engine = ctx.modules.engine
        trans = Transformer(ctx)

        await trans.transform()

        assert engine.calls["horizontal_flip"] == 1
        assert engine.calls["vertical_flip"] == 1

    @gen_test
    async def test_can_resize_with_stretch(self):
        data = TestData(
            source_width=800,
            source_height=600,
            target_width=800,
            target_height=200,
            halign="right",
            valign="top",
            focal_points=[],
            crop_left=None,
            crop_top=None,
            crop_right=None,
            crop_bottom=None,
            stretch=True,
        )
        ctx = data.to_context()
        engine = ctx.modules.engine
        trans = Transformer(ctx)

        await trans.transform()

        assert engine.calls["resize"] == [{"width": 800, "height": 200}]
        assert not engine.calls["crop"]

    @gen_test
    async def test_no_upscale_limits_request_to_source(self):
        for width, height, expected in [
            (600, 400, (300, 200)),
            (150, 100, (150, 100)),
            ("orig", "orig", ("orig", "orig")),
            ("orig", 400, ("orig", 200)),
            (600, "orig", (300, "orig")),
        ]:
            data = TestData(
                source_width=300,
                source_height=200,
                target_width=width,
                target_height=height,
                halign="center",
                valign="middle",
                focal_points=[],
                crop_left=None,
                crop_top=None,
                crop_right=None,
                crop_bottom=None,
            )
            ctx = data.to_context()
            ctx.request.no_upscale = True
            trans = Transformer(ctx)

            await trans.transform()

            assert (ctx.request.width, ctx.request.height) == expected

    @gen_test
    async def test_orig_with_a_proportional_dimension(self):
        for width, height, options in [
            ("orig", 0, {}),
            (0, "orig", {}),
            ("orig", 0, {"fit_in": True}),
            (0, "orig", {"fit_in": True}),
            ("orig", 0, {"fit_in": True, "full": True}),
            (0, "orig", {"fit_in": True, "adaptive": True}),
            ("orig", 0, {"no_upscale": True}),
        ]:
            options = dict(options)
            no_upscale = options.pop("no_upscale", False)
            data = TestData(
                source_width=300,
                source_height=200,
                target_width=width,
                target_height=height,
                halign="center",
                valign="middle",
                focal_points=[],
                crop_left=None,
                crop_top=None,
                crop_right=None,
                crop_bottom=None,
                **options,
            )
            ctx = data.to_context()
            ctx.request.no_upscale = no_upscale
            engine = ctx.modules.engine
            trans = Transformer(ctx)

            await trans.transform()

            assert trans.get_target_dimensions() == (300, 200)
            assert all(
                call == {"width": 300, "height": 200}
                for call in engine.calls["resize"]
            )
            assert not engine.calls["crop"]

    @gen_test
    async def test_adaptive_fit_in_keeps_orig_on_its_own_axis(self):
        for full, expected, request_size in [
            (False, (33, 100), (50, 100)),
            (True, (50, 150), (50, 150)),
        ]:
            for no_upscale in (False, True):
                data = TestData(
                    source_width=100,
                    source_height=300,
                    target_width="orig",
                    target_height=50,
                    halign="center",
                    valign="middle",
                    focal_points=[],
                    crop_left=None,
                    crop_top=None,
                    crop_right=None,
                    crop_bottom=None,
                    fit_in=True,
                    adaptive=True,
                    full=full,
                )
                ctx = data.to_context()
                ctx.request.no_upscale = no_upscale
                engine = ctx.modules.engine
                trans = Transformer(ctx)

                await trans.transform()

                width, height = expected
                assert engine.calls["resize"] == [
                    {"width": width, "height": height}
                ], (full, no_upscale)
                assert (
                    ctx.request.width,
                    ctx.request.height,
                ) == request_size, (full, no_upscale)

    @gen_test
    async def test_can_extract_cover(self):
        data = TestData(
            source_width=800,
            source_height=600,
            target_width=-800,
            target_height=-600,
            halign="right",
            valign="top",
            focal_points=[],
            crop_left=None,
            crop_top=None,
            crop_right=None,
            crop_bottom=None,
        )
        ctx = data.to_context()
        ctx.request.filters = "cover()"
        ctx.request.image = "some.gif"
        ctx.request.extension = "GIF"
        ctx.request.engine.extension = ".gif"
        ctx.config.USE_GIFSICLE_ENGINE = True
        engine = ctx.modules.engine
        trans = Transformer(ctx)

        await trans.transform()

        assert engine.calls["cover"] == 1

    @gen_test
    async def test_cover_is_extracted_in_the_thread_pool(self):
        ctx = TestData(
            source_width=800,
            source_height=600,
            target_width=400,
            target_height=300,
            halign="right",
            valign="top",
            focal_points=[],
            crop_left=None,
            crop_top=None,
            crop_right=None,
            crop_bottom=None,
        ).to_context()
        ctx.request.filters = "cover()"
        ctx.request.engine.extension = ".gif"
        ctx.thread_pool = threadpool.ThreadPool(1)
        self.addCleanup(ctx.thread_pool.cleanup)
        threads = []
        ctx.request.engine.extract_cover = lambda: threads.append(
            current_thread()
        )

        await Transformer(ctx).transform()

        assert len(threads) == 1
        assert threads[0] is not main_thread()

    @gen_test
    async def test_get_target_dimensions(self):
        data = TestData(
            source_width=800,
            source_height=600,
            target_width=600,
            target_height=400,
            halign="right",
            valign="top",
            focal_points=[],
            crop_left=200,
            crop_top=0,
            crop_right=100,
            crop_bottom=100,
        )

        ctx = data.to_context()
        trans = Transformer(ctx)
        dimensions = trans.get_target_dimensions()
        assert dimensions == (600, 400)

        await trans.transform()

        assert dimensions == (600, 400)
