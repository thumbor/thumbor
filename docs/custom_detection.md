# Custom detection

If you need more detection than the pre-packaged detectors are able to give you
(i.e.: you need to detect glasses), you can always implement your own detectors.

If your detector can be found using python's import mechanism, thumbor will be
able to use it. Just add its full name to the detectors {doc}`configuration`.

## Creating a Custom Detector

The face detector in the thumbor repository demonstrates how easy it is to
implement your own custom detector. Its source lives at
[`thumbor/detectors/face_detector/__init__.py`][face-detector].

A detector module must expose a class named `Detector` that inherits from
`thumbor.detectors.BaseDetector`. Thumbor constructs it with the current
request context, its position in the configured detector list, and the complete
detector list.

Implement an asynchronous `detect(self)` method. Focal points found by the
detector should be appended to `self.context.request.focal_points`. If the
detector finds no points, call `await self.next()` so the next configured
detector can run.

`detect` should return `None`, as the example below does. Thumbor only reads
the return value of the first detector. A non-`None` value is treated as a list
of focal-point dictionaries and each item is passed to `FocalPoint.from_dict`,
so returning `FocalPoint` objects fails. The return values of detectors reached
through `self.next()` are discarded.

```python
from thumbor.detectors import BaseDetector
from thumbor.point import FocalPoint


class Detector(BaseDetector):
    async def detect(self):
        # Replace this with the detector's own image-analysis result.
        detected_rectangles = []

        if not detected_rectangles:
            await self.next()
            return

        for left, top, width, height in detected_rectangles:
            self.context.request.focal_points.append(
                FocalPoint.from_square(
                    left,
                    top,
                    width,
                    height,
                    origin="my-detector",
                )
            )
```

A detector that analyses the pixels reads them from
`self.context.modules.engine.first_frame()`, as the feature and face detectors
do, and reports its points in the coordinates of that image. For a still image
it is the engine itself. For an animation it is the engine of the first frame,
which the size limits and the trim have already been applied to.

Add the module, not the class name, to `DETECTORS`:

```python
DETECTORS = [
    "mylib.detectors.my_detector",
]
```

Detector order is significant. Thumbor instantiates and calls only the first
detector in this list; `await self.next()` constructs and invokes the next one.
Focal points produced by a detection run are cached in the configured
`STORAGE` with `put_detector_data`, keyed by the image URL, and later requests
read them back with `get_detector_data` instead of running the detectors.
Only the points the detectors find are stored: one that a request gives, with
the `focal()` or the `extract_focal()` filter, counts for that request alone.
Each point the detectors find is stored with `trim_left` and `trim_top`, the
corner of the image that the trim of its request left, so a request with
another trim, or with none, moves the point into its own image. A point stored
without both is read as it is. A detector that stores its own points, measured
on the whole image, can store both as `0` so that requests with a trim move
them.

[face-detector]: https://github.com/thumbor/thumbor/blob/master/thumbor/detectors/face_detector/__init__.py
