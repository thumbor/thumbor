# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import logging
from functools import wraps
from io import BytesIO

from PIL import Image, ImageChops

try:
    from PIL import ImageCms  # pylint: disable=ungrouped-imports
except ImportError:
    ImageCms = None
    DEFAULT_SRGB_PROFILE = None
    TRANSFORM_FLAGS = 0
else:
    DEFAULT_SRGB_PROFILE = ImageCms.ImageCmsProfile(
        ImageCms.createProfile("sRGB")
    )

    # Use ImageCms.FLAGS when available and fall back to ImageCms.Flags
    # for compatibility with older and newer PIL versions.
    # This can be refactored once the minimum PIL version is >= 12.

    def _get_flag(flags, name):
        try:
            return flags[name]
        except Exception:
            return getattr(flags, name, 0)

    _FLAGS = getattr(ImageCms, "FLAGS", ImageCms.Flags)

    TRANSFORM_FLAGS = (
        _get_flag(_FLAGS, "NOTCACHE")
        | _get_flag(_FLAGS, "NOTPRECALC")
        | _get_flag(_FLAGS, "BLACKPOINTCOMPENSATION")
        | _get_flag(_FLAGS, "HIGHRESPRECALC")
    )


CONTENT_TYPE = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".png": "image/png",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".svg": "image/svg+xml",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".avif": "image/avif",
    ".heic": "image/heif",
    ".heif": "image/heif",
}

EXTENSION = {
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/png": ".png",
    "image/webp": ".webp",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "image/svg+xml": ".svg",
    "image/tiff": ".tif",
    "image/avif": ".avif",
    "image/heif": ".heic",
}


logger = logging.getLogger("thumbor")


def deprecated(message):
    def decorator_deprecated(func):
        @wraps(func)
        def wrapper_deprecated(*args, **kwargs):
            logger.warning(
                "Deprecated function %s%s",
                func.__name__,
                message,
            )
            return func(*args, **kwargs)

        return wrapper_deprecated

    return decorator_deprecated


GRAY_16_BITS_BIG_ENDIAN = "I;16B"
GRAY_16_BITS = ("I;16", "I;16L", GRAY_16_BITS_BIG_ENDIAN)


def to_8_bits(img):
    """
    Returns a 16-bit grayscale image as an 8-bit one that keeps the high
    byte of each sample, as Pillow does when it reads 16-bit RGB. Pillow's
    conversions to the 8-bit modes clip the samples to 255 instead, which
    leaves the image almost entirely white. A colorkey stays a colorkey
    while no other sample shares its high byte. Otherwise the samples equal
    to it, if any, turn transparent in an alpha channel. Any other image is
    returned unchanged.
    """
    if img.mode not in GRAY_16_BITS:
        return img

    # A rawmode keeps one byte of each sample: the high one when it names
    # the byte order of the image, the low one when it names the other
    high_byte, low_byte = "L;16", "L;16B"

    if img.mode == GRAY_16_BITS_BIG_ENDIAN:
        high_byte, low_byte = low_byte, high_byte

    data = img.tobytes()
    reduced = Image.frombytes("L", img.size, data, "raw", high_byte)
    reduced.info = img.info.copy()
    colorkey = reduced.info.get("transparency")

    if isinstance(colorkey, int):
        low_bytes = Image.frombytes("L", img.size, data, "raw", low_byte)
        _reduce_colorkey(reduced, low_bytes, colorkey)

    return reduced


def _reduce_colorkey(reduced, low_bytes, colorkey):
    key_high, key_low = divmod(colorkey, 0x100)
    same_high = reduced.point(lambda byte: 255 * (byte == key_high))
    other_low = low_bytes.point(lambda byte: 255 * (byte != key_low))
    neighbors = ImageChops.darker(same_high, other_low)

    if not neighbors.getbbox():
        reduced.info["transparency"] = key_high
        return

    # Opaque samples share the high byte of the colorkey, so that gray
    # level alone would make them transparent as well
    del reduced.info["transparency"]
    alpha = ImageChops.lighter(ImageChops.invert(same_high), other_low)

    if alpha.getextrema()[0] == 0:
        reduced.putalpha(alpha)


def to_little_endian(img):
    """
    Returns a big-endian 16-bit grayscale image as a little-endian one.
    Pillow resamples the bytes of a big-endian image as little-endian
    samples, which scrambles it, and pillow_heif refuses the mode. Any other
    image is returned unchanged.
    """
    if img.mode != GRAY_16_BITS_BIG_ENDIAN:
        return img

    swapped = Image.frombytes(
        "I;16", img.size, img.tobytes(), "raw", GRAY_16_BITS_BIG_ENDIAN
    )
    swapped.info = img.info.copy()

    return swapped


def get_profile_and_color_space(icc):
    with BytesIO(icc) as buf:
        try:
            profile = ImageCms.ImageCmsProfile(buf)
            return profile, profile.profile.xcolor_space.strip()
        except (AttributeError, OSError, TypeError, ValueError):
            return None, None


def get_color_space(img):
    icc = img.info.get("icc_profile")
    if not icc:
        return "RGB"

    if ImageCms is None:
        return None

    _, color_space = get_profile_and_color_space(icc)
    return color_space


def ensure_srgb(img, srgb_profile=None):
    """
    Ensures that an image either has no ICC profile (and so is implicitly
    sRGB) or has an sRGB color profile. If the image is sRGB, it is returned
    unchanged. If it has a CMYK or Gray color profile, this function will
    return an image converted to sRGB. Any color profiles in other color
    spaces will return None.
    """
    img_info = dict(img.info)
    icc = img_info.pop("icc_profile", None)
    if not icc:
        return img

    if ImageCms is None:
        raise RuntimeError("ImageCms is required for color profile utilities")

    if srgb_profile is not None:
        srgb_profile = ImageCms.ImageCmsProfile(srgb_profile)
    else:
        srgb_profile = DEFAULT_SRGB_PROFILE

    orig_profile, color_space = get_profile_and_color_space(icc)

    if not color_space:
        return None

    if color_space == "RGB":
        logger.debug("Returning img (RGB)")
        return img

    if color_space not in ("GRAY", "CMYK"):
        # Other color spaces are rare, but best not to try to convert them.
        # Upstream understands a None return as meaning it should not
        # use it for the target encoder.
        logger.debug("Cannot convert to sRGB; color space = %s", color_space)
        return None

    # Probably not possible to have an animated image with CMYK or GRAY icc
    # profile, but best leave it alone if we have one
    if getattr(img, "is_animated", False):
        return None

    if color_space == "GRAY":
        pil_mode = "L"
    else:
        pil_mode = "CMYK"

    logger.debug("Converting from %s to sRGB", color_space)

    transform = ImageCms.ImageCmsTransform(
        orig_profile,
        srgb_profile,
        pil_mode,
        "RGBA",
        intent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
        flags=TRANSFORM_FLAGS,
    )

    src_im = Image.new(pil_mode, img.size, "white")
    src_im.paste(img)

    dst_im = Image.new("RGBA", img.size, "white")
    dst_im.info = img_info
    dst_im = transform.apply(src_im, dst_im)
    dst_im = dst_im.convert("RGB")
    dst_im.info = img_info
    return dst_im
