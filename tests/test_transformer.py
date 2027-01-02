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
    MockEngine,
    MockErrorSyncDetector,
    MockSyncDetector,
    TestData,
)
from thumbor import threadpool
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.importer import Importer
from thumbor.point import FocalPoint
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


class CroppingMockEngine(MockEngine):
    def crop(self, left, top, right, bottom):
        super().crop(left, top, right, bottom)
        self.size = (right - left, bottom - top)

    def get_proportional_width(self, new_height):
        return round(super().get_proportional_width(new_height), 0)

    def get_proportional_height(self, new_width):
        return round(super().get_proportional_height(new_width), 0)


def face():
    return FocalPoint.from_square(971, 144, 367, 367)


class UnroundedCroppingMockEngine(CroppingMockEngine):
    get_proportional_width = MockEngine.get_proportional_width
    get_proportional_height = MockEngine.get_proportional_height


def zoom_transformer(  # pylint: disable=too-many-positional-arguments
    zoom,
    focal_points,
    source=(1920, 1280),
    target=(200, 200),
    crop=(None, None, None, None),
    engine_class=CroppingMockEngine,
    **kwargs,
):
    data = TestData(
        source_width=source[0],
        source_height=source[1],
        target_width=target[0],
        target_height=target[1],
        halign="center",
        valign="middle",
        focal_points=focal_points,
        crop_left=crop[0],
        crop_top=crop[1],
        crop_right=crop[2],
        crop_bottom=crop[3],
        **kwargs,
    )
    context = data.to_context()
    engine = engine_class(source)
    engine.extension = ".jpeg"
    context.modules.engine = context.request.engine = engine
    context.request.zoom = zoom
    transformer = Transformer(context)
    transformer.img_operation_worker()
    return transformer, engine


def crops(*boxes):
    return [
        {"left": left, "top": top, "right": right, "bottom": bottom}
        for left, top, right, bottom in boxes
    ]


@pytest.mark.parametrize(
    ("zoom", "expected"),
    [
        (0, crops((514, 0, 1794, 1280))),
        (0.5, crops((742, 0, 1566, 824))),
        (1, crops((971, 144, 1338, 511))),
    ],
)
def test_zoom_narrows_the_crop_around_the_focal_points(zoom, expected):
    _, engine = zoom_transformer(zoom, [face()])

    assert engine.calls["crop"] == expected
    assert engine.calls["resize"] == [{"width": 200, "height": 200}]


def test_zoom_never_crops_below_the_target_size():
    _, engine = zoom_transformer(1, [face()], target=(600, 600))

    assert engine.calls["crop"] == crops((854, 27, 1454, 627))


def test_zoom_keeps_the_ratio_of_a_one_sided_request():
    _, engine = zoom_transformer(1, [face()], target=(200, 0))

    assert engine.calls["crop"] == crops((878, 144, 1430, 511))


def test_zoom_holds_every_focal_point():
    focal_points = [
        FocalPoint.from_square(150, 200, 100, 100),
        FocalPoint.from_square(450, 200, 100, 100),
    ]

    _, engine = zoom_transformer(
        1, focal_points, source=(1000, 500), target=(100, 100)
    )

    assert engine.calls["crop"] == crops((150, 50, 550, 450))


@pytest.mark.parametrize(
    ("focal_points", "source", "target", "expected"),
    [
        pytest.param(
            [],
            (1920, 1280),
            (200, 200),
            crops((320, 0, 1600, 1280)),
            id="no-focal-points",
        ),
        pytest.param(
            [
                FocalPoint.from_square(100, 100, 100, 100),
                FocalPoint.from_square(700, 100, 100, 100),
            ],
            (1000, 500),
            (100, 100),
            crops((200, 0, 700, 500)),
            id="focal-points-wider-than-the-crop",
        ),
        pytest.param(
            [FocalPoint.from_square(100, 50, 50, 50)],
            (300, 200),
            (600, 600),
            crops((25, 0, 225, 200)),
            id="source-smaller-than-the-target",
        ),
        pytest.param(
            [
                FocalPoint.from_square(100, 100, 300, 300),
                FocalPoint.from_square(540, 200, 50, 50),
            ],
            (1000, 500),
            (500, 500),
            crops((8, 0, 508, 500)),
            id="target-as-big-as-the-crop",
        ),
    ],
)
def test_zoom_leaves_the_crop_to_auto_crop(
    focal_points, source, target, expected
):
    _, engine = zoom_transformer(1, focal_points, source=source, target=target)

    assert engine.calls["crop"] == expected


def test_zoom_works_inside_a_manual_crop():
    _, engine = zoom_transformer(1, [face()], crop=(900, 0, 1700, 800))

    assert engine.calls["crop"] == crops(
        (900, 0, 1700, 800), (71, 144, 438, 511)
    )


def test_zoom_takes_the_size_from_the_focal_box_whatever_the_weights():
    focal_points = [
        FocalPoint.from_square(100, 400, 300, 300),
        FocalPoint.from_square(800, 500, 50, 50),
    ]

    _, engine = zoom_transformer(
        1, focal_points, source=(1000, 1000), target=(100, 100)
    )

    assert engine.calls["crop"] == crops((100, 174, 850, 924))


@pytest.mark.parametrize(
    ("zoom", "focal_point", "source", "target", "expected"),
    [
        pytest.param(
            1,
            FocalPoint.from_square(43, 835, 1, 289),
            (165, 1837),
            (2, 80),
            crops((39, 819, 47, 1139)),
            id="tall",
        ),
        pytest.param(
            0.5,
            FocalPoint(800, 19),
            (1623, 38),
            (841, 1),
            crops((380, 19, 1221, 20)),
            id="wide",
        ),
        pytest.param(
            0.9878,
            FocalPoint.from_square(455, 485, 90, 30),
            (1000, 1000),
            (30, 10),
            crops((449, 483, 551, 517)),
            id="closest-of-two-exact-sizes",
        ),
        pytest.param(
            1,
            FocalPoint.from_square(19, 55, 40, 2),
            (143, 259),
            (16, 3),
            crops((18, 52, 61, 60)),
            id="no-second-crop-for-the-remainder",
        ),
    ],
)
def test_zoom_rounds_to_the_target_ratio(
    zoom, focal_point, source, target, expected
):
    _, engine = zoom_transformer(
        zoom, [focal_point], source=source, target=target
    )

    assert engine.calls["crop"] == expected


@pytest.mark.parametrize(
    "focal_points",
    [
        pytest.param(
            [FocalPoint.from_square(5000, 5000, 100, 100)],
            id="outside-the-image",
        ),
        pytest.param(
            [FocalPoint.from_square(5000, 400, 100, 100)],
            id="outside-the-image-on-one-axis",
        ),
        pytest.param(
            [FocalPoint(1000, 500)],
            id="on-the-image-edge",
        ),
        pytest.param(
            [
                FocalPoint.from_square(0, 0, 100, 100),
                FocalPoint.from_square(200, 200, 100, -100),
            ],
            id="weights-summing-to-zero",
        ),
    ],
)
def test_zoom_ignores_focal_points_it_cannot_frame(focal_points):
    _, engine = zoom_transformer(
        1, focal_points, source=(1000, 1000), target=(100, 100)
    )

    assert not engine.calls["crop"]


@pytest.mark.parametrize(
    "outside_box",
    [
        (-900, 100, 100, 100),
        (5000, 100, 100, 100),
        (100, -900, 100, 100),
        (100, 5000, 100, 100),
    ],
    ids=["left", "right", "above", "below"],
)
def test_zoom_leaves_out_focal_points_outside_the_image(outside_box):
    focal_points = [
        FocalPoint.from_square(100, 100, 200, 200),
        FocalPoint.from_square(*outside_box),
    ]

    _, engine = zoom_transformer(
        1, focal_points, source=(1000, 1000), target=(100, 100)
    )

    assert engine.calls["crop"] == crops((100, 100, 300, 300))


@pytest.mark.parametrize("option", ["fit_in", "stretch"])
def test_zoom_is_ignored_without_auto_crop(option):
    _, engine = zoom_transformer(1, [face()], **{option: True})

    assert not engine.calls["crop"]


@pytest.mark.parametrize(
    "small_box",
    [(200, 1490), (2780, 1490), (1490, 200), (1490, 2780)],
    ids=["left", "right", "top", "bottom"],
)
def test_zoom_holds_the_edges_of_every_focal_box(small_box):
    boxes = [(1200, 1200, 600, 600), (*small_box, 20, 20)]
    focal_points = [FocalPoint.from_square(*box) for box in boxes]

    _, engine = zoom_transformer(
        1, focal_points, source=(3000, 3000), target=(100, 100)
    )

    crop = engine.calls["crop"][0]
    for left, top, width, height in boxes:
        assert crop["left"] <= left
        assert crop["top"] <= top
        assert crop["right"] >= left + width
        assert crop["bottom"] >= top + height


def test_zoom_keeps_the_crop_inside_the_image():
    focal_points = [FocalPoint.from_square(900, 900, 100, 100)]

    _, engine = zoom_transformer(
        0.5, focal_points, source=(1000, 1000), target=(100, 100)
    )

    assert engine.calls["crop"] == crops((450, 450, 1000, 1000))


@pytest.mark.parametrize(
    ("focal_point", "expected"),
    [
        pytest.param(
            FocalPoint(50, 500, height=200, width=300, weight=60000),
            crops((0, 400, 200, 600)),
            id="left",
        ),
        pytest.param(
            FocalPoint.from_square(900, 400, 300, 200),
            crops((800, 400, 1000, 600)),
            id="right",
        ),
        pytest.param(
            FocalPoint(500, 50, height=300, width=200, weight=60000),
            crops((400, 0, 600, 200)),
            id="top",
        ),
        pytest.param(
            FocalPoint.from_square(400, 900, 200, 300),
            crops((400, 800, 600, 1000)),
            id="bottom",
        ),
    ],
)
def test_zoom_clips_the_focal_box_to_the_image(focal_point, expected):
    _, engine = zoom_transformer(
        1, [focal_point], source=(1000, 1000), target=(100, 100)
    )

    assert engine.calls["crop"] == expected


@pytest.mark.parametrize(
    ("reversed_boxes", "expected"),
    [
        pytest.param(
            [(50, 50, -50, -50), (950, 950, -50, -50)],
            crops((0, 0, 950, 950)),
            id="corners",
        ),
        pytest.param(
            [(500, 950, -50, -50)],
            crops((223, 400, 773, 950)),
            id="bottom",
        ),
        pytest.param(
            [(950, 500, -50, -50)],
            crops((400, 223, 950, 773)),
            id="right",
        ),
    ],
)
def test_zoom_frames_the_area_of_reversed_focal_boxes(
    reversed_boxes, expected
):
    focal_points = [FocalPoint.from_square(400, 400, 200, 200)] + [
        FocalPoint.from_square(*box) for box in reversed_boxes
    ]

    _, engine = zoom_transformer(
        1, focal_points, source=(1000, 1000), target=(100, 100)
    )

    assert engine.calls["crop"] == expected


@pytest.mark.parametrize(
    ("zoom", "focal_point", "target", "expected"),
    [
        pytest.param(
            0.000001,
            FocalPoint.from_square(475, 475, 50, 50),
            (170, 100),
            crops((0, 206, 1000, 794)),
            id="width-at-the-image-edge",
        ),
        pytest.param(
            0.000001,
            FocalPoint.from_square(475, 475, 50, 50),
            (100, 170),
            crops((206, 0, 794, 1000)),
            id="height-at-the-image-edge",
        ),
        pytest.param(
            1,
            FocalPoint.from_square(350, 495, 301, 10),
            (30, 10),
            crops((348, 450, 651, 551)),
            id="width-of-the-focal-box",
        ),
    ],
)
def test_zoom_size_stays_between_the_focal_box_and_the_image(
    zoom, focal_point, target, expected
):
    _, engine = zoom_transformer(
        zoom, [focal_point], source=(1000, 1000), target=target
    )

    assert engine.calls["crop"] == expected


@pytest.mark.parametrize(
    ("focal_point", "source", "target", "target_size", "expected"),
    [
        pytest.param(
            FocalPoint(15, 500),
            (31, 1000),
            (0, 400),
            (12.4, 400),
            crops((8, 290, 21, 709)),
            id="tall",
        ),
        pytest.param(
            FocalPoint(500, 15),
            (1000, 31),
            (400, 0),
            (400, 12.4),
            crops((290, 8, 709, 21)),
            id="wide",
        ),
        pytest.param(
            FocalPoint(21, 334),
            (24, 2817),
            (4, 0),
            (4, 469.5),
            crops((19, 99, 23, 569)),
            id="half-pixel-tie",
        ),
    ],
)
def test_zoom_never_enlarges_with_fractional_proportional_sizes(
    focal_point, source, target, target_size, expected
):
    transformer, engine = zoom_transformer(
        1,
        [focal_point],
        source=source,
        target=target,
        engine_class=UnroundedCroppingMockEngine,
    )

    computed_size = (transformer.target_width, transformer.target_height)
    assert computed_size == target_size
    assert engine.calls["crop"] == expected
