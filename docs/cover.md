# Cover

Usage: `cover()`

## Description

This filter is used in GIFs to extract their first frame as the image to be used
as cover.

The frame is extracted before the image is cropped and resized, whatever the
position of `cover()` among the filters. The other filters in the URL are then
applied to that frame, so `filters:cover():format(jpeg)` answers the first frame
as a JPEG.

```{note}
When `USE_GIFSICLE_ENGINE` is set to `True` in `thumbor.conf`, the filters that
run after the image is cropped and resized, `format()` included, are not applied
to a GIF. The ones that act before that, such as `stretch()`, `no_upscale()` and
`focal()`, still are.
```

Images in other formats, animated WebP included, are not changed by this filter.

## Arguments

No arguments.

## Example

```{image} images/animated.gif
---
alt: Gif before cover filter
---
```

```
http://localhost:8888/unsafe/filters:cover()/http://server.my/animated_static.gif
```

```{image} images/animated_static.gif
---
alt: Gif after cover filter
---
```
