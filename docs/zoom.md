# Zoom

Usage: `zoom(amount)`

## Description

By default thumbor crops as little as possible: it removes only what is needed
to give the image the requested aspect ratio, and the focal points just decide
where that crop goes (see {doc}`crop_and_resize_algorithms`). A square request
for a square image is therefore only resized, however small the face in it is.

This filter crops closer to the focal points before that happens. The focal
points are the faces or features found by smart detection, or the areas given
with {doc}`focal`.

The amount goes from `0` to `1`. With `0` the result is the same as without
the filter. With `1` thumbor keeps the smallest area with the requested aspect
ratio that holds all of the focal points. Amounts in between move linearly from
one to the other, and amounts above `1` count as `1`. Within those limits, the
area is placed as close as it can be to where thumbor would center the crop
anyway. Any amount above `0` also keeps every focal point inside the area
whenever they fit, so even a small amount can move the crop away from where it
would be without the filter.

The face detector draws its boxes tightly, from the forehead to the mouth, so
`zoom(1)` on a detected face cuts the hair and the chin. Lower amounts leave
more room around the face; how much depends on how big the face is in the
image, so try a few amounts on your own pictures.

The area kept is never smaller than the requested size, so this filter never
enlarges the image. When the focal points are smaller than the requested size,
`zoom(1)` keeps an area exactly as big as the requested size around them.

The filter changes nothing when:

- there are no focal points, for instance a `smart` URL where the detectors
  found nothing, or a URL without `smart` or `focal()`;
- every focal point lies outside the image. When only some do, the area is
  drawn around the ones inside;
- the URL uses one of the fit-in modes or the {doc}`stretch` filter, which do
  not crop;
- the focal points are spread wider than the crop thumbor would make anyway;
- the requested size is already as big as that crop, which is always the case
  for a URL that gives no size.

When the face detector finds no face and the feature detector comes next in
`DETECTORS`, the feature points become the focal points and the zoom closes in
on them.

With a manual crop (`/LEFTxTOP:RIGHTxBOTTOM/`), the zoom works inside the area
the manual crop keeps.

## Arguments

- `amount` - A number from `0` to `1`: how close to the focal points the image
  is cropped.

## Example

```
http://localhost:8888/unsafe/200x200/smart/filters:zoom(0.5)/https%3A%2F%2Fgithub.com%2Fthumbor%2Fthumbor%2Fraw%2Fmaster%2Fexample.jpg
```

```
http://localhost:8888/unsafe/400x0/filters:focal(255x124:487x356):zoom(1)/https%3A%2F%2Fgithub.com%2Fthumbor%2Fthumbor%2Fraw%2Fmaster%2Fexample.jpg
```
