# Security

thumbor's team is very concerned about security and vulnerabilities of the
service. Even though the team strives to cover most scenarios, if you find any
flaws or vulnerabilities, please contact the team or
[create an issue](https://github.com/thumbor/thumbor/issues).

## URL Tampering

Consider the following URL for an image:
`http://some.server.com/unsafe/300x300/smart/path/to/image.jpg`.

Now let's say that some malicious user wants to overload your service. He can
easily ask for other sizes in loops or worse, like:

```
http://some.server.com/unsafe/300x301/smart/path/to/image.jpg
http://some.server.com/unsafe/300x302/smart/path/to/image.jpg
http://some.server.com/unsafe/300x303/smart/path/to/image.jpg
...
http://some.server.com/unsafe/300x9999/smart/path/to/image.jpg
...
http://some.server.com/unsafe/9999x9999/smart/path/to/image.jpg
```

And that's not even counting varying the available options.

Other than that, the user can ask for images that do not exist, thus forcing us
to perform useless http GET operations or filesystem operations.

We classified both scenarios above as **URL Tampering**.

### Stopping Tampering

In order to prevent users from tampering with the URL, thumbor provides a
configuration called `SECURITY_KEY`. This is the key used to generate a
[hash-based message authentication code][hmac].

The process is very straightforward. The web server that has the page using
thumbor's image generates an authentication code for the options and image url,
using the **SECURITY_KEY**.

When end-users access the page and thus load the image, thumbor generates an
authentication code for the same options and image url, using the same
**SECURITY_KEY**. If both authentication codes match, thumbor processes it.

The secure endpoint looks like this:
`/<authentication code with 28 characters>/300x200/smart/path/to/image.jpg`.

Anyone can sign URLs with a key that holds nothing. So thumbor does not start
with an empty key when `ALLOW_UNSAFE_URL` is `False`. When it is `True`, thumbor
starts and logs a warning, since the unsafe endpoint needs no key. An empty key
is an empty `SECURITY_KEY`, in the conf file or in the environment, or a key
file that is empty or holds only spaces, tabs or line breaks. A key made only of
NUL bytes counts as empty too: HMAC pads a short key with NUL bytes, so such a
key, up to 64 bytes long, signs like an empty one.

(security-key-file)=

### Loading the key from a file

The key can also come from a file, through the `-k`/`--keyfile` server option.
When set, the key file takes precedence over `SECURITY_KEY`. Before reading the
file, thumbor checks its path:

- An absolute path works from any working directory, but the file, symlinks
  followed, must stay under the path's parent directory:
  `/etc/thumbor/thumbor.key` may link to `/etc/thumbor/keys/current` but not to
  `/root/thumbor.key`.
- A relative path, symlinks followed, must stay under the directory thumbor was
  started from.

A path that breaks either rule stops thumbor at startup.

The file may be a pipe, so a command can supply the key without writing it to
disk: `thumbor -k <(command-that-prints-the-key)`.

What thumbor inherits on a descriptor from whoever starts it, through
`/dev/stdin` or `/dev/fd/N`, is read wherever it lives, because that was their
choice: `thumbor -k /dev/stdin < /run/secrets/thumbor.key`. A link to one of
those paths is followed like the path itself. A file on a descriptor that is
close-on-exec, which is how Python opens one, or anything thumbor cannot read
from, such as a log on the standard output, does not count, and its path is
checked like any other. A program that runs thumbor in its own process can hand
the key over in a pipe it opened, but has to make the descriptor of a file
inheritable first (`os.set_inheritable`).

To read the key thumbor opens the descriptor a second time, through its own
entry and not through a link that led to it, so the user it runs as has to be
allowed to read the file. Give a named pipe to `-k` by its own path: on a
descriptor it would be opened a second time, and thumbor could wait at startup
for a writer that already left.

### HMAC method

We intend to supply toolkits in many languages that automate the signing
process, but we might need help from the community in this direction.

**thumbor uses standard HMAC with SHA1 signing.**

Let's use as an example the url
`http://some.server.com/unsafe/300x200/smart/path/to/image.jpg`.

In order to convert that to a "safe" url, we must sign the part
`300x200/smart/path/to/image.jpg`:

1. Generate a `signature` of that part using HMAC-SHA1 with the
   **SECURITY_KEY**.
1. Encode the `signature` as base64. thumbor uses `urlsafe_b64encode` method of
   the native python's base64 module. This method replaces some characters in
   the base64 string so it becomes more url friendly.
1. Append the `encoded_signature` to the beginning of the URL, like:
   `/1234567890123456789012345678/300x200/smart/path/to/image.jpg`.

That last part gives you the new URL:
`http://thumbor-server/1234567890123456789012345678/300x200/smart/path/to/image.jpg`.
Notice that the url includes the options part `300x200/smart`. That's required
for thumbor to generate an authentication code to match the one that signs the
image (`1234567890123456789012345678`).

**The code included in this documentation is illustrational and should not be
used for any purposes.**

The description of the base64 method is:
[reference](http://docs.python.org/library/base64.html)

```
base64.urlsafe_b64encode(s)
Encode string s using a URL-safe alphabet, which substitutes
- instead of + and _ instead of / in the standard Base64 alphabet.
The result can still contain =.
```

## Loading Images over HTTPS

The default http_loader loads images by default over http. To change the default
to https, use the https_loader instead. To enforce https, use the
strict_https_loader. Check the {doc}`image_loader` page for more details.

## Libraries

There are implementations of url generators in various languages, take a look at
the {doc}`libraries` page to find information about them.

[hmac]: http://en.wikipedia.org/wiki/Hash-based_message_authentication_code
