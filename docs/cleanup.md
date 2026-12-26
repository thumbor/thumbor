# Cleaning expired files

The file storage and the file result storage never delete expired files. An
expired file is ignored, and it is only replaced when the same image is
requested again, so files that are not requested anymore stay on disk forever.

`thumbor-cleanup` deletes them. Run it periodically from the same machine, or
the same volumes, as thumbor:

```bash
# Report what would be deleted
thumbor-cleanup -c /etc/thumbor.conf --result-storage

# Delete it
thumbor-cleanup -c /etc/thumbor.conf --result-storage --delete
```

Without `--delete` it only reports the files it would delete. It reads the
same configuration file as the server; when `-c` is omitted it looks for
`thumbor.conf` the same way the server does, and `--use-environment` enables
the same environment overrides. Those only work for string settings such as
the root paths, so keep the expirations in the configuration file, or read the
environment inside it as described in {ref}`converting-environment-values`.

## Options

- `-c`, `--conf`: the thumbor configuration file.
- `--use-environment`: read string settings from environment variables named
  after them, like the server does. `--use-environment=True` is accepted too.
- `--environment-prefix`: read only the environment variables that start with
  this prefix, such as `THUMBOR_`, like the server does. Needs
  `--use-environment`; see {ref}`environment-prefix`.
- `--storage`: clean `FILE_STORAGE_ROOT_PATH` using
  `STORAGE_EXPIRATION_SECONDS`.
- `--result-storage`: clean `RESULT_STORAGE_FILE_STORAGE_ROOT_PATH` using
  `RESULT_STORAGE_EXPIRATION_SECONDS`.
- `--delete`: delete the files instead of only reporting them.
- `--include-uploads`: allow `--storage` when uploads are stored in the file
  storage. See below.
- `--older-than SECONDS`: use this age instead of the configured expiration.
  `--grace` is still added to it, so pass `--grace 0` to use the age as is.
- `--grace SECONDS`: extra age added to the expiration before a file is
  deleted. Defaults to 3600.
- `--temp-older-than SECONDS`: age after which leftover temporary files are
  deleted. Defaults to 3600.
- `-v`, `--verbose`: print every file that is deleted or would be deleted.

At least one of `--storage` and `--result-storage` is required. The command
exits with 0 on success, 1 when a file or directory could not be read or
deleted, and 2 for invalid arguments or a configuration it refuses to clean.

## What is deleted

A file is deleted when it is older than the expiration plus the grace period.
thumbor already treats such a file as expired and does not read it, so the
grace period keeps the command from removing a file that a running server has
just checked and is about to read. The file storage and the file result
storage also treat a file that disappears while they read it as missing, so a
request that races the command (for example with an `--older-than` shorter
than the configured expiration) gets a cache miss instead of an error.

When the expiration is `None`, zero or negative, only leftover temporary files
are deleted from that root unless `--older-than` is given. Note that thumbor
itself treats a `STORAGE_EXPIRATION_SECONDS` of zero as "every file is
expired", while `RESULT_STORAGE_EXPIRATION_SECONDS` of zero means "never
expires"; the cleanup command never reads a zero as a reason to delete
everything.

In the storage root, the command only considers the files the file storage
writes: images at `<2 hex digits>/<38 hex digits>`, their security key
(`.txt`) and detector (`.detectors.txt`) files, and temporary files. Anything
else under that root is left alone. The detector files of an image are deleted
together with it, and those whose image no longer exists are deleted once they
are old enough on their own. Security key files are never deleted while
`STORES_CRYPTO_KEY_FOR_EACH_IMAGE` is on: thumbor does not expire them, and
they are what keeps a URL signed before `SECURITY_KEY` changed valid, even
after the image itself is gone. With that option off thumbor never reads them,
so they are deleted like the detector files. The blacklist file is never
deleted, since it is configuration, not cache.

In the result root, the command only enters the directories the file result
storage creates there. In `default` and in the `auto_` directories, one per set
of automatic formats (such as `auto_webp`, the rest of the name being lowercase
letters, digits, `-` and `_`), only the files thumbor writes are considered:
`<2 hex digits>/<2 hex digits>/<36 hex digits>`. The legacy layout, in `v2` and
in `v2/webp`, names a result after its request and keeps it at
`<2 characters>/<2 characters>/<request>`, the two directories being the first
four characters of that request (`v2/un/sa/unsafe/...`): whatever is under a
directory whose name begins with those four characters is considered. A file in
the root itself, under any other directory, or with any other name or place
inside the directories above, is left alone. That includes what a thumbor older
than 4.0.2 stored, straight under the root, and a legacy result whose request
has fewer than four characters before its first slash or leaves its directory
through `..` segments.

In both roots, temporary files left behind by an interrupted write are deleted
after `--temp-older-than` seconds, even when the expiration is disabled. The
legacy layout is the exception: a temporary file there expires like any other
result.

The command does not follow symbolic links found inside a root, only deletes
regular files, never leaves the configured root and keeps every directory. A
root that is itself a symbolic link is cleaned at its target, which is where
thumbor reads and writes those files. When one root is inside the other,
cleaning the outer one skips the inner one. Each file is checked again right
before it is deleted, and one that was stored again since its directory was
listed is kept. Files that disappear while the command runs are ignored.

## Uploaded images

When `UPLOAD_ENABLED` is on and `UPLOAD_PHOTO_STORAGE` is
`thumbor.storages.file_storage`, or `thumbor.storages.mixed_storage` with
`MIXED_STORAGE_FILE_STORAGE` set to the file storage, uploaded images live in
`FILE_STORAGE_ROOT_PATH` next to the cached original images and expire with
the same `STORAGE_EXPIRATION_SECONDS`. They cannot be told apart on disk, so
`--storage` refuses to run unless `--include-uploads` is given. With it, every
uploaded image older than the expiration is deleted for good. Raise
`STORAGE_EXPIRATION_SECONDS` or leave the storage root alone if uploads must
be kept.

## Scheduling

With cron, for example in `/etc/cron.d/thumbor-cleanup`:

```text
17 3 * * * thumbor thumbor-cleanup -c /etc/thumbor.conf --result-storage --delete
```

With a systemd timer, `/etc/systemd/system/thumbor-cleanup.service`:

```ini
[Unit]
Description=Delete expired thumbor files

[Service]
Type=oneshot
User=thumbor
ExecStart=/usr/local/bin/thumbor-cleanup -c /etc/thumbor.conf --result-storage --delete
```

and `/etc/systemd/system/thumbor-cleanup.timer`:

```ini
[Unit]
Description=Run thumbor-cleanup daily

[Timer]
OnCalendar=daily
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
```

Then enable it with `systemctl enable --now thumbor-cleanup.timer`.

With a Kubernetes CronJob that mounts the same configuration and volume as the
thumbor deployment:

```yaml
apiVersion: batch/v1
kind: CronJob
metadata:
  name: thumbor-cleanup
spec:
  schedule: "17 3 * * *"
  concurrencyPolicy: Forbid
  jobTemplate:
    spec:
      template:
        spec:
          restartPolicy: OnFailure
          containers:
            - name: thumbor-cleanup
              image: ghcr.io/thumbor/thumbor:latest
              command:
                - thumbor-cleanup
                - -c
                - /etc/thumbor.conf
                - --result-storage
                - --delete
              volumeMounts:
                - name: config
                  mountPath: /etc/thumbor.conf
                  subPath: thumbor.conf
                - name: result-storage
                  mountPath: /data/result_storage
          volumes:
            - name: config
              configMap:
                name: thumbor-config
            - name: result-storage
              persistentVolumeClaim:
                claimName: thumbor-result-storage
```

## Without thumbor-cleanup

The result storage holds nothing but generated images, so `find` is enough
there, as long as nothing else shares its root: unlike `thumbor-cleanup`,
`find` deletes every old file it meets. For a one day expiration plus one hour
of grace (1500 minutes):

```bash
find /data/result_storage -type f -mmin +1500 -delete
```

Do not use this on the storage root: it also holds uploads, security key and
detector files, and the blacklist.
