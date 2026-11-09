# No upscale

Usage: `no_upscale()`

## Description

This filter tells thumbor not to upscale your images.

This means that if an original image is $300px$ width by $200px$ height and you
ask for a $600x400$ image, thumbor will still return a $300x200$ image.

When the URL also crops or trims the image, the limit is the area left after
cropping and trimming, so that area is never upscaled either.

For an SVG source, the original size is the width and height the document
declares, with its `viewBox` standing in for a side it leaves out. A document
with a side left out and no `viewBox` has no original size and is not held at
all.

## Arguments

No arguments allowed.

## Example

```
http://localhost:8888/unsafe/filters:no_upscale()/https%3A%2F%2Fgithub.com%2Fthumbor%2Fthumbor%2Fraw%2Fmaster%2Fexample.jpg
```
