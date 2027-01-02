# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

# pylint: disable=too-many-lines

from contextlib import contextmanager
from functools import partial
from io import BytesIO
from itertools import chain, product, repeat
from re import sub

from JpegIPTC import JpegIPTC
from PIL import (
    ExifTags,
    GifImagePlugin,
    Image,
    ImageChops,
    ImageDraw,
    ImageFile,
    ImagePalette,
    ImageSequence,
    ImageStat,
    JpegImagePlugin,
)
from PIL import __version__ as PILLOW_VERSION
from PIL import features as pillow_features

from thumbor.engines import BaseEngine
from thumbor.engines.extensions import jxl
from thumbor.engines.extensions.exif import keep_tags
from thumbor.engines.extensions.exif_orientation_editor import EXIF_HEADER
from thumbor.filters.fill import Filter
from thumbor.utils import (
    deprecated,
    ensure_srgb,
    get_color_space,
    logger,
    to_8_bits,
    to_little_endian,
)

try:
    from thumbor.ext.filters import _composite

    FILTERS_AVAILABLE = True
except ImportError:
    FILTERS_AVAILABLE = False

try:
    from PIL import _avif  # pylint: disable=ungrouped-imports
except ImportError:
    try:
        from pillow_avif import _avif
    except ImportError:
        _avif = None

try:
    from pillow_heif import HeifImagePlugin
except ImportError:
    HeifImagePlugin = None

try:
    import pillow_jxl
except ImportError:
    pillow_jxl = None

HAVE_AVIF = _avif is not None
HAVE_HEIF = HeifImagePlugin is not None


FORMATS = {
    ".tif": "PNG",  # serve tif as png
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".gif": "GIF",
    ".png": "PNG",
    ".webp": "WEBP",
    ".avif": "AVIF",
    ".heic": "HEIF",
    ".heif": "HEIF",
    ".jxl": "JXL",
}

KEEP_EXIF_COPYRIGHT_TAGS = [
    ExifTags.Base.Artist,
    ExifTags.Base.Copyright,
    ExifTags.Base.DateTime,
]

# Modes a writer refuses, each with the mode Pillow converts it to without
# losing its colors or its alpha: LAB and YCbCr are other color spaces, PA
# is a palette next to an alpha band and RGBa has premultiplied alpha.
# pillow_heif stores YCbCr and RGBa as they are.
_MODES_REFUSED_AS_HEIF = {"LAB": "RGB", "PA": "RGBA"}
_MODES_REFUSED_AS_PNG_OR_GIF = {
    **_MODES_REFUSED_AS_HEIF,
    "YCbCr": "RGB",
    "RGBa": "RGBA",
}
WRITABLE_MODES = {
    "PNG": _MODES_REFUSED_AS_PNG_OR_GIF,
    "GIF": _MODES_REFUSED_AS_PNG_OR_GIF,
    "HEIF": _MODES_REFUSED_AS_HEIF,
}
# Pillow takes the alpha of a LAB image from a byte that a resize leaves at
# 0, and it has no conversion of LAB to gray, nor of La but the one to LA
_MODES_IN_BETWEEN = {"LAB": "RGB", "La": "LA"}

ImageFile.MAXBLOCK = 2**25
ImageFile.LOAD_TRUNCATED_IMAGES = True

DECOMPRESSION_BOMB_EXCEPTIONS = (Image.DecompressionBombWarning,) + (
    (Image.DecompressionBombError,)
    if hasattr(Image, "DecompressionBombError")
    else ()
)


def _gif_color_table_size(packed):
    return 3 << ((packed & 7) + 1) if packed & 0x80 else 0


def _gif_word(data, offset):
    return int.from_bytes(data[offset : offset + 2], "little")


def _gif_frame_corner(data, position):
    left, top, width, height = (
        _gif_word(data, offset) for offset in range(position, position + 8, 2)
    )
    # No logical screen holds a frame that ends past 65535, so Pillow still
    # grows its canvas for it, and Pillow 10.4 only keeps the frames it
    # decodes after that with its default strategy
    if max(left + width, top + height) > 0xFFFF:
        raise ValueError("GIF frame past any logical screen")
    return left + width, top + height


def _gif_frame_headers(data):
    pending = None
    position = 13 + _gif_color_table_size(data[10])
    while data[position] != 0x3B:
        block = data[position]
        position += 1
        if block == 0x21:
            label = data[position]
            position += 1
            if label == 0xF9:
                pending = (
                    data[position + 4] if data[position + 1] & 1 else None
                )
        elif block == 0x2C:
            size = _gif_color_table_size(data[position + 8])
            table = data[position + 9 : position + 9 + size]
            yield _gif_frame_corner(data, position), pending, table
            pending = None
            position += 10 + size
        else:
            raise ValueError(f"unexpected GIF block {block:#04x}")
        while data[position]:
            position += data[position] + 1
        position += 1


def _gif_transparency_indexes(data):
    return [index for _, index, _ in _gif_frame_headers(data)]


def _gif_frames_share_transparency(data):
    try:
        first, *rest = _gif_transparency_indexes(data)
    except (IndexError, ValueError):
        return False
    return first is None or all(index == first for index in rest)


# Pillow reads a color table that is the start of this one as no table
_GIF_GRAY_RAMP = bytes(level for level in range(256) for _ in range(3))


def _gif_palette_bytes(table):
    return b"" if _GIF_GRAY_RAMP.startswith(table) else table


# Before Pillow 11.3 the default strategy raises when it paints, on a
# canvas that left its palette, a frame it reads no palette for that has a
# transparent color
_PILLOW_COMPOSES_TRANSPARENT_GRAY_FRAMES = tuple(
    int(part) for part in PILLOW_VERSION.split(".")[:2]
) >= (11, 3)


def _gif_frames_fit_a_gray_canvas(global_table, tables, transparencies):
    # A first frame Pillow reads no palette for leaves a gray canvas, or
    # one with the global palette when the GIF has it. The palette
    # strategy leaves that canvas only at a color table that comes right
    # after a frame with a palette. Until then the gray canvas shows a
    # color table in the grays of its indexes and the other one paints
    # with the global palette a gray frame and a color table that is the
    # first frame with a palette. The default strategy leaves the canvas
    # after the first frame with a palette, so it is the one that shows a
    # gray frame that comes later and, on the gray canvas, a color table
    # after that gray frame
    global_palette = _gif_palette_bytes(global_table)
    palettes = [
        bool(_gif_palette_bytes(table or global_table)) for table in tables
    ]
    changes = sum(one != other for one, other in zip(palettes, palettes[1:]))
    if changes < (2 if global_palette else 3):
        return True
    # The default strategy raises when it leaves a gray canvas whose first
    # frame has a transparent color and, before Pillow 11.3, at a gray
    # frame that has one and comes after the first frame with a palette
    transparent_grays = [
        index is not None and not palette
        for index, palette in zip(transparencies, palettes)
    ]
    if transparent_grays[0] and not global_palette:
        return True
    if _PILLOW_COMPOSES_TRANSPARENT_GRAY_FRAMES:
        return False
    return any(transparent_grays[palettes.index(True) :])


def _gif_tables_fit_a_palette_canvas(data):
    try:
        global_table = data[13 : 13 + _gif_color_table_size(data[10])]
        headers = list(_gif_frame_headers(data))
        first, *later = (table for _, _, table in headers)
    except (IndexError, ValueError):
        return False
    canvas = _gif_palette_bytes(first or global_table)
    if not canvas:
        return _gif_frames_fit_a_gray_canvas(
            global_table,
            [first, *later],
            [transparency for _, transparency, _ in headers],
        )
    for table in later:
        # Pillow leaves the palette canvas at the first frame it reads a
        # palette for. It paints the frames before that one with the
        # canvas palette, and Pillow 10.4 drops the canvas at a gray one
        if _gif_palette_bytes(table):
            break
        if table or canvas != global_table:
            return False
    return True


def _gif_on_a_screen_for_every_frame(data):
    # Pillow grows its canvas when a frame leaves the logical screen, and
    # what it decoded suffers: from 11.0 to 13.0 the canvas loses its
    # transparency when the frame that grows it has no transparent index,
    # and 10.4 loses the palette frames decoded after it. On a screen that
    # holds every frame there is nothing to grow.
    try:
        width, height = _gif_word(data, 6), _gif_word(data, 8)
        for (right, bottom), _, _ in _gif_frame_headers(data):
            width, height = max(width, right), max(height, bottom)
    except (IndexError, ValueError):
        return data
    screen = width.to_bytes(2, "little") + height.to_bytes(2, "little")
    return data if screen == data[6:10] else data[:6] + screen + data[10:]


def _gif_color_table_offsets(data):
    size = _gif_color_table_size(data[10])
    yield 13, size
    position = 13 + size
    while data[position] != 0x3B:
        block = data[position]
        position += 1
        if block == 0x2C:
            size = _gif_color_table_size(data[position + 8])
            yield position + 9, size
            position += 9 + size
        elif block != 0x21:
            raise ValueError(f"unexpected GIF block {block:#04x}")
        position += 1
        while data[position]:
            position += data[position] + 1
        position += 1


def _gif_with_a_palette_for_every_frame(data):
    # Pillow reads no palette from a color table that is a ramp of grays,
    # and such a ramp starts with black
    palettes = bytearray(data)
    for offset, size in _gif_color_table_offsets(data):
        if size and not palettes[offset]:
            palettes[offset] = 1
    return bytes(palettes)


def _gif_with_whole_gray_ramps(data):
    # For an index past its color table Pillow has black in a palette, and
    # the gray of its value when it reads the table as no palette. Whole,
    # the ramps of a GIF with no palette show every index in that gray
    ramp = b"\x01" + _GIF_GRAY_RAMP[1:]
    whole = bytearray()
    copied = 0
    for offset, size in _gif_color_table_offsets(data):
        if size:
            packed = 10 if offset == 13 else offset - 1
            whole += data[copied:packed] + bytes([data[packed] | 7])
            whole += data[packed + 1 : offset] + ramp
            copied = offset + size
    return bytes(whole + data[copied:])


def _gif_gray_canvas_clear_level(data):
    # With no palette for any frame, Pillow keeps one L canvas and marks
    # its clear pixels with the level of the first frame's transparent
    # entry. A frame that names another entry, or none, can paint with it
    try:
        if any(
            _gif_palette_bytes(data[offset : offset + size])
            for offset, size in _gif_color_table_offsets(data)
        ):
            return None
        first, *later = _gif_transparency_indexes(data)
    except (IndexError, ValueError):
        return None
    if first is None or all(index == first for index in later):
        return None
    # Where Pillow clears a frame that has no transparent entry it paints
    # the background entry. With no global color table that entry is 0,
    # and nothing tells it from what a frame painted with a clear level 0
    if not first and not data[10] & 0x80:
        return None
    return first


@contextmanager
def _gif_palette_frames(data):
    # Pillow decodes every frame after the first as RGB. Frames sharing the
    # global palette can stay palette images instead, composited on one
    # palette canvas, but that canvas is tagged with the first frame's
    # transparent index: a later frame that changes or drops it paints the
    # entry as an opaque color, which would then render transparent.
    previous = GifImagePlugin.LOADING_STRATEGY
    tables_fit = _gif_tables_fit_a_palette_canvas(data)
    if tables_fit and _gif_frames_share_transparency(data):
        GifImagePlugin.LOADING_STRATEGY = (
            GifImagePlugin.LoadingStrategy.RGB_AFTER_DIFFERENT_PALETTE_ONLY
        )
    try:
        yield
    finally:
        GifImagePlugin.LOADING_STRATEGY = previous


def _to_convertible_mode(image):
    image = to_8_bits(image)
    between = _MODES_IN_BETWEEN.get(image.mode)

    return image.convert(between) if between else image


def _to_rgba(image):
    return _to_convertible_mode(image).convert("RGBA")


def _with_exif_header(exif):
    if not isinstance(exif, bytes):
        # Pillow hands the iTXt or zTXt chunk of a PNG named "exif" as text
        return None

    # Pillow hands the EXIF of a WebP, an AVIF or a HEIF as the file stores
    # it, for a WebP most often a bare TIFF block. Neither the orientation
    # editor nor the JPEG writer takes that for EXIF.
    if exif.startswith((b"II", b"MM")):
        return EXIF_HEADER + exif

    return exif


def _without_exif_header(exif):
    if exif and exif.startswith(EXIF_HEADER):
        return exif[len(EXIF_HEADER) :]

    return exif


def _without_xmp_orientation(xmp):
    pattern = (
        r'tiff:Orientation="[0-9]"|<tiff:Orientation>[0-9]</tiff:Orientation>'
    )
    if isinstance(xmp, str):
        return sub(pattern, "", xmp)
    if isinstance(xmp, bytes):
        return sub(pattern.encode(), b"", xmp)

    return xmp


class Engine(BaseEngine):
    def __init__(self, context):
        # BaseEngine.__init__ assigns self.image, whose setter reads these.
        self._image = None
        self._webp_durations = None
        super().__init__(context)
        self.subsampling = None
        self.qtables = None
        self.original_mode = None
        self.deep_colorkey = False
        self.exif = None
        self.iptc = None
        self._webp_loop = 0
        self._colorkey = None
        self._colorkey_is_intact = False
        self.frame_durations = []

        try:
            if self.context.config.MAX_PIXELS is None or int(
                self.context.config.MAX_PIXELS
            ):
                Image.MAX_IMAGE_PIXELS = self.context.config.MAX_PIXELS
        except (AttributeError, TypeError, ValueError):  # invalid type
            logger.info(
                "MAX_PIXELS config variable set to invalid type. Has to be int on None"
            )

        jxl.claim_only_jxl()

    def gen_image(self, size, color):
        if color == "transparent":
            color = None
        elif color == "auto":
            color = Filter.get_median_color(self.context.modules)
            color = f"#{color}"

        img = Image.new("RGBA", size, color)

        return img

    # Trim, detectors and the engines that filters load for overlays work
    # on this engine's image rather than on the frame engines, so an
    # animated WebP exposes its transformed first frame instead of the
    # decoded one the wrapped operations leave behind.
    @property
    def image(self):
        if self._is_animated_webp():
            return self.frame_engines()[0].image
        return self._image

    @image.setter
    def image(self, image):
        if self._is_animated_webp():
            self.frame_engines()[0].image = image
        else:
            self._image = image

    def _is_animated_webp(self):
        return self._webp_durations is not None and self.is_multiple()

    def wrap(self, multiple_engine):
        read = self.read
        super().wrap(multiple_engine)
        if self._webp_durations is not None:
            # Use the regular encoder for WebP quality and metadata options.
            # Keep the existing read_multiple contract for other engines/GIFs.
            self.read = read
            self.rotate = multiple_engine.do_many("rotate")
            for frame_engine in multiple_engine.frame_engines:
                frame_engine.icc_profile = self.icc_profile
                frame_engine.exif = self.exif

    def extract_cover(self):
        if not self.is_multiple():
            return

        cover = self.frame_engines()[0].image
        self.multiple_engine = None
        self._webp_durations = None
        # wrap() set these on the instance, over the methods of the class
        # that work on a single image
        for wrapped in (
            "resize",
            "crop",
            "flip_vertically",
            "flip_horizontally",
            "rotate",
            "read",
        ):
            vars(self).pop(wrapped, None)
        self.image = cover
        self.frame_count = 1

    def reorientate(self, override_exif=True):
        source_exif = self.exif
        super().reorientate(override_exif)
        if self._webp_durations is not None:
            for frame_engine in self.frame_engines():
                frame_engine.exif = self.exif

        if self.exif == source_exif:
            return

        # pillow-heif and pillow-avif-plugin store the EXIF they find in the
        # image when they are given none, and pillow-heif reads the
        # orientation from the XMP it finds there too: either one would turn
        # the pixels that were just rotated once more
        engines = self.frame_engines() if self.is_multiple() else [self]
        for engine in engines:
            info = engine.image.info
            if "exif" in info:
                info["exif"] = self.exif
            for name in ("xmp", "XML:com.adobe.xmp"):
                if name in info:
                    info[name] = _without_xmp_orientation(info[name])

    def load(self, buffer, extension):
        super().load(buffer, extension)
        image = self.image
        self._colorkey = None
        # A palette has no colorkey: its transparency has always become an
        # alpha channel before a resize, and black in a JPEG
        self._colorkey_is_intact = (
            isinstance(image, Image.Image)
            and image.mode != "P"
            and "transparency" in image.info
        )

    def _open_image(self, buffer):
        if not jxl.is_jxl(buffer):
            return Image.open(BytesIO(buffer))

        if pillow_jxl is not None:
            pillow_jxl.JpegXLImagePlugin.DECODE_THREADS = jxl.codec_threads(
                self.context.config.JXL_THREADS
            )

        return jxl.open_image(buffer)

    def create_image(self, buffer):
        try:
            img = self._open_image(buffer)
        except DECOMPRESSION_BOMB_EXCEPTIONS as error:
            logger.warning("[PILEngine] create_image failed: %s", error)

            return None
        self.icc_profile = img.info.get("icc_profile")
        self.exif = _with_exif_header(img.info.get("exif"))
        self.original_mode = img.mode

        if img.mode == "LAB":
            # No writer stores LAB and Pillow converts it to sRGB, which the
            # profile of the source does not describe
            self.icc_profile = None

        if img.mode == "1" and "transparency" in img.info:
            # Pillow before 12.1 keeps the tRNS sample of a 1-bit PNG as
            # read (0 or 1) while the pixels are 0 or 255, so convert()
            # never matched a white colorkey; 12.1 reads it as 0 or 255
            # (python-pillow/Pillow#9282)
            img.info["transparency"] = 255 if img.info["transparency"] else 0

        # Pillow reads a 16-bit RGB PNG as 8-bit and keeps its colorkey in
        # 16 bits, which convert() would match against the 8-bit pixels
        self.deep_colorkey = img.format == "PNG" and any(
            tile[-1] == "RGB;16B" for tile in img.tile
        )

        if self.context.config.PRESERVE_IPTC_INFO:
            jpegiptc_object = JpegIPTC()
            jpegiptc_object.load_from_binarydata(buffer)
            self.iptc = jpegiptc_object.get_raw_iptc()

        if hasattr(img, "layer"):
            self.subsampling = JpegImagePlugin.get_sampling(img)
            if self.subsampling == -1:  # n/a for this file
                self.subsampling = None

        self.qtables = getattr(img, "quantization", None)
        self._drop_damaged_transparency_table(img)

        if self._can_animate_webp(img):
            # copy() loads each WebP frame before copying its duration, which
            # Pillow populates lazily. Keep full color and alpha, not a palette.
            frames = [frame.copy() for frame in ImageSequence.Iterator(img)]
            self._webp_durations = [frame.info["duration"] for frame in frames]
            self._webp_loop = img.info.get("loop", 0)
            self.frame_count = len(frames)
            return frames

        if (
            self.context.config.ALLOW_ANIMATED_GIFS
            and self.extension == ".gif"
        ):
            frames = self._gif_frames(img, buffer)
            self._give_gray_frames_a_palette(frames, buffer)
            img.seek(0)
            self.frame_count = len(frames)
            self.frame_durations = [
                frame.info.get("duration", 80) for frame in frames
            ]

            return frames

        if self.extension == ".gif":
            self._drop_gray_frame_palette(img)
            self._pad_palettes([img])

        return img

    @staticmethod
    def _drop_gray_frame_palette(img):
        # Pillow gives the global palette to a first frame it reads no
        # palette for. Loading then leaves palette pixels under a mode
        # that says gray, which no conversion or resize takes. A seek back
        # to this frame, the one behind is_animated and n_frames included,
        # brings the palette again
        if img.mode == "L":
            img.palette = None

    @staticmethod
    def _pad_palettes(frames):
        # A GIF frame can use an index past its color table. Pillow shows
        # it black, but its writers keep the index as it is: the GIF one
        # takes the first such index for the transparent entry of the
        # pixels a frame leaves as they were, and the PNG one cuts it to
        # the bits the palette needs, or leaves it without a color, where
        # Chromium shows the last one of the palette. Frames of one palette
        # get the same entries, or an animated PNG could not hold them
        # with a palette. A GIF with no color table, or with one that is
        # a gray ramp, is read with no palette, so an index past the table
        # still shows the gray of its value. A palette with alpha comes
        # from quantization, which leaves no index without an entry, and
        # putpalette() would drop the alpha
        indexed = [
            frame
            for frame in frames
            if frame.mode == "P" and frame.palette.mode == "RGB"
        ]
        highest = {}
        for frame in indexed:
            palette = tuple(frame.getpalette())
            highest[palette] = max(
                highest.get(palette, 0), frame.getextrema()[1]
            )

        for frame in indexed:
            palette = frame.getpalette()
            missing = highest[tuple(palette)] + 1 - len(palette) // 3
            if missing > 0:
                frame.putpalette(palette + [0] * 3 * missing)

    @staticmethod
    def _gif_frames(img, data, convert=None):
        # Chromium draws the frames on the logical screen, enlarged to the
        # first frame when that one leaves it, and clips the others
        size = img.size
        enlarged = _gif_on_a_screen_for_every_frame(data)
        if enlarged is not data:
            img = Image.open(BytesIO(enlarged))
        frames = []
        gray_canvas = (
            not convert and _gif_gray_canvas_clear_level(data) is not None
        )
        with _gif_palette_frames(data):
            for frame in ImageSequence.Iterator(img):
                if frame.size != size:
                    frame = frame.crop((0, 0, *size))
                if convert:
                    frames.append(convert(frame))
                elif gray_canvas and frame.mode == "L":
                    # Left in L for _give_gray_frames_a_palette(): in a
                    # palette frame, what was painted with the clear
                    # level and the clear pixels are one entry
                    frames.append(frame.copy())
                else:
                    # A frame with its own palette decodes as RGB, and
                    # convert("P") would dither it to the web palette
                    frames.append(
                        frame.convert("P", palette=Image.Palette.ADAPTIVE)
                    )
                # Pillow keeps a frame's disposal method for the frames
                # after it that set none, and a frame that sets none
                # stays on the canvas
                img.disposal_method = 0

        Engine._pad_palettes(frames)

        return frames

    def _can_animate_webp(self, img):
        if not (
            self.extension == ".webp"
            and self.context.config.ALLOW_ANIMATED_WEBP
            and getattr(img, "is_animated", False)
        ):
            return False

        # Every frame decodes to a full RGBA canvas, while Pillow only holds
        # a single canvas to the MAX_PIXELS limit.
        pixels = img.n_frames * img.width * img.height
        if Image.MAX_IMAGE_PIXELS and pixels > Image.MAX_IMAGE_PIXELS:
            logger.warning(
                "[PILEngine] animated WebP frames hold %d pixels, over the "
                "MAX_PIXELS limit; using its first frame",
                pixels,
            )
            return False

        return True

    def _give_gray_frames_a_palette(self, frames, data):
        # When Pillow reads no palette for the first frame, it decodes a
        # later one that has a color table onto the same L canvas. The PNG
        # and HEIF writers do not see the transparent entry of an L frame.
        # _gif_frames() leaves in L the frames of a GIF with no palette
        # at all when one of them may have painted with the clear level
        clear = None
        opaque = iter(())
        if any(
            frame.mode == "L" and "transparency" in frame.info
            for frame in frames
        ):
            clear = _gif_gray_canvas_clear_level(data)
            opaque = iter(
                self._gif_opaque_pixels(data)
                if clear is None
                else self._gif_pixels_painted_with(clear, data)
            )
        for index, frame in enumerate(frames):
            alpha = next(opaque, None)
            if frame.mode != "L":
                continue
            palette = bytearray(ImagePalette.wedge().palette)
            told = alpha is not None and self._tell_gray_from_clear(
                frame, alpha, palette
            )
            if told or clear is None:
                frame.putpalette(palette)
            else:
                # In a GIF with no palette, a frame that painted nothing
                # with the clear level stays the palette frame it has
                # always been
                frames[index] = frame.convert(
                    "P", palette=Image.Palette.ADAPTIVE
                )

    def _gif_opaque_pixels(self, data):
        # That canvas marks its clear pixels with the transparent entry of
        # the first frame, and a later frame may paint with the same entry.
        # With a palette for every frame Pillow composes them with an alpha
        # channel, which tells the two apart
        try:
            palettes = _gif_with_a_palette_for_every_frame(data)
            with Image.open(BytesIO(palettes)) as img:
                frames = self._gif_frames(img, palettes)
        except (IndexError, ValueError, OSError):
            return []

        return [frame.convert("RGBA").getchannel("A") for frame in frames]

    def _gif_pixels_painted_with(self, level, data):
        # In a GIF with no palette for any frame the colors of that second
        # decode are the grays of the entries, so they also tell what a
        # frame painted with the clear level from what Pillow painted when
        # it cleared a frame: the background entry, moved away from it here
        try:
            palettes = _gif_with_whole_gray_ramps(data)
            palettes = (
                palettes[:11] + bytes([0 if level else 1]) + palettes[12:]
            )
            with Image.open(BytesIO(palettes)) as img:
                return self._gif_frames(
                    img, palettes, partial(self._painted_with, level)
                )
        except (IndexError, ValueError, OSError):
            return []

    @staticmethod
    def _painted_with(level, frame):
        # Green, because the first entry of a table got some red to be read
        # as a palette
        _, green, _, alpha = frame.copy().convert("RGBA").split()

        return ImageChops.darker(
            alpha, green.point(lambda value: 255 * (value == level))
        )

    @staticmethod
    def _tell_gray_from_clear(frame, opaque, palette):
        clear = frame.info.get("transparency")
        painted = ImageChops.darker(
            frame.point(lambda level: 255 * (level == clear)), opaque
        )
        if not painted.getbbox():
            return False

        free = next(
            (
                level
                for level, used in enumerate(frame.histogram())
                if not used
            ),
            None,
        )
        if free is None:
            return False

        frame.paste(free, mask=painted)
        palette[free * 3 : free * 3 + 3] = [clear] * 3

        return True

    def get_exif_copyright(self):
        exif = self.image.info.get("exif")

        try:
            return keep_tags(exif, KEEP_EXIF_COPYRIGHT_TAGS)
        except Exception:  # pylint: disable=broad-except
            # EXIF that cannot be read is kept whole, as it has been since
            # 7.4.4, when it is bytes: no writer takes the text that a PNG
            # can have for EXIF
            return _with_exif_header(exif)

    def get_resize_filter(self):
        config = self.context.config
        resample = (
            config.PILLOW_RESAMPLING_FILTER
            if config.PILLOW_RESAMPLING_FILTER is not None
            else "LANCZOS"
        )

        available = {
            "LANCZOS": Image.Resampling.LANCZOS,
            "NEAREST": Image.Resampling.NEAREST,
            "BILINEAR": Image.Resampling.BILINEAR,
            "BICUBIC": Image.Resampling.BICUBIC,
            "HAMMING": Image.Resampling.HAMMING,
        }

        return available.get(resample.upper(), Image.Resampling.LANCZOS)

    def draw_rectangle(self, x, y, width, height):
        # Nasty retry if the image is loaded for the first time and it's truncated
        try:
            draw_image = ImageDraw.Draw(self.image)
        except IOError:
            draw_image = ImageDraw.Draw(self.image)
        draw_image.rectangle([x, y, x + width, y + height])

        del draw_image

    def resize(self, width, height):
        # Indexed color modes (such as 1 and P) will be forced to use a
        # nearest neighbor resampling algorithm. So we convert them to
        # RGB(A) mode before resizing to avoid nasty scaling artifacts.

        if "transparency" in self.image.info:
            # No mode holds 16-bit samples next to an alpha channel, so a
            # colorkey that has to survive the resampling takes a 16-bit
            # image down to 8 bits
            self.image = to_8_bits(self.image)

        if self.image.mode in ["1", "P"]:
            logger.debug(
                "converting image from 8-bit/1-bit palette to 32-bit RGB(A) for resize"
            )

            if self.image.mode == "1":
                target_mode = (
                    "RGBA" if "transparency" in self.image.info else "RGB"
                )
            else:
                # convert() figures out RGB or RGBA based on palette used
                target_mode = None
            self.image = self.image.convert(mode=target_mode)
        elif self.image.mode == "PA":
            # Pillow resamples the palette indexes of PA as if they were
            # samples, which scrambles the colors
            self.image = self.image.convert("RGBA")
        elif (
            self.image.mode in ["L", "RGB"]
            and "transparency" in self.image.info
        ):
            # Resampling blends a tRNS colorkey into its neighbours, so
            # promote it to an alpha channel that gets resampled with the
            # pixels
            self.image = self.image.convert(
                "LA" if self.image.mode == "L" else "RGBA"
            )

        self.image = to_little_endian(self.image)
        size = (int(width), int(height))
        # Tell image loader what target size we want (only JPG for a moment)
        self.image.draft(None, size)

        self._keep_colorkey()
        resample = self.get_resize_filter()
        self.image = self.image.resize(size, resample)

    def _keep_colorkey(self):
        # The first resampling clears the color a colorkey left under the
        # transparent pixels, and JPEG, with no alpha channel, has to show it
        if not self._colorkey_is_intact:
            return

        self._colorkey_is_intact = False

        if self.image.mode not in ("LA", "RGBA"):
            return

        transparent = self.image.getchannel("A").point(
            lambda alpha: 255 * (alpha == 0)
        )

        if transparent.getbbox():
            # Read from the pixels, as trim or a filter may have turned the
            # colorkey into alpha, and changed its color, before this resize
            color = ImageStat.Stat(self.image, transparent).median
            self._colorkey = Image.new(self.image.mode, (1, 1), tuple(color))

    def _rgb_over_colorkey(self):
        image = self.image.convert("RGB")
        if self._colorkey is not None and self.image.mode in ("LA", "RGBA"):
            image.paste(
                self._colorkey.convert("RGB").getpixel((0, 0)),
                mask=ImageChops.invert(self.image.getchannel("A")),
            )

        return image

    def _colorkey_alpha_for_gif(self, image, extension):
        # A GIF has no partial alpha, and clears little more than the
        # fully transparent pixels of an image that has it. So the alpha
        # that a resize made of the colorkey of a 1-bit source goes back to
        # 1 bit first, dithered as the pixels of such a source are, and
        # with it the alpha a filter added, since the channel is one. A
        # palette source has no colorkey
        if (
            extension != ".gif"
            or self._colorkey is None
            or image.mode not in ("LA", "RGBA")
        ):
            return image

        image = image.copy()
        image.putalpha(image.getchannel("A").convert("1"))

        return image

    def crop(self, left, top, right, bottom):
        self.image = self.image.crop(
            (int(left), int(top), int(right), int(bottom))
        )

    def rotate(self, degrees):
        # PIL rotates counter clockwise

        if degrees == 90:
            self.image = self.image.transpose(Image.Transpose.ROTATE_90)
        elif degrees == 180:
            self.image = self.image.transpose(Image.Transpose.ROTATE_180)
        elif degrees == 270:
            self.image = self.image.transpose(Image.Transpose.ROTATE_270)
        else:
            self.image = self.image.rotate(degrees, expand=1)

    def flip_vertically(self):
        self.image = self.image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)

    def flip_horizontally(self):
        self.image = self.image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    def get_default_extension(self):
        # extension is not present => force JPEG or PNG

        if self.image.mode in ["P", "RGBA", "LA"]:
            return ".png"

        return ".jpeg"

    @staticmethod
    def _preserve_gif_transparency(quantized, unquantized):
        if unquantized.mode != "RGBA":
            return

        # Not the first palette entry with no alpha, the one Pillow's GIF
        # writer takes: the octree averages the transparent pixels with the
        # faint ones of a color next to theirs, so their entry can keep
        # some alpha while unused padding has none
        transparent = unquantized.getchannel("A").point(
            lambda alpha: 255 if alpha == 0 else 0
        )
        histogram = quantized.histogram(transparent)
        most_common = max(histogram)

        if most_common:
            quantized.info["transparency"] = histogram.index(most_common)

    @staticmethod
    def _drop_damaged_transparency_table(image):
        # A palette has at most 256 entries, so a table with more is damaged
        # and Chromium ignores it whole. Pillow keeps it, as an index past
        # the palette when a single entry is clear, and raises when it
        # applies either
        table = image.info.get("transparency")
        too_long = isinstance(table, bytes) and len(table) > 256
        past_the_palette = isinstance(table, int) and table > 255
        if image.mode == "P" and (too_long or past_the_palette):
            del image.info["transparency"]

    @staticmethod
    def _with_one_transparent_entry(image):
        # Pillow finds a table that comes after the pixels as it decodes them
        image.load()
        alphas = image.info.get("transparency")
        if image.mode != "P" or not isinstance(alphas, bytes):
            return image

        # A palette PNG can give every entry an alpha of its own, which
        # Pillow hands over as bytes. A GIF has one transparent entry and
        # no partial alpha, and Pillow's GIF writer takes the bytes for the
        # index of that entry: it raises, or drops the transparency when it
        # also trims the palette. So the pixels of every fully transparent
        # entry go to the first of them, and a partly transparent entry
        # turns opaque
        clear = [index for index, alpha in enumerate(alphas) if alpha == 0]
        if not clear:
            del image.info["transparency"]
            return image

        image = image.point(
            [clear[0] if index in clear else index for index in range(256)]
        )
        image.info["transparency"] = clear[0]

        return image

    @staticmethod
    def _gif_frame(image):
        if image.mode == "LA":
            # Pillow's GIF writer flattens LA to L, but picks the
            # transparent palette entry out of RGBA
            return Engine._with_source_grays(
                image, Engine._gif_frame(image.convert("RGBA"))
            )

        # Quantized as Pillow's GIF writer would, so the palette and the
        # transparent pixels of each frame are known before writing
        if Image.getmodebase(image.mode) == "RGB":
            unquantized = image
            image = image.convert("P", palette=Image.Palette.ADAPTIVE)
            Engine._preserve_gif_transparency(image, unquantized)

        # The writer marks the transparent palette entry only on the frames
        # it quantizes itself, not on those create_image() quantized from
        # RGBA, so they would lose their transparency
        Engine._mark_transparent_entry(image)

        return image

    @staticmethod
    def _mark_transparent_entry(image):
        if (
            image.mode == "P"
            and "transparency" not in image.info
            and image.palette.mode == "RGBA"
        ):
            for rgba, index in image.palette.colors.items():
                if rgba[3] == 0:
                    image.info["transparency"] = index
                    break

    @staticmethod
    def _spread_first_pixel(image, mask):
        box = mask.getbbox()
        if box:
            top = box[1]
            left = mask.crop((0, top, mask.width, top + 1)).getbbox()[0]
            image.paste(image.getpixel((left, top)), mask=mask)

    @staticmethod
    def _with_one_hidden_color(image):
        # A pixel with no alpha shows no color, so all of them take the
        # color of the first one, as they do in Pillow's octree
        image = image.copy()
        hidden = image.getchannel("A").point(lambda level: 0 if level else 255)
        Engine._spread_first_pixel(image, hidden)

        return image

    @staticmethod
    def _info_without_transparency(image):
        return {
            key: value
            for key, value in image.info.items()
            if key != "transparency"
        }

    @staticmethod
    def _exact_palette(image):
        if image.mode != "RGBA":
            return None

        # Pillow's fast octree, its default for an image with alpha, merges
        # neighbor colors even when the palette has room for all of them.
        # When it has, the image is its own palette
        exact = Engine._with_one_hidden_color(image)
        entries = exact.getcolors(256)
        if entries is None:
            return None

        # The median cut takes no alpha, and is exact when the colors fit:
        # first the colors, then each color with its alpha
        colors = exact.convert("RGB").quantize(256, Image.Quantize.MEDIANCUT)
        alpha = exact.getchannel("A")
        pairs = Image.merge(
            "RGB", (Engine._palette_indexes(colors), alpha, alpha)
        ).quantize(256, Image.Quantize.MEDIANCUT)
        color_of = colors.getpalette()
        pair_of = pairs.getpalette()
        palette = []
        for entry in range(len(entries)):
            color, level = pair_of[entry * 3 : entry * 3 + 2]
            palette += color_of[color * 3 : color * 3 + 3] + [level]
        pairs.putpalette(palette, "RGBA")
        # The palette holds the alpha now: a transparency left in info would
        # take its place in the PNG writer
        pairs.info = Engine._info_without_transparency(image)

        return pairs

    @staticmethod
    def _exact_gif_palette(image, quantized):
        if image.mode != "RGBA":
            return None

        # The quantized image still says which pixels are transparent, and
        # every other one is drawn whatever its alpha, so one median cut of
        # the drawn colors and an entry for the transparent pixels are enough
        exact = Engine._with_one_hidden_color(image)
        transparency = quantized.info.get("transparency")
        cleared = Engine._palette_indexes(quantized).point(
            lambda index: 255 if index == transparency else 0
        )
        exact.putalpha(cleared.point(lambda clear: 255 - clear))
        Engine._spread_first_pixel(exact, cleared)
        entries = exact.getcolors(256)
        if entries is None:
            return None

        drawn = [color[:3] for _, color in entries if color[3]]
        under = [color[:3] for _, color in entries if not color[3]]
        colors = exact.convert("RGB")
        if under:
            colors.paste((drawn or under)[0], mask=cleared)
        frame = colors.quantize(256, Image.Quantize.MEDIANCUT)
        frame.info = Engine._info_without_transparency(image)
        if under:
            entry = len(drawn)
            palette = frame.getpalette()[: entry * 3]
            frame.paste(entry, mask=cleared)
            frame.putpalette(palette + list(under[0]))
            frame.info["transparency"] = entry

        return frame

    @staticmethod
    def _with_source_grays(source, quantized):
        if source.mode != "LA":
            return quantized

        # Pillow's octree quantizer, the one its GIF writer applies to RGBA,
        # averages every 16 levels of gray into one palette entry. A gray
        # image is its own palette, so the quantized one only says which
        # pixels are transparent
        transparency = quantized.info.get("transparency")
        cleared = Engine._palette_indexes(quantized).point(
            lambda index: 255 if index == transparency else 0
        )
        frame = source.getchannel("L")
        palette = [gray for gray in range(256) for _ in range(3)]
        if cleared.getextrema()[1]:
            hidden = frame.histogram(cleared)
            counts = [
                every - under
                for every, under in zip(frame.histogram(), hidden)
            ]
            # The entry of a gray that no visible pixel has. When they have
            # all 256, the rarest one is drawn as its neighbor
            entry = min(range(256), key=counts.__getitem__)
            neighbor = entry - 1 if entry else 1
            frame = frame.point(
                lambda gray: neighbor if gray == entry else gray
            )
            frame.paste(entry, mask=cleared)
            frame.info["transparency"] = entry
            # The gray most of the cleared pixels have, for whoever flattens
            # the GIF, yet not a gray: Pillow's GIF writer compares frames
            # of equal palettes by index alone and drops a repeated one, so
            # no palette without a transparent entry may equal this one
            under = max(range(256), key=hidden.__getitem__)
            palette[entry * 3 : entry * 3 + 3] = [under, under, under ^ 1]
        frame.putpalette(palette)

        return frame

    @staticmethod
    def _with_source_colors(source, unquantized, quantized):
        if source.mode == "LA":
            return Engine._with_source_grays(source, quantized)

        return Engine._exact_gif_palette(unquantized, quantized) or quantized

    @staticmethod
    def _apply_transparent_entry(image):
        transparency = image.info.get("transparency")
        if image.mode != "P" or not isinstance(transparency, int):
            return

        # Not apply_transparency(), which raises for an entry past the
        # palette: a GIF can name a transparent one past its color table
        palette = image.getpalette("RGBA")
        palette += [0, 0, 0, 255] * (transparency + 1 - len(palette) // 4)
        palette[transparency * 4 + 3] = 0
        image.putpalette(palette, "RGBA")

    @staticmethod
    def _lacks_background_entry(image):
        background = image.info.get("background")
        palette = image.getpalette()
        return (
            isinstance(background, int)
            and bool(palette)
            and background * 3 >= len(palette)
        )

    @staticmethod
    def _frames_for_one_palette(images):
        # An animated PNG holds a single palette, and Pillow before 13
        # writes every frame with the first one's, so frames that do not
        # share a palette and a transparent entry go in full color. Pillow
        # 13 converts frames of different palettes by itself and writes
        # the same file, so there this costs one more copy of them. It
        # runs on every version anyway, to keep a single path under test
        if any(image.mode != "P" for image in images):
            # Pillow pops the mode of the file from a set, so whether L or
            # LA wins, and with it the transparency, varies by process
            if {image.mode for image in images} == {"L", "LA"}:
                return [image.convert("LA") for image in images]

            return images

        palettes = {
            (tuple(image.getpalette("RGBA")), image.info.get("transparency"))
            for image in images
        }
        if len(palettes) == 1:
            return images

        transparent = any(image.has_transparency_data for image in images)
        mode = "RGBA" if transparent else "RGB"

        # convert() rewrites the palette of the image it is called on
        return [image.copy().convert(mode) for image in images]

    @staticmethod
    def _palette_indexes(frame):
        return Image.frombytes("L", frame.size, frame.tobytes())

    def _transparent_pixels(self, frame):
        transparency = frame.info.get("transparency")
        if frame.mode != "P" or transparency is None:
            return None

        return self._palette_indexes(frame).point(
            lambda index: 255 if index == transparency else 0
        )

    def _clears_pixels(self, frames):
        previous = None
        for position, frame in enumerate(frames):
            transparent = self._transparent_pixels(frame)
            if position and transparent is not None:
                visible = (
                    None
                    if previous is None
                    else previous.point(lambda value: 255 - value)
                )
                if transparent.histogram(mask=visible)[255]:
                    return True
            previous = transparent

        return False

    @staticmethod
    def _unused_gif_color(frames):
        used_colors = set()
        for frame in frames:
            if frame.mode == "P":
                palette = frame.getpalette()
                used_colors.update(
                    zip(palette[::3], palette[1::3], palette[2::3])
                )
            else:
                used_colors.update((gray,) * 3 for gray in range(256))
        return next(
            color
            for color in product(range(256), repeat=3)
            if color not in used_colors
        )

    def _disposable_gif_frames(self, frames):
        # Pillow crops every frame after a disposed one to what differs from
        # a background painted with the first frame's transparent entry, so
        # a visible pixel of that color at the edge is cropped away, and
        # its palette optimization renumbers that entry without repainting
        # the background. Decoders other than browsers also restore a
        # disposed frame to transparent only when it has a transparent
        # entry, which that optimization drops when no pixel uses it. So
        # the palettes are trimmed here instead, and every transparent
        # entry gets a color that no frame uses. They stay RGB, since an
        # RGBA one in the first frame makes Pillow 11.0 raise "invalid
        # palette size".
        unused_color = self._unused_gif_color(frames)

        disposable = []
        for frame_number, frame in enumerate(frames):
            if frame.mode != "P":
                disposable.append(frame)
                continue

            palette = frame.getpalette()
            counts = frame.histogram()
            used = [index for index, count in enumerate(counts) if count]
            transparency = frame.info.get("transparency")
            # A frame that uses all 256 entries has none left for a
            # transparent one, so its rarest color is folded into the
            # nearest.
            folded = None
            if transparency not in used and len(used) == 256:
                folded = min(used, key=counts.__getitem__)
                used.remove(folded)
            colors = [palette[index * 3 : index * 3 + 3] for index in used]

            positions = [0] * 256
            for position, index in enumerate(used):
                positions[index] = position
            if folded is not None:
                rarest = palette[folded * 3 : folded * 3 + 3]
                positions[folded] = min(
                    (
                        sum((a - b) ** 2 for a, b in zip(color, rarest)),
                        position,
                    )
                    for position, color in enumerate(colors)
                )[1]

            if transparency in used:
                transparency = used.index(transparency)
            else:
                transparency = len(used)
                colors.append(None)
            colors[transparency] = unused_color
            # Pillow 13.0 and earlier write a second GIF header, which
            # browsers and gifsicle stop at, before a frame that matches the
            # background they paint with the first frame's transparent entry
            # (python-pillow/Pillow#10692 fixes it upstream). When the first
            # frame has a palette, only an entirely transparent frame with
            # that palette does, so an entirely transparent first frame gets
            # a palette no other frame can have.
            if frame_number == 0 and len(colors) == 1:
                colors.append(unused_color)

            trimmed = self._palette_indexes(frame).point(positions)
            trimmed.putpalette([value for color in colors for value in color])
            trimmed.info.update(frame.info)
            trimmed.info["transparency"] = transparency
            disposable.append(trimmed)

        return disposable

    # TODO: Refactor this
    def read(  # noqa
        self, extension=None, quality=None
    ):  # noqa pylint: disable=too-many-statements,too-many-branches
        # returns image buffer in byte format.

        if self._webp_durations is not None:
            first_frame = self.frame_engines()[0]
            self.icc_profile = first_frame.icc_profile
            self.exif = first_frame.exif

        img_buffer = BytesIO()
        requested_extension = self._encodable_extension(
            extension or self.extension
        )

        if requested_extension == ".jxl" and not jxl.can_encode():
            requested_extension = (
                self.extension
                if self.extension != ".jxl"
                else self.get_default_extension()
            )
            logger.warning(
                "[PILEngine] JPEG XL encoding unavailable, defaulting to %s",
                requested_extension,
            )

        # 1 and P mode images will be much smaller if converted back to
        # their original mode. So let's do that after resizing. Get $$.

        if (
            self.context.config.PILLOW_PRESERVE_INDEXED_MODE
            and requested_extension in [None, ".png", ".gif"]
            and self.original_mode in ["P", "1"]
            # A palette image is indexed already, and it is what this block
            # makes of a 1-bit source with alpha: quantizing it again, on a
            # second read(), would drop the alpha that its palette holds
            and self.image.mode not in (self.original_mode, "P")
        ):
            # A 1-bit source that picked up alpha, from a tRNS colorkey
            # promoted in resize() or from a filter, cannot go back to
            # "1", so it is quantized like a palette source
            if (
                self.original_mode == "1"
                and not self.image.has_transparency_data
            ):
                self.image = self.image.convert("1")
            else:
                self.image = self._colorkey_alpha_for_gif(
                    self.image, requested_extension
                )
                # quantize() only takes L, P, RGB and RGBA, and rejects
                # every other mode with "image has wrong mode". Filters are
                # pluggable and can leave any of them behind: grayscale(),
                # for one, leaves images carrying alpha in LA mode.
                source = self.image
                if self.image.mode not in ("L", "P", "RGB", "RGBA"):
                    self.image = self.image.convert("RGBA")

                # libimagequant might not be enabled on compile time
                # but it's better than default octree for RGBA images
                quantize_method = (
                    Image.Quantize.LIBIMAGEQUANT
                    if pillow_features.check("libimagequant")
                    else None
                )
                unquantized = self.image
                self.image = self.image.quantize(method=quantize_method)

                if requested_extension == ".gif":
                    self._preserve_gif_transparency(self.image, unquantized)
                    self.image = self._with_source_colors(
                        source, unquantized, self.image
                    )
                else:
                    self.image = self._exact_palette(unquantized) or self.image

        ext = requested_extension or self.get_default_extension()

        if FORMATS.get(ext) not in ("PNG", "HEIF"):
            self.image = to_8_bits(self.image)

        if FORMATS.get(ext) in ("WEBP", "AVIF", "HEIF", "JXL"):
            self._promote_colorkey()

        if quality is None:
            quality = self.capped_quality(self.context.config.QUALITY)

        options = {"quality": quality}

        if ext in (".jpg", ".jpeg"):
            options["optimize"] = True

            if self.context.config.PROGRESSIVE_JPEG:
                # Can't simply set options['progressive'] to the value
                # of self.context.config.PROGRESSIVE_JPEG because save
                # operates on the presence of the key in **options, not
                # the value of that setting.
                options["progressive"] = True

            if self.image.mode != "RGB":
                self.image = self._rgb_over_colorkey()

            subsampling, qtables = self._jpeg_subsampling_and_qtables()

            if subsampling is not None:
                options["subsampling"] = subsampling

            if qtables is not None:
                options["qtables"] = qtables

            if qtables is not None or (
                subsampling is not None and quality == "keep"
            ):
                # Pillow scales the tables by the quality it gets, and writes
                # them as they are when it gets none. Its "keep" takes the
                # subsampling from the image, not from here
                del options["quality"]

        if (
            ext == ".png"
            and self.context.config.PNG_COMPRESSION_LEVEL is not None
        ):
            options["compress_level"] = (
                self.context.config.PNG_COMPRESSION_LEVEL
            )

        if ext == ".avif":
            options["codec"] = self.context.config.AVIF_CODEC
            if self.context.config.AVIF_SPEED:
                options["speed"] = self.context.config.AVIF_SPEED

            if options["codec"] == "svt":
                width, height = self.size
                # SVT-AV1 has limits on min and max image dimension. If the
                # image falls outside of those, use AVIF_CODEC_FALLBACK
                if not 64 <= width <= 4096 or not 64 <= height <= 4096:
                    options["codec"] = self.context.config.AVIF_CODEC_FALLBACK
                elif width % 2 or height % 2:
                    # SVT-AV1 requires width and height to be divisible by two
                    width = (width // 2) * 2
                    height = (height // 2) * 2
                    self.crop(0, 0, width, height)

            if options["quality"] == "keep":
                options.pop("quality")

            if self.image.mode not in ["RGB", "RGBA"]:
                if self.image.mode == "P":
                    mode = "RGBA"
                else:
                    # A lowercase "a" is alpha too, premultiplied
                    mode = "RGBA" if self.image.mode[-1] in "Aa" else "RGB"
                self.image = self.image.convert(mode)

            # Some AVIF decoders (most notably the one in Chrome) do not
            # display AVIF images if they have an embedded ICC profile with a
            # color space that doesn't match the image's mode (e.g. if the
            # mode is RGB but the profile is CMYK or GRAY).
            #
            # To address this issue we transform non-sRGB ICC profiles to sRGB
            # if we're encoding to AVIF.
            color_space = get_color_space(self.image)
            if color_space not in ("RGB", None):
                srgb_image = ensure_srgb(
                    self.image, srgb_profile=self.context.config.SRGB_PROFILE
                )
                if srgb_image:
                    self.image = srgb_image
                    self.icc_profile = srgb_image.info.get("icc_profile")

        if ext == ".jxl":
            config = self.context.config

            if config.PRESERVE_EXIF_INFO:
                # JPEG XL decoders show the image as the codestream orients
                # it, whatever the EXIF written next to it says
                self.exif = jxl.with_exif_header(self.exif)
                self.reorientate()

            options = jxl.encoder_options(
                options["quality"], config.JXL_EFFORT, config.JXL_THREADS
            )
            self.image = jxl.prepare_image(
                self.image, self.icc_profile, config.SRGB_PROFILE
            )
            self.icc_profile = None

        if self.icc_profile is not None:
            options["icc_profile"] = self.icc_profile

        if (
            self.context.config.PRESERVE_EXIF_COPYRIGHT_INFO is True
            and isinstance(self.image.info.get("exif"), bytes)
        ):
            exif_copyright = self.get_exif_copyright()
            if exif_copyright is not None:
                options["exif"] = exif_copyright

        if self.context.config.PRESERVE_EXIF_INFO:
            if self.exif is not None:
                options["exif"] = self.exif

        if ext == ".jxl" and options["exif"]:
            options["exif"] = jxl.exif_to_box(options["exif"])

        try:
            if ext == ".webp":
                if self._webp_durations is not None:
                    options.update(
                        save_all=True,
                        append_images=[
                            engine.image for engine in self.frame_engines()[1:]
                        ],
                        duration=self._webp_durations,
                        loop=self._webp_loop,
                    )
                    if "exif" in options:
                        # Pillow strips the header for a still WebP only
                        options["exif"] = _without_exif_header(options["exif"])
                if options["quality"] == 100:
                    logger.debug("webp quality is 100, using lossless instead")
                    options["lossless"] = True
                    options.pop("quality")
                elif options["quality"] == "keep":
                    options.pop("quality")

                if self.image.mode not in ["RGB", "RGBA"]:
                    keep_alpha = (
                        self.image.mode == "P"
                        or self.image.has_transparency_data
                    )
                    self.image = self.image.convert(
                        "RGBA" if keep_alpha else "RGB"
                    )

            image_format = FORMATS.get(
                ext, FORMATS[self.get_default_extension()]
            )

            if image_format in ("PNG", "GIF") and self.image.mode == "CMYK":
                self.image = self.image.convert("RGBA")

            writable_mode = WRITABLE_MODES.get(image_format, {}).get(
                self.image.mode
            )
            if writable_mode:
                self.image = self.image.convert(writable_mode)

            if image_format in ("PNG", "HEIF") and self.image.mode == "F":
                # Neither writer stores floats; L clamps to 0-255 like the
                # RGB conversion of the JPEG, WebP and AVIF outputs
                self.image = self.image.convert("L")

            if ext == ".gif" and self.image.mode in ("LA", "RGBA"):
                quantized = self._gif_frame(self.image)
                self.image = (
                    self._exact_gif_palette(self.image, quantized) or quantized
                )

            if (
                image_format == "PNG"
                and self.image.mode == "1"
                and self.image.info.get("transparency")
            ):
                # The engine keeps a white colorkey as the pixels are, 255,
                # and a 1-bit PNG holds it as 1. Pillow 13.0 and older write
                # the 255, a sample past the depth that Chromium matches to
                # no pixel (fixed in the writer by python-pillow/Pillow#10843)
                options["transparency"] = 1

            if image_format == "PNG" and self.image.mode == "I":
                # Pillow 12 and older clipped I to 16 bits on PNG save;
                # Pillow 13 refuses to write it
                self.image = self.image.convert("I;16")

            if image_format == "GIF":
                self.image = self._with_one_transparent_entry(self.image)

            if image_format == "HEIF":
                self.image = to_little_endian(self.image)

            if self.original_mode == "LAB":
                # Pillow tags what it converts from LAB with an sRGB profile
                # it makes on the spot, dated to the second, which the PNG,
                # AVIF and HEIF writers would take from the image
                self.image.info.pop("icc_profile", None)

            self.image.format = image_format
            self.image.save(img_buffer, self.image.format, **options)
        except IOError:
            if options.get("save_all"):
                # A static fallback would silently discard the animation.
                raise
            logger.exception(
                "Could not save as improved image, consider to increase ImageFile.MAXBLOCK"
            )
            self.image.save(img_buffer, FORMATS[ext])

        results = img_buffer.getvalue()
        img_buffer.close()
        self.extension = ext

        if self.context.config.PRESERVE_IPTC_INFO:
            jpegiptc_object_d = JpegIPTC()
            jpegiptc_object_d.load_from_binarydata(results)
            jpegiptc_object_d.set_raw_iptc(self.iptc)
            newresults = jpegiptc_object_d.dump()
            if newresults is not None:
                results = newresults

        return results

    def _jpeg_subsampling_and_qtables(self):
        subsampling = self.context.config.PILLOW_JPEG_SUBSAMPLING
        qtables = self.context.config.PILLOW_JPEG_QTABLES

        if subsampling is None and qtables is None:
            return None, None

        # Either setting keeps both from the source, unless the other one
        # names a value. A source that is not a JPEG has neither, and is
        # written as without the settings
        if subsampling in ("keep", None):
            subsampling = self.subsampling

        if qtables in ("keep", None):
            # The source chooses the ids of its tables, and Pillow only looks
            # for the ones that count up from 0
            qtables = [
                table for _, table in sorted((self.qtables or {}).items())
            ] or None

        return subsampling, qtables

    def _encodable_extension(self, extension):
        if extension in (".heic", ".heif") and not HAVE_HEIF:
            encoder = "HEIF"
        elif extension == ".avif" and not HAVE_AVIF:
            encoder = "AVIF"
        else:
            return extension

        logger.warning(
            "[PILEngine] %s encoding unavailable, defaulting to %s",
            encoder,
            self.extension,
        )

        return self.extension

    @staticmethod
    def _frame_with_alpha(image):
        # The writers of Pillow and pillow-avif-plugin all take the alpha
        # of a band or of a palette. Only some of them take the color that
        # a frame names in info, and none takes the one of an L or RGB frame
        if image.mode == "P":
            # With an alpha palette the writer converts the frame itself,
            # one at a time. RGBA copies would all be held at once
            image.putpalette(image.getpalette("RGBA"), "RGBA")

            return image

        if image.has_transparency_data and "transparency" not in image.info:
            return image

        return image.convert("RGBA")

    @staticmethod
    def _frames_for_one_alpha(images):
        # The first frame decides whether an AVIF has alpha: when it has
        # none, the writer drops the alpha of the others, and when it has
        # some, the writer refuses a frame without it
        if not any(image.has_transparency_data for image in images):
            return images

        return [Engine._frame_with_alpha(image) for image in images]

    def read_multiple(self, images, extension=None):
        extension = self._encodable_extension(extension)
        self.image.format = FORMATS.get(
            extension or self.extension, FORMATS[self.get_default_extension()]
        )
        options = {}
        if self.image.format == "GIF":
            images = [self._gif_frame(image) for image in images]
            # A GIF frame cannot clear what the previous one drew unless that
            # one is disposed of. Every frame here is a whole canvas, so
            # disposing of all of them is what keeps each one exact.
            if self._clears_pixels(images):
                images = self._disposable_gif_frames(images)
                options.update(disposal=2, optimize=False)
        elif self.image.format in ("WEBP", "AVIF", "HEIF"):
            # None of these holds a palette, and the writers that convert a
            # palette frame look for its transparency in different places:
            # pillow_heif only in info, the WebP writer of Pillow 10 and
            # pillow-avif-plugin 1.4.1 only in the palette. Each frame gets
            # both, which is cheaper than holding all of them as RGBA
            for image in images:
                self._mark_transparent_entry(image)
                self._apply_transparent_entry(image)
            # Pillow's WebP writer looks the background index of a GIF up
            # in the palette of the first frame and raises when it is not
            # there. The index is for the global color table, and that
            # palette can be another one (a table of the frame's own, or
            # the grays in use of a table of grays) or, in a broken file,
            # end before the index. An entry a palette lacks is black, as
            # in _apply_transparent_entry
            if self.image.format == "WEBP" and self._lacks_background_entry(
                images[0]
            ):
                options.update(background=(0, 0, 0, 255))
        elif self.image.format == "PNG":
            images = self._frames_for_one_palette(images)
        if self.image.format == "AVIF":
            images = self._frames_for_one_alpha(images)
        # fill(), background_color() and frame() replace each frame with a
        # new canvas, which has no duration of its own
        loaded_durations = chain(self.frame_durations, repeat(80))
        with BytesIO() as img_buffer:
            images[0].save(
                img_buffer,
                self.image.format,
                save_all=True,
                append_images=images[1:],
                duration=[
                    image.info.get("duration", loaded)
                    for image, loaded in zip(images, loaded_durations)
                ],
                loop=int(self.image.info.get("loop", 1)),
                **options,
            )
            return img_buffer.getvalue()

    @deprecated("Use image_data_as_rgb instead.")
    def get_image_data(self):
        return self.image.tobytes()

    def set_image_data(self, data):
        self.image.frombytes(data)

    @deprecated("Use image_data_as_rgb instead.")
    def get_image_mode(self):
        return self.image.mode

    def image_data_as_rgb(self, update_image=True):
        converted_image = to_8_bits(self.image)

        if converted_image.has_transparency_data:
            if converted_image.mode != "RGBA":
                converted_image = converted_image.convert("RGBA")
        elif converted_image.mode != "RGB":
            converted_image = converted_image.convert("RGB")

        if update_image:
            self.image = converted_image

        return converted_image.mode, converted_image.tobytes()

    def convert_to_grayscale(self, update_image=True, alpha=True):
        image = _to_convertible_mode(self.image)
        mode = "LA" if alpha and image.has_transparency_data else "L"
        if mode == "LA" and image.mode == "RGB":
            # Straight to LA, Pillow leaves the red sample of the colorkey
            # under the transparent pixels, not its gray
            image = image.convert("RGBA")
        image = image.convert(mode)

        if update_image:
            self.image = image
            if self._colorkey is not None:
                self._colorkey = self._colorkey.convert("L")

        return image

    def _promote_colorkey(self):
        # WebP, AVIF, HEIF and JPEG XL store an alpha channel, not a
        # colorkey, and not every writer turns one into the other. A 16-bit
        # image gives up its depth for it, as in resize(), unless no pixel
        # has the colorkey, which leaves any image as it is
        if "transparency" not in self.image.info or self.deep_colorkey:
            return

        image = to_8_bits(self.image)

        if image.mode in ("1", "L", "RGB"):
            image = image.convert("LA" if image.mode == "L" else "RGBA")

        if (
            image.mode in ("LA", "RGBA")
            and image.getchannel("A").getextrema()[0] < 255
        ):
            self.image = image

    def has_transparency(self):
        # The last band, in either case: RGBa and La hold premultiplied
        # alpha, and LAB holds none
        has_transparency = (
            self.image.mode[-1] in "Aa" or "transparency" in self.image.info
        )

        if has_transparency:
            # If the image has alpha channel,
            # we check for any pixels that are not opaque (255)
            image = _to_rgba(self.image)
            has_transparency = min(image.getchannel("A").getextrema()) < 255

        return has_transparency

    def avif_enabled(self):
        return HAVE_AVIF

    def heif_enabled(self):
        return HAVE_HEIF

    def jxl_enabled(self):
        return jxl.can_encode()

    def paste(self, other_engine, pos, merge=True):
        if merge and not FILTERS_AVAILABLE:
            raise RuntimeError(
                "You need filters enabled to use paste with merge. Please reinstall "
                + "thumbor with proper compilation of its filters."
            )

        self.enable_alpha()
        other_engine.enable_alpha()

        image = self.image
        other_image = other_engine.image

        if merge:
            image_size = self.size
            other_size = other_engine.size
            mode, data = self.image_data_as_rgb()
            _, other_data = other_engine.image_data_as_rgb()
            imgdata = _composite.apply(
                mode,
                data,
                image_size[0],
                image_size[1],
                other_data,
                other_size[0],
                other_size[1],
                int(pos[0]),
                int(pos[1]),
            )
            self.set_image_data(imgdata)
        else:
            image.paste(other_image, pos)

    def enable_alpha(self):
        if self.image.mode != "RGBA":
            self.image = _to_rgba(self.image)

    def strip_icc(self):
        self.icc_profile = None

    def strip_exif(self):
        self.exif = None
