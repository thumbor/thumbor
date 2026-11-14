# Configuration

thumbor's configuration file is just a regular python script that gets loaded by
thumbor.

When no configuration path is provided, thumbor looks for `thumbor.conf` in
this order:

1. `/etc`;
2. the current user's home directory;
3. the current working directory;
4. the installed `thumbor` package directory.

The first file found is loaded, and the first three directories go from most
to least trusted: a `thumbor.conf` dropped into the working directory cannot
shadow `/etc/thumbor.conf` or the one in your home directory. When more than
one of the three has a file, thumbor logs a warning naming the file it loaded
and the ones it ignored. A file in the working directory is still loaded when
the other two have none, ahead of the bundled one, so in production keep the
file in `/etc` or pass `-c` or `--conf`.

Pass `-c` or `--conf` to load a specific file instead. An explicit path is
used as provided; thumbor does not expand `~` in that argument. Relative
explicit paths are resolved from the current working directory.

To generate a commented template for the installed version, run:

```bash
thumbor-config > ./thumbor.conf
```

This command writes to standard output. Shell redirection creates or replaces
the destination file; it does not merge with an existing configuration.

{doc}`settings` lists every built-in setting with its default value.

(override-config-through-environment-variable)=
## Override configuration through environment variables

Environment overrides are disabled by default. To enable the legacy derpconf
environment lookup, pass a value to `--use-environment`, for example:

```bash
SECURITY_KEY=my-secret-key thumbor --use-environment=true
```

The environment variable name must exactly match the configuration key; there
is no prefix unless you pass one, as described in {ref}`environment-prefix`.
Environment values are returned as strings and override values
loaded from `thumbor.conf` whenever that key is read. Consequently, this mode
is safe only for string-valued settings. Boolean, integer, list, dictionary and
other typed settings should remain in `thumbor.conf`.

`--use-environment` currently requires a value. A bare `--use-environment`
argument is not accepted. Omit the option to leave overrides disabled;
`--use-environment=False` also enables them because the current CLI treats its
value as a nonempty string.

For boolean settings, `UPLOAD_ENABLED=True` enables uploads because `"True"`
is a nonempty string. `UPLOAD_ENABLED=False` also enables them, even when
`thumbor.conf` leaves them disabled, because `"False"` is a nonempty string
too. Likewise, `QUALITY=85` stays the string `"85"`, which the JPEG encoder
rejects, so JPEG output fails instead of using quality 85.

(environment-prefix)=
### Reading only prefixed variables

Without a prefix, every variable in the process environment whose name equals
a configuration key overrides that key, including the ones the platform adds
on its own. Kubernetes, by default, gives each pod variables for the Services
in its namespace: a Service named `statsd` adds a `STATSD_PORT` variable
holding a URL such as `udp://10.0.0.11:8125`, which replaces thumbor's
`STATSD_PORT`.

To read only the variables meant for thumbor, pass a prefix:

```bash
THUMBOR_SECURITY_KEY=my-secret-key thumbor --use-environment=true --environment-prefix=THUMBOR_
```

Now `THUMBOR_SECURITY_KEY` overrides `SECURITY_KEY`, and a plain `SECURITY_KEY`
or `STATSD_PORT` in the environment is ignored. The prefix is used as given,
so include the underscore. `--environment-prefix` does nothing on its own and
is rejected without `--use-environment`.

A Kubernetes Service named `thumbor` adds `THUMBOR_PORT`,
`THUMBOR_SERVICE_HOST` and `THUMBOR_SERVICE_PORT`, among others. With the
`THUMBOR_` prefix they stand for `PORT`, `SERVICE_HOST` and `SERVICE_PORT`,
which are not configuration keys of thumbor itself, so they change nothing.
You can also stop Kubernetes from adding these variables by setting
`enableServiceLinks: false` in the pod specification.

The prefix is applied by derpconf, the library that loads thumbor's
configuration, and needs a derpconf release newer than 0.8.4. With 0.8.4,
thumbor stops with a configuration error instead of reading unprefixed
variables.

(converting-environment-values)=
### Converting environment values

The Python configuration file can read and convert environment variables
itself. For example, save this as `thumbor.conf`:

```python
import os


def env_bool(name):
    return os.environ.get(name, "false").strip().lower() == "true"


SECURITY_KEY = os.environ["SECURITY_KEY"]
UPLOAD_ENABLED = env_bool("UPLOAD_ENABLED")
UPLOAD_AUTH_REQUIRED = True
UPLOAD_AUTH_TOKENS = os.environ.get("UPLOAD_AUTH_TOKENS", "")
UPLOAD_DELETE_ALLOWED = env_bool("UPLOAD_DELETE_ALLOWED")
UPLOAD_PUT_ALLOWED = env_bool("UPLOAD_PUT_ALLOWED")
QUALITY = int(os.environ.get("QUALITY", "80"))
```

This helper enables a boolean option only for `true`, ignoring case and
surrounding whitespace. Missing variables and other values leave it disabled.
`SECURITY_KEY` is read without a default, so startup fails when the variable
is missing instead of keeping the insecure default key. `UPLOAD_AUTH_REQUIRED`
stays on, so enabling uploads without a valid token in `UPLOAD_AUTH_TOKENS`
also fails at startup instead of opening the upload API to any client, as
described in {ref}`upload-authentication`. Set other configuration options in
the file as usual.

Load the file without `--use-environment`:

```bash
thumbor -c ./thumbor.conf
```

The file still reads the environment through `os.environ`. Enabling direct
environment overrides would replace its converted values with strings again.
See {ref}`docker-compose-configuration` for complete Compose examples.

## Extensibility Section

### LOADER

The loader is responsible for retrieving the source image that thumbor will work
with. This configuration defines the module that thumbor will use for it. **This
must be a full namespace module (a.k.a. python has to be able to \*import\*
it).**

```python
LOADER = 'thumbor.loaders.http_loader'
```

### STORAGE

The storage is responsible for storing the source image bytes and related
metadata (face-detection, encryption and such) so that we don't keep loading it
every time. **This must be a full namespace module (a.k.a. python has to be able
to \*import\* it).**

```python
STORAGE = 'thumbor.storages.file_storage'
```

### MIXED_STORAGE_FILE_STORAGE

If you are using thumbor's mixed storage (`thumbor.storages.mixed_storage`),
this is where you specify the storage that will be used to store images. **This
must be a full namespace module (a.k.a. python has to be able to \*import\*
it).**

```python
MIXED_STORAGE_FILE_STORAGE = 'thumbor.storages.file_storage'
```

### MIXED_STORAGE_CRYPTO_STORAGE

If you are using thumbor's mixed storage (`thumbor.storages.mixed_storage`),
this is where you specify the storage that will be used to store cryptography
information. **This must be a full namespace module (a.k.a. python has to be
able to \*import\* it).**

```python
MIXED_STORAGE_CRYPTO_STORAGE = 'thumbor.storages.file_storage'
```

### MIXED_STORAGE_DETECTOR_STORAGE

If you are using thumbor's mixed storage (`thumbor.storages.mixed_storage`),
this is where you specify the storage that will be used to store facial and
feature detection results. **This must be a full namespace module (a.k.a. python
has to be able to \*import\* it)**.

```python
MIXED_STORAGE_DETECTOR_STORAGE = 'thumbor.storages.file_storage'
```

### RESULT_STORAGE

The result storage is responsible for storing the resulting image with the
specified parameters (think of it as a cache), so that we don't keep processing
it every time a request comes in. **This must be a full namespace module (a.k.a.
python has to be able to \*import\* it).**

```python
RESULT_STORAGE = 'thumbor.result_storages.file_storage'
```

### ENGINE

The engine is responsible for transforming the image. **This must be a full
namespace module (a.k.a. python has to be able to \*import\* it).**

Currently, thumbor ships with only the `thumbor.engines.pil` imaging engine. A
few years ago we conducted a comparison between the engines and there was no
clear winner. Given PIL was the engine we were using at the time, we decided to
stick with it. Other open source engines exist and you can find more about them
in the plug-in section of the docs.

```python
ENGINE = 'thumbor.engines.pil'
```

### URL_SIGNER

The url signer is responsible for validation and signing of requests to prevent
url tampering, which could lead to denial of service (example: filling the
result_storage by specifying a different size). **This must be a full namespace
module (a.k.a. python has to be able to \*import\* it).**

```python
URL_SIGNER = 'libthumbor.url_signers.base64_hmac_sha1'
```

## Filters Section

In order to specify the filters that thumbor will use, you need a configuration
key called `FILTERS`. This is a regular python list with the full names (names
that python can import) of the filter modules you want to use.

i.e.:

```python
FILTERS = [
    'thumbor.filters.brightness',
    'thumbor.filters.contrast',
    'thumbor.filters.rgb',
    'thumbor.filters.round_corner',
    'thumbor.filters.quality',
    'thumbor.filters.noise',
    'thumbor.filters.watermark',
]
```

### FORMAT_FILTER_ALLOWED_CONVERSIONS

The output formats that the {doc}`format` filter may request for each source
format. It defaults to an empty dict, which allows every conversion.

```python
FORMAT_FILTER_ALLOWED_CONVERSIONS = {
    "svg": ["png"],
    "png": ["png", "webp"],
    "jpg": ["jpg", "webp"],
}
```

A source in the dict allows only the formats in its list, so list the source
format too when `format()` may keep it. Any other `format()` call for that
source, an invalid format included, is answered with `400 Bad Request` before
the image is encoded, and nothing is stored in the result storage. When a URL
calls `format()` more than once, every call must be allowed. An empty list
rejects every `format()` call for that source, and sources that are not in the
dict are not restricted. Names are case-insensitive, `jpeg`, `tiff` and `heif`
match `jpg`, `tif` and `heic`, and a leading dot is ignored, so `.png` names
`png`. thumbor refuses to start when the option is not a dict of lists, a
source is not a plain format name such as `svg` (there is no `*` wildcard), a
source is repeated (`jpg` and `JPEG` count as the same source), or a list names
a format that `format()` does not support.

The source is the format thumbor detects from the image content, not the
extension in the URL: an SVG counts as `svg` even though thumbor rasterizes it
before resizing. thumbor reports `png`, `jpg`, `gif`, `webp`, `avif`, `heic`,
`jxl`, `tif` and `svg` (plus `mp4` and `webm` with an engine that loads video).
Every other image it loads, JPEG 2000, PSD and BMP included, is checked as
`jpg`, so a `jpg` entry also applies to them and a `jp2` or `bmp` entry never
matches. A source outside this list is accepted with a warning at startup,
because only a plugin that extends the format detection in
`thumbor.utils.EXTENSION` can make it match (the configured engine does not
change the detected format), so a misspelled source never matches either. GIFs
handled by `USE_GIFSICLE_ENGINE` skip filters, `format()` included, so they keep
their format and are not checked.

The check runs inside the filter, once the source format is known, so thumbor
has already decoded the image, run the filters that precede `format()` in the
URL and resized it. A rejection saves the encoding, the result storage write
and the response, not that CPU, so it does not replace signed URLs as the
guard against URL tampering; see {doc}`security`. Rejections are counted in
the `filter.format.rejected` metric, apart from `filter.format.error`.

This option only restricts the `format()` filter. URLs without it, the
conversions enabled by `AUTO_WEBP` and the other `AUTO_*` options, and the
{doc}`autojpg` filter are not affected. An allowed `format()` still takes
precedence over the `AUTO_*` options, and a rejected one fails with
`400 Bad Request` instead of falling back to an automatic format. Images already
in the result storage keep being served, so clear it after changing this
option. The option is a dict, so it cannot be set through `--use-environment`,
which reads every variable as a string; keep it in `thumbor.conf`.

## Metadata Section

### META_CALLBACK_NAME

If you want thumbor to use JSONP for image metadata instead of using JSON, just
set this variable to the callback name you want.

```python
META_CALLBACK_NAME = 'thumbor_callback'  # Or None for no callback
```

## Face and Feature Detection Section

### DETECTORS

This options specifies the detectors that should run the image to check for
focal points.

i.e.:

```python
 DETECTORS = [
   'thumbor.detectors.face_detector',
   'thumbor.detectors.feature_detector'
]
```

### Cascade Files

This option specifies the cascade (XML) file paths to train openCV to find faces
or other objects.

```python
## The cascade file that opencv will use to detect faces.
FACE_DETECTOR_CASCADE_FILE = 'haarcascade_frontalface_alt.xml'

## The cascade file that opencv will use to detect glasses.
GLASSES_DETECTOR_CASCADE_FILE = 'haarcascade_eye_tree_eyeglasses.xml'

## The cascade file that opencv will use to detect profile faces.
PROFILE_DETECTOR_CASCADE_FILE = 'haarcascade_profileface.xml'
```

## Imaging Section

### ALLOWED_SOURCES

This configuration defines the source of the images that thumbor will load. This
is only used in the HttpLoader (check the LOADER configuration above).

Plain string entries are matched literally against the request hostname. Dots
are not wildcards.

```python
ALLOWED_SOURCES = ['s.glbimg.com']
```

Regex-like string entries are accepted only for backward compatibility and will
log a warning. For wildcard or regular expression entries, use compiled regular
expression objects. Compiled patterns are matched against the full normalized
image URL.

```python
import re

ALLOWED_SOURCES = [
    re.compile(r'https?://[^/]+\.globo\.com/.*'),
    re.compile(r'https?://[^/]+\.glbimg\.com/.*'),
]
```

This is to get any images that are in `*.globo.com` or `*.glbimg.com` and fail
with any other domains.

### ACCESS_CONTROL_ALLOW_ORIGIN_HEADER

This allows to send the ACCESS_CONTROL_ALLOW_ORIGIN header. For example, if you
want to tell the browser to allow code from any origin to access your thumbor
resources:

```python
ACCESS_CONTROL_ALLOW_ORIGIN_HEADER = '*'
```

If you want restrict access to a certain resource:

```python
ACCESS_CONTROL_ALLOW_ORIGIN_HEADER = 'https://www.example.com'
```

Not set by default.

### MAX_WIDTH and MAX_HEIGHT

These define the box that the resulting image for thumbor must fit-in. This
means that no image that thumbor generates will have a width larger than
MAX_WIDTH or height larger than MAX_HEIGHT. It defaults to 0, which means there
is not limit. If the original image is larger than MAX_WIDTH x MAX_HEIGHT, it is
proportionally resized to MAX_WIDTH x MAX_HEIGHT.

```python
MAX_WIDTH = 1200
MAX_HEIGHT = 800
```

### MIN_WIDTH and MIN_HEIGHT

These define the box that the resulting image for thumbor must fit-in. This
means that no image that thumbor generates will have a width smaller than
MIN_WIDTH or height smaller than MIN_HEIGHT. It defaults to 1. If the original
image is smaller than MIN_WIDTH x MIN_HEIGHT, it is proportionally resized to
MIN_WIDTH x MIN_HEIGHT.

```python
MIN_WIDTH = 1
MIN_HEIGHT = 1
```

### ALLOWED_SIZES

The sizes that image URLs may request, as `WIDTHxHEIGHT` strings. When the list
is not empty, thumbor answers any other size with `400 Bad Request` before it
loads the image. It defaults to an empty list, which allows every size.

Each entry must match the size in the URL exactly. A dimension that the URL
omits or sets to `0` (proportional) counts as `0`, and `orig` counts as `orig`,
so `/unsafe/400x/` requests `400x0`. A URL without a size requests `0x0`: add
`"0x0"` to keep serving images without resizing them. Flips and `fit-in` do not
change the comparison, so `-400x200` and `fit-in/400x200` both request
`400x200`. thumbor refuses to start when an entry is not in this format.

```python
ALLOWED_SIZES = ["400x200", "550x400", "1200x0"]
```

This option only restricts the size in the URL. The image that thumbor returns
can still be smaller (with `fit-in`, for example), and unsigned URLs can still
vary crop, filters and other options to create new images. To stop URL
tampering, sign your URLs as described in {doc}`security`.

### QUALITY

This option defines the quality that JPEG images will be generated with. It
defaults to 80. A whole number above 100 counts as 100, here and in
`WEBP_QUALITY`, `AVIF_QUALITY` and `HEIF_QUALITY`.

```python
QUALITY = 90
```

(jpeg-xl-configuration)=

### JXL_QUALITY, JXL_EFFORT and JXL_THREADS

thumbor reads and writes JPEG XL when Pillow has a plugin for the format.
`pip install thumbor[jxl]` installs
[pillow-jxl-plugin](https://github.com/Isotr0py/pillow-jpegxl-plugin), the
plugin thumbor is tested with. It is licensed under the GPL-3.0, so it is not
part of `thumbor[all]`, and it has no wheels for Python 3.15 yet, where the
extra installs nothing. Without a plugin a JPEG XL source is answered with a
400 and `format(jxl)` keeps the format of the source.

- `JXL_QUALITY` is the quality of the JPEG XL output. It defaults to `None`,
  which uses `QUALITY`. From 100 up the image is encoded without loss.
- `JXL_EFFORT` goes from 1 (fastest) to 10 (slowest). It defaults to 3.
  `None` leaves the choice to the encoder, whose own default, 7, takes several
  times longer for files of about the same size.
- `JXL_THREADS` is the number of threads the codec may use for one image. It
  defaults to 1. `None` lets the codec use every core.

```python
JXL_QUALITY = 75
JXL_EFFORT = 4
JXL_THREADS = 2
```

A JPEG XL source is served as JPEG XL unless a filter or one of the `AUTO_*`
options picks another format. An animated one is refused with a 400. 16-bit
RGB is reduced to 8 bits per channel, and so are float samples.

The pixels of a JPEG XL source arrive already rotated to the orientation the
file stores, with or without `RESPECT_ORIENTATION`, and the orientation in
its EXIF is reset to match. A JPEG that was recompressed into JPEG XL is read
the same way. EXIF that the file keeps compressed is not read.

The output has 8 bits per channel and carries no ICC profile. An image with
one is converted to sRGB first. A CMYK image that a filter already turned
into RGB and an image whose profile cannot be used are written as they are.
EXIF is written only when `PRESERVE_EXIF_INFO` or
`PRESERVE_EXIF_COPYRIGHT_INFO` ask for it. Since JPEG XL decoders ignore the
orientation in the EXIF, `PRESERVE_EXIF_INFO` also makes thumbor rotate the
pixels to it before writing them, so a source stored sideways comes out with
its width and height swapped.

`MAX_PIXELS` is checked against the header before anything is decoded. JPEG
XL can carry extra channels besides color and alpha, and each of them after
the first counts as one more image of the same size.

### MAX_AGE

This option defines the number of seconds that images should remain in the
browser's cache. It relates directly with the Expires and Cache-Control headers.

```python
MAX_AGE = 24 * 60 * 60  # A day of caching
```

### MAX_AGE_TEMP_IMAGE

When an image has some error in its detection or it has deferred queueing, it's
convenient to set a much lower expiration time for the image cache. This way the
browser will request the proper image faster.

This option defines the number of seconds that images in this scenario should
remain in the browser's cache. It relates directly with the Expires and
Cache-Control headers.

```python
MAX_AGE_TEMP_IMAGE = 60  # A minute of caching
```

### RESPECT_ORIENTATION

If this option is set to True, thumbor will reorient the image according to it's
EXIF Orientation tag (if one can be found). This options defaults to False.

The operations performed in the image are as follow (considering the value of
the Orientation EXIF tag):

1. Nothing
1. Flips the image horizontally
1. Rotates the image 180 degrees
1. Flips the image vertically
1. Flips the image vertically and rotates 270 degrees
1. Rotates the image 270 degrees
1. Flips the image horizontally and rotates 270 degrees
1. Rotates the image 90 degrees

```python
RESPECT_ORIENTATION = False
```

### ALLOW_ANIMATED_GIFS

This option indicates whether animated gifs should be supported.

```python
ALLOW_ANIMATED_GIFS = True
```

### ALLOW_ANIMATED_WEBP

Preserves animated WebP inputs when using the Pillow engine. Defaults to
`True`. Frames, frame durations, loop count and transparency are retained when
the output is WebP, including after resizing and filtering.

Set this option to `False` to process only the first frame, as in earlier
versions. This setting is independent of `ALLOW_ANIMATED_GIFS` and
`USE_GIFSICLE_ENGINE`. Static WebP inputs keep their existing behavior. An
explicit `format(...)` conversion to another output format uses the first
transformed frame. As with animated GIFs, the `AUTO_*` format options do not
convert an animated WebP, so it is served as WebP whatever the request's
`Accept` header. Animated PNG and AVIF inputs are not enabled by this option.

Every frame is decoded in full, so an animation whose frames hold more pixels
in total than `MAX_PIXELS` allows for a single image is processed as its first
frame.

```python
ALLOW_ANIMATED_WEBP = True
```

### USE_GIFSICLE_ENGINE

This option indicates whether [gifsicle](http://www.lcdf.org/gifsicle/man.html)
should be used for all gif images, instead of the actual imaging engine. This
defaults to False.

**When using gifsicle thumbor will generate proper animated gifs, as well as
static gifs with the smallest possible size.**

```python
USE_GIFSICLE_ENGINE = True
```

WARNING: When using gifsicle engine, the filters that run after the image is
cropped and resized will be skipped, `format()` included. `cover()` and the ones
that act before that, such as `stretch()`, `no_upscale()` and `focal()`, still
work. thumbor will not do smart cropping as well.

### AUTO\_\*

These configurations indicates that thumbor will try to automatically convert
the image format to a lighter image format, according to this compression order:
`WEBP, AVIF, JPG, HEIF, PNG` — from highest (`WEBP`) to lowest (`PNG`) priority.

These options do not convert a GIF handled by `USE_GIFSICLE_ENGINE`: the
request's `Accept` header does not change the answer, which stays a GIF
unless the `gifv()` filter turns it into a video.

#### AUTO_WEBP

This option indicates whether thumbor should send WebP images automatically if
the request comes with an "Accept" header that specifies that the browser
supports "image/webp".

```python
AUTO_WEBP = True
```

#### AUTO_AVIF

This option indicates whether thumbor should send Avif images automatically if
the request comes with an "Accept" header that specifies that the browser
supports "image/avif" and pillow-avif-plugin is enabled. Only the boolean `True`
enables it. A value that comes from an environment variable is a string, so it
always leaves this option off.

```python
AUTO_AVIF = True
```

#### AUTO_PNG_TO_JPG

This option indicates whether thumbor should transform PNG images automatically
to JPEG. If the image is a PNG without transparency and the numpy dependency is
installed, thumbor will transform from png to jpeg. In the most of cases the
image size will decrease.

WARNING: Depending on case, this is not a good deal. This transformation maybe
causes distortions or the size of image can increase. Images with texts, for
example, the result image maybe will be distorted. Dark images, for example, the
size of result image maybe will be bigger. You have to evaluate the majority of
your use cases to take a decision about the usage of this conf.

This conversion remains independent of `AUTO_IMAGE_FORMAT_PREFERENCE`. When a
preference list is configured and none of its entries can be used, thumbor still
applies `AUTO_PNG_TO_JPG` as a fallback. The `autojpg()` filter enables or
disables this fallback for an individual request; it does not enable or disable
a `jpg` entry in the preference list.

```python
AUTO_PNG_TO_JPG = True
```

#### AUTO_JPG

This option indicates whether thumbor should send JPG images automatically if
the request comes with an "Accept" header that specifies that the browser
supports `*/*`, `image/*`, `image/jpg` or `image/jpeg`.

```python
AUTO_JPG = True
```

#### AUTO_PNG

This option indicates whether thumbor should send PNG images automatically if
the request comes with an "Accept" header that specifies that the browser
supports `image/png` or `image/*`.

```python
AUTO_PNG = True
```

#### AUTO_HEIF

This option indicates whether thumbor should send Heif images automatically if
the request comes with an "Accept" header that specifies that the browser
supports "image/heif" and pillow-heif is enabled.

```python
AUTO_HEIF = True
```

#### AUTO_IMAGE_FORMAT_PREFERENCE

This option defines the order in which thumbor attempts automatic output
formats. The valid tokens are `webp`, `avif`, `jpg`, `heif` and `png`. Values
are stripped of surrounding whitespace and converted to lowercase. Duplicate
values after the first occurrence, non-string values and unknown tokens are
ignored.

For each entry, thumbor checks the request's `Accept` header and the current
engine's capabilities, then selects the first eligible format. AVIF and HEIF
therefore require their respective engine support, JPEG is not selected for an
image with transparency, and preference entries are not selected for multi-image
input. Media types are matched case-insensitively, and an entry with an explicit
quality value of `q=0` is not eligible. `image/*` applies only to PNG and JPEG,
because browsers send it without being able to decode every format: WebP, AVIF
and HEIF are selected only when the header lists `image/webp`, `image/avif` or
`image/heif`. The less specific `*/*` retains the legacy behavior of enabling
JPEG only. If no entry is eligible, thumbor preserves the engine's output
format, except for the independent `AUTO_PNG_TO_JPG` fallback described above.

A preference list containing at least one valid entry overrides `AUTO_WEBP`,
`AUTO_AVIF`, `AUTO_JPG`, `AUTO_PNG` and `AUTO_HEIF`. If any entries are invalid,
thumbor logs one warning listing the ignored values. If every entry is invalid,
thumbor treats the preference as empty. An empty preference uses the individual
settings in their legacy order: `webp`, `avif`, `jpg`, `heif`, then `png`.

```python
# Prioritize AVIF over WebP.
AUTO_IMAGE_FORMAT_PREFERENCE = ["avif", "webp", "jpg", "png", "heif"]

# Or prioritize JPEG for workloads where that is preferable.
AUTO_IMAGE_FORMAT_PREFERENCE = ["jpg", "webp", "avif", "png", "heif"]
```

The result-storage cache key must vary with the active formats accepted by the
request. The built-in file result storage does this automatically and uses an
isolated namespace whenever a preference, `AUTO_AVIF`, `AUTO_JPG`, `AUTO_HEIF`,
`AUTO_PNG` or `AUTO_PNG_TO_JPG` is active. It migrates legacy entries only for
configurations where the old `default` or WebP namespace is unambiguous. Custom
result storages must use
`thumbor.auto_image_format.get_auto_image_format_cache_key` as described in
{doc}`custom_result_storages`. When enabling or reordering this setting, do not
migrate a legacy cached object into a new format namespace unless its content
type is verified; a cache purge is the safest upgrade path for storages that
cannot isolate the old entries.

This namespace change also applies on upgrade when the preference remains empty
but `AUTO_AVIF`, `AUTO_JPG`, `AUTO_HEIF`, `AUTO_PNG` or `AUTO_PNG_TO_JPG` is
already enabled. Existing generated images in the legacy `default` namespace are
deliberately treated as cache misses and regenerated. Plan for a temporarily
cold cache, pre-warm it or use a gradual rollout if the additional origin and
processing load would be significant. Legacy files are not removed
automatically, so account for their disk usage until they are cleaned up
separately. An `AUTO_WEBP`-only configuration keeps its existing cache
namespace.

The default is an empty list, which retains the individual `AUTO_*` settings.

```python
# Use individual AUTO_* settings (default behavior).
AUTO_IMAGE_FORMAT_PREFERENCE = []
```

## Queueing - Redis Single Node

### REDIS_QUEUE_MODE

Redis operation mode 'single_node' or 'sentinel'

```python
REDIS_QUEUE_MODE = 'single_node'
```

### REDIS_QUEUE_SERVER_HOST

Server host for the queued redis detector.

```python
REDIS_QUEUE_SERVER_HOST = 'localhost'
```

### REDIS_QUEUE_SERVER_PORT

Server port for the queued redis detector.

```python
REDIS_QUEUE_SERVER_PORT = 6379
```

### REDIS_QUEUE_SERVER_DB

Server database index for the queued redis detector

```python
REDIS_QUEUE_SERVER_DB = 0
```

### REDIS_QUEUE_SERVER_PASSWORD

Server password for the queued redis detector

```python
REDIS_QUEUE_SERVER_PASSWORD = None
```

## Queueing - Redis Sentinel

### REDIS_QUEUE_MODE

Redis operation mode 'single_node' or 'sentinel'

```python
REDIS_QUEUE_MODE = 'sentinel'
```

### REDIS_QUEUE_SENTINEL_INSTANCES

Sentinel server instances for the queued redis detector.

```python
REDIS_QUEUE_SENTINEL_INSTANCES = 'localhost:23679,localhost:23680'
```

### REDIS_QUEUE_SENTINEL_PASSWORD

Sentinel server password for the queued redis detector.

```python
REDIS_QUEUE_SENTINEL_PASSWORD = None
```

### REDIS_QUEUE_SENTINEL_MASTER_INSTANCE

Sentinel server master instance for the queued redis detector.

```python
REDIS_QUEUE_SENTINEL_MASTER_INSTANCE = 'masterinstance'
```

### REDIS_QUEUE_SENTINEL_MASTER_PASSWORD

Sentinel server master password for the queued redis detector.

```python
REDIS_QUEUE_SENTINEL_MASTER_PASSWORD = None
```

### REDIS_QUEUE_SENTINEL_MASTER_DB

Sentinel server master database index for the queued redis detector.

```python
REDIS_QUEUE_SENTINEL_MASTER_DB = 0
```

### REDIS_QUEUE_SENTINEL_SOCKET_TIMEOUT

Sentinel server socket timeout for the queued redis detector.

```python
REDIS_QUEUE_SENTINEL_SOCKET_TIMEOUT = 10.0
```

## Queueing - Amazon SQS

This queue will be removed in an upcoming release in favor of the open source
AWS plug-ins for thumbor.

### SQS_QUEUE_KEY_ID

Amazon AWS key id.

```python
SQS_QUEUE_KEY_ID = None
```

### SQS_QUEUE_KEY_SECRET

Amazon AWS key secret.

```python
SQS_QUEUE_KEY_SECRET = None
```

### SQS_QUEUE_REGION

Amazon AWS SQS region.

```python
SQS_QUEUE_REGION = 'us-east-1'
```

## Security Section

### SECURITY_KEY

This option specifies the security key that thumbor uses to sign secure URLs.

```python
SECURITY_KEY = "replace-this-with-a-secret-key"
```

Do not use the example value in production.

With `ALLOW_UNSAFE_URL = False`, thumbor does not start with an empty key,
whether it comes from this option, from the environment or from a key file (see
{ref}`security-key-file`).

### ALLOW_UNSAFE_URL

This option specifies that the /unsafe url should be available in this thumbor
instance. It is boolean (True or False).

```{warning}
It is **STRONGLY** recommended that you turn off this flag in production
environments, as this can lead to DDoS attacks against thumbor.
```

```python
ALLOW_UNSAFE_URL = False
```

## Loader Options Section

### FILE_LOADER_ROOT_PATH

In case you are using thumbor's built-in file loader, this is the option that
allows you to specify where to find the images.

```python
FILE_LOADER_ROOT_PATH = "/home/thumbor/images"
```

### HTTP_LOADER_DEFAULT_USER_AGENT

This option allows users to specify the default User-Agent that thumbor sends
when requesting images with the HTTP Loader. Its default is generated from the
installed thumbor version, in the form `Thumbor/<version>`.

```python
HTTP_LOADER_DEFAULT_USER_AGENT = "my-image-service/1.0"
```

### HTTP_LOADER_FORWARD_USER_AGENT

This option tells thumbor to forward the request user agent when requesting
images using the HTTP Loader. Defaults to False.

```python
HTTP_LOADER_FORWARD_USER_AGENT = False
```

## Storage Options Section

### STORAGE_EXPIRATION_SECONDS

This options specifies the default expiration time in seconds for the storage.

```python
STORAGE_EXPIRATION_SECONDS = 60  # 1 minute
```

With the file storage, `None` disables the expiration and `0` makes every file
count as expired. The same expiration applies to uploaded images when
`UPLOAD_PHOTO_STORAGE` is `thumbor.storages.file_storage` (directly or through
`thumbor.storages.mixed_storage`), since they are kept in
`FILE_STORAGE_ROOT_PATH` too. Expired files stay on disk until they are
replaced or removed; see {doc}`cleanup`.

### STORES_CRYPTO_KEY_FOR_EACH_IMAGE

This option specifies whether thumbor should store the key for each image (thus
allowing the image to be found even if the security key changes). This is a
boolean flag (True or False).

A stored key that is empty, or that holds only NUL bytes, is never used:
thumbor checks the URL as if no key had been stored for the image.

```{warning}
If this flag is set to False, it essentially means that whenever you change
the security key, for whatever reason, you just invalidated every single image
that's been generated before.

That may be ok if you have another service fetching stored images instead of
allowing thumbor to do it (as many of thumbor users do).
```

```python
STORES_CRYPTO_KEY_FOR_EACH_IMAGE = True
```

## File Storage Section

### FILE_STORAGE_ROOT_PATH

In case you are using thumbor's built-in file storage, this is the option that
allows you to specify where to save the images.

```python
FILE_STORAGE_ROOT_PATH = '/home/thumbor/storage'
```

## Result Storage Section

### RESULT_STORAGE_EXPIRATION_SECONDS

Expiration in seconds of generated images in the result storage.

```python
RESULT_STORAGE_EXPIRATION_SECONDS = 0
```

### RESULT_STORAGE_FILE_STORAGE_ROOT_PATH

Path where the Result storage will store generated images.

```python
RESULT_STORAGE_FILE_STORAGE_ROOT_PATH = '/tmp/thumbor/result_storage'
```

### RESULT_STORAGE_STORES_UNSAFE

Indicates whether unsafe requests should also be stored in the Result Storage.

```python
RESULT_STORAGE_STORES_UNSAFE = False
```

## Healthcheck

### HEALTHCHECK_ROUTE

The URL path to a healthcheck. This will return a 200 and the text 'WORKING'.

```python
HEALTHCHECK_ROUTE = '/status'
```

Will put the healthcheck response on `http://host:port/status`

The default route is `/healthcheck`.

## Logging

### THUMBOR_LOG_FORMAT

This option specifies the format to be used by logging messages sent from
thumbor.

```python
THUMBOR_LOG_FORMAT = '%(asctime)s %(name)s:%(levelname)s %(message)s'
```

### THUMBOR_LOG_DATE_FORMAT

This option specifies the date format to be used by logging messages sent from
thumbor.

```python
THUMBOR_LOG_DATE_FORMAT = '%Y-%m-%d %H:%M:%S'
```

## Error Handling

### USE_CUSTOM_ERROR_HANDLING

This configuration indicates whether thumbor should use a custom error handler.

```python
USE_CUSTOM_ERROR_HANDLING = False
```

### ERROR_HANDLER_MODULE

Error reporting module. Needs to contain a class called ErrorHandler with a
handle_error(context, handler, exception) method.

```python
ERROR_HANDLER_MODULE = 'thumbor.error_handlers.sentry'
```

## Error Handling - Sentry

### SENTRY_DSN_URL

Sentry thumbor project DSN, for example:
`http://user:password@localhost:9000/2`.

```python
SENTRY_DSN_URL = ''
```

### SENTRY_ENVIRONMENT

Sentry thumbor environment.

```python
SENTRY_ENVIRONMENT = 'staging'
```

## Upload

### UPLOAD_MAX_SIZE

Max size in bytes for images uploaded to thumbor. A larger upload gets
`412 Precondition Failed`.

When `UPLOAD_AUTH_REQUIRED` is enabled and this option is not `0`, the server
also uses it as the limit for the request body, so a client without a valid
upload token cannot make thumbor buffer a larger body. Tornado enforces that
limit by answering `400 Bad Request` and closing the connection before it
reads the body, so a client that is still sending the body can see a
connection reset instead of the status code, and thumbor only logs the refusal
at the `info` level. In every other case Tornado's default limit of 100 MB
applies to the request body.

```python
UPLOAD_MAX_SIZE = 0
```

### UPLOAD_ENABLED

Indicates whether thumbor should enable File uploads.

```python
UPLOAD_ENABLED = False
```

### UPLOAD_AUTH_REQUIRED

Indicates whether `POST`, `PUT` and `DELETE` requests to the upload API must
send an `Authorization: Bearer <token>` header with one of the tokens in
`UPLOAD_AUTH_TOKENS`. Requests without a valid token get `401 Unauthorized`.
`GET` and `HEAD` requests are not affected. When uploads are enabled and this
option is `True`, thumbor refuses to start if `UPLOAD_AUTH_TOKENS` is empty or
has an invalid token. When uploads are enabled and this option is `False`,
thumbor logs a warning at startup. See {doc}`how_to_upload_images`.

```python
UPLOAD_AUTH_REQUIRED = False
```

### UPLOAD_AUTH_TOKENS

The bearer tokens that the upload API accepts when `UPLOAD_AUTH_REQUIRED` is
`True`. Each token must be a non-empty ASCII string without whitespace. Use
long random values, such as the output of `secrets.token_urlsafe(32)`. thumbor
logs a warning at startup for tokens shorter than 32 characters. List more than
one token to rotate them without downtime: at the `debug` log level, thumbor
logs the index of the token that authorized each request, so you can confirm
that the old token is no longer used before removing it.

A comma-separated string such as `"first-token,second-token"` is also accepted,
so the tokens can come from an environment variable when
{ref}`environment overrides <override-config-through-environment-variable>` are
enabled. A token that contains a comma needs the list form.

```python
UPLOAD_AUTH_TOKENS = []
```

Keep the tokens out of the configuration file by reading them from the
environment, as described in {ref}`converting-environment-values`:

```python
import os

UPLOAD_AUTH_REQUIRED = True
UPLOAD_AUTH_TOKENS = os.environ["UPLOAD_AUTH_TOKENS"].split(",")
```

### UPLOAD_PHOTO_STORAGE

The type of storage to store uploaded images with.

```python
UPLOAD_PHOTO_STORAGE = 'thumbor.storages.file_storage'
```

### UPLOAD_DELETE_ALLOWED

Indicates whether image deletion should be allowed.

```python
UPLOAD_DELETE_ALLOWED = False
```

### UPLOAD_PUT_ALLOWED

Indicates whether image overwrite should be allowed.

```python
UPLOAD_PUT_ALLOWED = False
```

### UPLOAD_DEFAULT_FILENAME

Default filename for image uploaded.

```python
UPLOAD_DEFAULT_FILENAME = 'image'
```

### GC_INTERVAL

`GC_INTERVAL` is retained in the configuration registry for compatibility, but
the current Thumbor server does not consume it. Setting it has no effect. Use
runtime and container memory controls instead of relying on this option.

## Generate a configuration template

Generate the configuration template for the installed thumbor version with:

```bash
thumbor-config > ./thumbor.conf
```

The generated file is the authoritative list of built-in settings, defaults,
aliases and descriptions for that installed version. Keep custom Python code,
plugin settings and local overrides in your own `thumbor.conf`; regenerating
the template overwrites the destination selected by shell redirection.

{doc}`settings` shows the same list for the version this documentation
describes.
