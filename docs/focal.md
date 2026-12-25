# Focal

Usage: `focal(<left>x<top>:<right>x<bottom>)`

## Description

This filter adds a focal point, which is used in later transforms. The point
counts only for the request that carries it: with `smart`, it is weighed
together with the points the detectors find, and it is not stored with them.

## Arguments

- `left, top, right, bottom`: All mandatory arguments in the
  `<left>x<top>:<right>x<bottom>` format. Any two opposite corners give
  the same area: `focal(279x208:146x156)` and `focal(279x156:146x208)` are
  the same as `focal(146x156:279x208)`. An area with no width or no height
  is ignored.

## Example

Before cropping with specific focal point:

```{image} images/tom_before_brightness.jpg
---
alt: Original picture
---
```

```
http://localhost:8888/unsafe/400x100/filters:focal(146x206:279x360)/https%3A%2F%2Fgithub.com%2Fthumbor%2Fthumbor%2Fraw%2Fmaster%2Fexample.jpg
```

After specifying the focal point:

```{image} images/after-focal.jpg
---
alt: Picture after the RGB filter
---
```

```{warning}
When using this filter together with detectors, the extract focal points filter,
or the metadata parameter, unexpected behavior may occur.
```
