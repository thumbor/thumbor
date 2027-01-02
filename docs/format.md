# Format

Usage: `format(image-format)`

## Description

This filter specifies the output format of the image. The output must be one of:
"webp", "jpeg", "gif", "png", "avif", "heic" or "jxl".

"jxl" needs a Pillow plugin for JPEG XL, as described in
{ref}`jpeg-xl-configuration`. Without one the image keeps the format of its
source. An animated GIF is not converted to "jxl", and an animated WebP has its
first transformed frame converted, as with the other output formats.

The `FORMAT_FILTER_ALLOWED_CONVERSIONS` option can limit the output formats
allowed for each source format; see {doc}`configuration`. A conversion it does
not allow is answered with `400 Bad Request`.

On a GIF with `gifv()` among the filters this filter does nothing, so that the
request is answered with the video; see {doc}`gifv`.

## Arguments

- `image-format` - The output format of the resulting image.

"avif" and "heic" (also accepted as "heif") need optional encoders: a Pillow
build with AVIF support or the `pillow-avif-plugin` package for "avif", and the
`pillow-heif` package for "heic". Without the encoder the Pillow engine logs a
warning and writes the image in its source format instead (PNG for a TIFF or
SVG source).

## Example

```
http://localhost:8888/unsafe/filters:format(webp)/https%3A%2F%2Fgithub.com%2Fthumbor%2Fthumbor%2Fraw%2Fmaster%2Fexample.jpg
```
