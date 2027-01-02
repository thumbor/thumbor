# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import math
import re
import sys

from thumbor.point import FocalPoint
from thumbor.utils import logger

try:
    from thumbor.ext.filters import _bounding_box
except ImportError:
    logger.warning("Error importing bounding_box filter, trimming won't work")
    _bounding_box = None

COVER_FILTER_RE = re.compile(r"(?:^|\):)cover\(\)")


class Transformer:
    def __init__(self, context):
        self.context = context
        self.engine = self.context.request.engine
        self.focal_points = None
        self.has_focal_points = False
        self.target_height = None
        self.target_width = None
        self.requested_height = self.context.request.height
        self.requested_width = self.context.request.width
        self.trim_origin = (0, 0)

    async def transform(self):
        if self.context.config.RESPECT_ORIENTATION:
            self.engine.reorientate()
        await self.cover()
        await self.trim()
        await self.smart_detect()
        await self.do_image_operations()

    async def cover(self):
        if (
            self.context.request.engine.extension == ".gif"
            and self._cover_requested()
        ):
            # First, so that the trim and the smart detection, which measure
            # a single image, measure the one that is answered
            await self.context.thread_pool.queue(
                operation=self.extract_cover,
            )

    async def trim(self):
        is_gifsicle = (
            self.context.request.engine.extension == ".gif"
            and self.context.config.USE_GIFSICLE_ENGINE
        )
        if (
            self.context.request.trim is None
            or _bounding_box is None
            or is_gifsicle
        ):
            return

        frame = self.engine.first_frame()
        # Converting the one frame it measures would leave an animation with
        # frames in two modes
        mode, data = frame.image_data_as_rgb(update_image=frame is self.engine)
        box = _bounding_box.apply(
            mode,
            self.engine.size[0],
            self.engine.size[1],
            self.context.request.trim_pos,
            self.context.request.trim_tolerance,
            data,
        )

        if box[2] < box[0] or box[3] < box[1]:
            logger.warning(
                "Ignoring trim, there wouldn't be any image "
                "left, check the tolerance."
            )
            return

        self.engine.crop(box[0], box[1], box[2] + 1, box[3] + 1)
        self.trim_origin = (box[0], box[1])
        if self.context.request.should_crop:
            self.context.request.crop["left"] -= box[0]
            self.context.request.crop["top"] -= box[1]
            self.context.request.crop["right"] -= box[0]
            self.context.request.crop["bottom"] -= box[1]

    def _resolve_orig(self, width, height):
        source_width, source_height = self.engine.size

        return (
            source_width if width == "orig" else width,
            source_height if height == "orig" else height,
        )

    def _calculate_dimensions(self, width, height):
        source_width, source_height = self.engine.size
        source_width = float(source_width)
        source_height = float(source_height)

        width, height = self._resolve_orig(width, height)

        if not width and not height:
            return source_width, source_height

        if width:
            target_width = float(width)
        else:
            target_width = self.engine.get_proportional_width(height)

        if height:
            target_height = float(height)
        else:
            target_height = self.engine.get_proportional_height(width)

        return target_width, target_height

    def _calculate_target_dimensions(self):
        self.target_width, self.target_height = self._calculate_dimensions(
            self.context.request.width,
            self.context.request.height,
        )

    def _limit_upscale(self, width, height):
        source_width, source_height = self.engine.size

        if width != "orig":
            width = min(width, source_width)
        if height != "orig":
            height = min(height, source_height)

        self.context.request.width = width
        self.context.request.height = height

    def get_target_dimensions(self):
        """
        Returns the target dimensions and calculates them if necessary.
        The target dimensions are display independent.
        :return: Target dimensions as a tuple (width, height)
        :rtype: (int, int)
        """
        if self.target_height is None:
            self._calculate_target_dimensions()
        return int(self.target_width), int(self.target_height)

    def adjust_focal_points(self):
        source_width, source_height = self.engine.size

        self.focal_points = None

        if self.context.request.focal_points:
            if self.context.request.should_crop:
                self.focal_points = []
                crop = self.context.request.crop
                for point in self.context.request.focal_points:
                    if (
                        point.x < crop["left"]
                        or point.x > crop["right"]
                        or point.y < crop["top"]
                        or point.y > crop["bottom"]
                    ):
                        continue
                    point.x -= crop["left"] or 0
                    point.y -= crop["top"] or 0
                    self.focal_points.append(point)
            else:
                self.focal_points = self.context.request.focal_points

        self.has_focal_points = bool(self.focal_points)
        if not self.focal_points:
            self.focal_points = [
                FocalPoint.from_alignment(
                    self.context.request.halign,
                    self.context.request.valign,
                    source_width,
                    source_height,
                )
            ]

        self.engine.focus(self.focal_points)

    @property
    def smart_storage_key(self):
        return self.context.request.image_url

    async def smart_detect(self):
        is_gifsicle = (
            self.context.request.engine.extension == ".gif"
            and self.context.config.USE_GIFSICLE_ENGINE
        )
        if (
            not (self.context.modules.detectors and self.context.request.smart)
        ) or is_gifsicle:
            return

        try:
            await self.do_smart_detection()
        except Exception:  # pylint: disable=broad-except
            if not self.context.config.IGNORE_SMART_ERRORS:
                raise

            logger.exception("Ignored error during smart detection")
            if self.context.config.USE_CUSTOM_ERROR_HANDLING:
                self.context.modules.importer.error_handler.handle_error(
                    context=self.context,
                    handler=self.context.request_handler,
                    exception=sys.exc_info(),
                )

            self.context.request.prevent_result_storage = True
            self.context.request.detection_error = True

    def _focal_point_from(self, point):
        # Detectors measure what the trim of a request left of the image, and
        # their points are stored for every request of that image. A point
        # with no trim, as a remote detector and older versions store it, is
        # read as it is
        try:
            left = int(point["trim_left"]) - self.trim_origin[0]
            top = int(point["trim_top"]) - self.trim_origin[1]
        except (KeyError, TypeError, ValueError, OverflowError):
            return FocalPoint.from_dict(point)

        return FocalPoint.from_dict(
            dict(point, x=int(point["x"]) + left, y=int(point["y"]) + top)
        )

    def _focal_point_to_store(self, point):
        stored = point.to_dict()
        stored["trim_left"], stored["trim_top"] = self.trim_origin

        return stored

    async def do_smart_detection(self):
        focal_points = await self.context.modules.storage.get_detector_data(
            self.smart_storage_key
        )
        points_from_storage = focal_points is not None
        given = list(self.context.request.focal_points)
        if focal_points is None:
            detectors = self.context.modules.detectors
            focal_points = await detectors[0](
                self.context, index=0, detectors=detectors
            ).detect()

        if focal_points is not None:
            for point in focal_points:
                self.context.request.focal_points.append(
                    self._focal_point_from(point)
                )

        if points_from_storage or not self.context.modules.storage:
            return

        # What is stored is read by every request of the image, and a point
        # the request gave, as focal() does, speaks only for that request
        given_ids = {id(point) for point in given}
        found = [
            self._focal_point_to_store(point)
            for point in self.context.request.focal_points
            if id(point) not in given_ids
        ]
        if found:
            await self.context.modules.storage.put_detector_data(
                self.smart_storage_key, found
            )

    async def do_image_operations(self):
        """
        If ENGINE_THREADPOOL_SIZE > 0, this will schedule the image operations
        into a threadpool.  If not, it just executes them synchronously.

        The actual work happens in self.img_operation_worker
        """
        await self.context.thread_pool.queue(
            operation=self.img_operation_worker,
        )

    def img_operation_worker(self):
        self.manual_crop()
        if self.context.request.no_upscale:
            self._limit_upscale(
                self.context.request.width,
                self.context.request.height,
            )
        self._calculate_target_dimensions()
        self.adjust_focal_points()

        if self.context.request.debug:
            self.debug()
        else:
            if self.context.request.fit_in:
                self.fit_in_resize()
            else:
                if not self.context.request.stretch:
                    self.auto_crop()
                self.resize()
            self.flip()

    def _cover_requested(self):
        filters = self.context.request.filters

        return isinstance(filters, str) and bool(
            COVER_FILTER_RE.search(filters)
        )

    def extract_cover(self):
        self.engine.extract_cover()

    def manual_crop(self):
        if self.context.request.should_crop:

            def limit(dimension, maximum):
                return min(max(dimension, 0), maximum)

            source_width, source_height = self.engine.size
            crop = self.context.request.crop

            crop["left"] = limit(crop["left"], source_width)
            crop["top"] = limit(crop["top"], source_height)
            crop["right"] = limit(crop["right"], source_width)
            crop["bottom"] = limit(crop["bottom"], source_height)

            if crop["left"] >= crop["right"] or crop["top"] >= crop["bottom"]:
                self.context.request.should_crop = False
                crop["left"] = crop["right"] = crop["top"] = crop["bottom"] = 0
                return

            self.engine.crop(
                crop["left"], crop["top"], crop["right"], crop["bottom"]
            )

    def zoom_to_focal_points(self):
        """
        Returns whether it cropped. Its crop already has the target ratio to
        the pixel, so auto_crop must not crop again: cutting the rounding
        remainder could cut into the focal area.
        """
        zoom = self.context.request.zoom
        area = self._focal_area() if zoom and self.has_focal_points else None
        if area is None:
            return False

        source_width, source_height = self.engine.size
        target_ratio = (self.target_width or 1) / (self.target_height or 1)
        left, top, right, bottom = area
        largest_width = min(source_width, source_height * target_ratio)
        # Never below the target width, so zooming never enlarges the image.
        smallest_width = max(
            right - left, (bottom - top) * target_ratio, self.target_width
        )
        width = largest_width - zoom * (largest_width - smallest_width)
        if width >= largest_width:
            return False

        crop_width, crop_height = self._zoom_size(
            width,
            target_ratio,
            (right - left, bottom - top),
            (source_width, source_height),
        )
        focal_x, focal_y = self.get_center_of_mass()
        crop_left = self._zoom_offset(
            focal_x, crop_width, (left, right), source_width
        )
        crop_top = self._zoom_offset(
            focal_y, crop_height, (top, bottom), source_height
        )
        self.engine.crop(
            crop_left, crop_top, crop_left + crop_width, crop_top + crop_height
        )
        return True

    def _focal_area(self):
        """
        The box holding the part of every focal point that is inside the
        image, or None when no part is or the weights cannot give a center
        of mass. A focal point wholly outside the image is left out, so it
        does not stretch the box to the image edge.
        """
        if sum(point.weight for point in self.focal_points) <= 0:
            return None

        source_width, source_height = self.engine.size
        boxes = []
        for point in self.focal_points:
            left = point.x - point.width // 2
            top = point.y - point.height // 2
            box = (
                max(0, min(left, left + point.width)),
                max(0, min(top, top + point.height)),
                min(source_width, max(left, left + point.width)),
                min(source_height, max(top, top + point.height)),
            )
            if box[0] < box[2] and box[1] < box[3]:
                boxes.append(box)

        if not boxes:
            return None

        return (
            min(box[0] for box in boxes),
            min(box[1] for box in boxes),
            max(box[2] for box in boxes),
            max(box[3] for box in boxes),
        )

    def _zoom_size(self, width, target_ratio, area_size, source_size):
        """
        Rounds the shorter side and derives the longer one from the target
        ratio, so the resize does not stretch a thin crop. Rounding both
        sides comes first: it wins ties and, raised to the lowest size, it
        always fits the bounds. The target bound matters for engines whose
        proportional sizes are not whole numbers, where a side that ends in
        .5 can round below the rounded target.
        """
        height = width / target_ratio
        lowest = (
            max(area_size[0], round(self.target_width)),
            max(area_size[1], round(self.target_height)),
        )
        sizes = [(max(round(width), lowest[0]), max(round(height), lowest[1]))]
        if width >= height:
            for side in (math.floor(height), math.ceil(height)):
                sizes.append((round(side * target_ratio), side))
        else:
            for side in (math.floor(width), math.ceil(width)):
                sizes.append((side, round(side / target_ratio)))

        fitting = [
            size
            for size in sizes
            if lowest[0] <= size[0] <= source_size[0]
            and lowest[1] <= size[1] <= source_size[1]
        ]
        return min(
            fitting,
            key=lambda size: (
                abs(size[0] / size[1] - target_ratio),
                abs(size[0] - width),
            ),
        )

    @staticmethod
    def _zoom_offset(center, size, area, limit):
        offset = round(center - size / 2)
        offset = min(max(offset, area[1] - size), area[0])
        return min(max(offset, 0), limit - size)

    def auto_crop(self):
        if self.zoom_to_focal_points():
            return

        source_width, source_height = self.engine.size

        target_height = self.target_height or 1
        target_width = self.target_width or 1

        source_ratio = round(source_width / source_height, 2)
        target_ratio = round(target_width / target_height, 2)

        if source_ratio == target_ratio:
            return

        focal_x, focal_y = self.get_center_of_mass()

        if (
            self.target_width / source_width
            > self.target_height / source_height
        ):
            crop_width = source_width
            crop_height = int(
                round(source_width * self.target_height / target_width, 0)
            )
        else:
            crop_width = int(
                round(
                    math.ceil(
                        self.target_width * source_height / target_height
                    ),
                    0,
                )
            )
            crop_height = source_height

        crop_width = max(1, crop_width)
        crop_height = max(1, crop_height)

        crop_left = int(
            round(
                min(
                    max(focal_x - (crop_width / 2), 0.0),
                    source_width - crop_width,
                )
            )
        )
        crop_right = min(crop_left + crop_width, source_width)

        crop_top = int(
            round(
                min(
                    max(focal_y - (crop_height / 2), 0.0),
                    source_height - crop_height,
                )
            )
        )
        crop_bottom = min(crop_top + crop_height, source_height)

        self.engine.crop(crop_left, crop_top, crop_right, crop_bottom)

    def flip(self):
        if self.context.request.horizontal_flip:
            self.engine.flip_horizontally()
        if self.context.request.vertical_flip:
            self.engine.flip_vertically()

    def get_center_of_mass(self):
        total_weight = 0.0
        total_x = 0.0
        total_y = 0.0

        for focal_point in self.focal_points:
            total_weight += focal_point.weight

            total_x += focal_point.x * focal_point.weight
            total_y += focal_point.y * focal_point.weight

        avg_x = total_x // total_weight
        avg_y = total_y // total_weight

        return avg_x, avg_y

    def resize(self):
        source_width, source_height = self.engine.size
        if (
            self.target_width == source_width
            and self.target_height == source_height
        ):
            return
        self.engine.resize(
            self.target_width or 1, self.target_height or 1
        )  # avoiding 0px images

    def fit_in_resize(self):
        source_width, source_height = self.engine.size
        orientation_width, orientation_height = self._calculate_dimensions(
            self.requested_width,
            self.requested_height,
        )

        # invert width and height if image orientation is not the
        # same as request orientation and need adaptive
        if self.context.request.adaptive and (
            (
                source_width < source_height
                and orientation_width > orientation_height
            )
            or (
                source_width > source_height
                and orientation_width < orientation_height
            )
        ):
            # "orig" stands for the source size on the axis it was given
            # for, so it is resolved before the two axes trade places
            request = self.context.request
            request.height, request.width = self._resolve_orig(
                request.width, request.height
            )
            self.requested_height, self.requested_width = self._resolve_orig(
                self.requested_width, self.requested_height
            )
            tmp = self.target_width
            self.target_width = self.target_height
            self.target_height = tmp

            if self.context.request.no_upscale:
                # the request was limited along the unswapped axes
                self._limit_upscale(
                    self.requested_width, self.requested_height
                )
                self._calculate_target_dimensions()

        sign = 1
        if self.context.request.full:
            sign = -1

        if (
            sign == 1
            and self.target_width >= source_width
            and self.target_height >= source_height
        ):
            return

        # add 1e-5 to get .5 rounding up in Python3 as it was in Python2
        if self._fits_in_by_width(source_width, source_height, sign):
            resize_height = round(
                source_height * self.target_width / source_width + 1e-5
            )
            resize_width = self.target_width
        else:
            resize_height = self.target_height
            resize_width = round(
                source_width * self.target_height / source_height + 1e-5
            )

        resize_width = max(1, resize_width)
        resize_height = max(1, resize_height)

        # ensure that filter should work on the real image size
        # and not on the request size which might be smaller than the
        # resized image in case `full-fit-in` is being used
        requested_width, requested_height = self._resolve_orig(
            self.context.request.width, self.context.request.height
        )
        self.context.request.width = int(max(requested_width, resize_width))
        self.context.request.height = int(max(requested_height, resize_height))

        self.engine.resize(resize_width, resize_height)

    def _fits_in_by_width(self, source_width, source_height, sign):
        # A zero target can only be a proportional dimension that rounded
        # down, so the dimension the request gave has to drive the fit
        if not self.target_height:
            return True
        if not self.target_width:
            return False
        return (
            source_width / self.target_width * sign
            >= source_height / self.target_height * sign
        )

    def debug(self):
        if not self.context.request.focal_points:
            return

        for point in self.context.request.focal_points:
            if point.width <= 1:
                point.width = 10
            if point.height <= 1:
                point.height = 10
            self.engine.draw_rectangle(
                point.x - (point.width // 2),
                point.y - (point.height // 2),
                point.width,
                point.height,
            )
