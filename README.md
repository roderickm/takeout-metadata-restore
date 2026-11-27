# takeout-metadata-restore

Restore the real capture dates and locations of photos exported from Google
Photos with Google Takeout.

## The problem

Google Takeout writes each photo with the export date as its file time, and
the real capture time is stored only in a sidecar file named
`<photo>.supplemental-metadata.json`. Many photo apps, including Synology Photos,
read the file time or EXIF, so every photo appears to have been taken on the
day you exported it.

This tool reads the sidecars and writes the capture time back into each photo's
EXIF (or QuickTime metadata for videos), and into the file's modification time.

## What it writes

| Field | Images (JPEG, HEIC, PNG, GIF, WebP) | Videos (MP4, MOV, M4V, 3GP) |
|---|---|---|
| Capture date | `DateTimeOriginal`, `CreateDate`, `ModifyDate` in local time | QuickTime create/modify dates in UTC, plus `Keys:CreationDate` with local offset |
| Timezone offset | `OffsetTimeOriginal`, `OffsetTimeDigitized`, `OffsetTime` (JPEG and HEIC only) | included in `Keys:CreationDate` |
| Location | `GPS*` tags, only if the photo has no location (missing or 0,0) and the sidecar has one | not written |
| File times | modification and access time set to the capture time | same |

Pixel data is never re-encoded. ExifTool rewrites only the metadata, and it
runs with `-overwrite_original`, so no `_original` backup copies are kept.

## Requirements

- Python 3.9 or newer
- [ExifTool](https://exiftool.org) on your `PATH` (or pass `--exiftool`)
  - macOS: `brew install exiftool`
  - Debian/Ubuntu: `sudo apt install libimage-exiftool-perl`
  - Windows: download from exiftool.org
- `pip install -r requirements.txt`, which installs:
  - `timezonefinder` (optional), to find a photo's timezone from its GPS
    coordinates. Without it, photos with GPS but no EXIF offset fall back to
    `--default-tz`.
  - `tzdata` on Windows only, because Windows has no system timezone database.

## Usage

**Back up your export first.** The tool modifies files in place. Keep the
original Takeout zip or a copy of the folder.

```sh
# 1. Preview the plan without changing anything
python3 takeout_restore.py "Takeout/Google Photos" --default-tz America/New_York --dry-run

# 2. Run it
python3 takeout_restore.py "Takeout/Google Photos" --default-tz America/New_York
```

Options:

- `--default-tz ZONE` (required) - IANA timezone for photos with no timezone
  clue (no EXIF offset and no GPS), for example `America/New_York` or
  `Europe/Berlin`. Use the zone where you took most of the photos. **Choose it
  before the first real run:** a later run treats the offsets the first run
  wrote as the camera's own and keeps them.
- `--dry-run` - print the plan, how many files rely on each timezone rule, and
  the first 20 matches; change nothing.
- `--start N`, `--limit N` - process a slice of the sorted file list. Useful for
  large exports or slow drives.
- `--log PATH` - write the per-file TSV log here (default:
  `restore-log-<time>.tsv` in the current folder).
- `--exiftool PATH` - use a specific ExifTool binary.

The run ends by re-reading every file and reporting any mismatch. The exit code
is `1` if any mismatch is found, `0` otherwise.

## How the timezone is chosen

For each photo, the first match wins:

1. `OffsetTimeOriginal` already in the file (camera or phone wrote it).
2. The offset implied by the file's existing local `DateTimeOriginal` compared
   with the UTC capture time. This only counts if the difference is a whole
   number of quarter hours.
3. The timezone at the photo's GPS coordinates (needs `timezonefinder`).
4. `--default-tz`.

The log's `tz_source` column shows which rule applied to each file.

## Matching sidecars to photos

The tool tries these names, in order:

1. `IMG_1.JPG.supplemental-metadata.json` (current Takeout format)
2. `IMG_1.JPG.json` (older Takeout format)
3. Duplicates: `IMG_1(1).JPG` uses `IMG_1.JPG.supplemental-metadata(1).json`
4. Truncated names: Google shortens long sidecar names. The tool then matches
   on the `title` field, and only when exactly one sidecar fits.

Files without a usable sidecar are skipped and listed in the log.

## Known limits

- **Wrong file extensions.** Some exports contain JPEG data named `.PNG` or
  `.WEBP`. ExifTool refuses to write EXIF into them, so only the file time is
  set. The log marks these `exif_error`.
- **Formats without offset tags.** PNG, GIF and WebP don't store timezone
  offsets, so they get the local date and time only.
- **Edited copies and Live Photo videos are skipped.** Google exports edited
  photos as `IMG_1-edited.jpg` and Live Photo motion clips as `IMG_1.MP4`
  beside `IMG_1.HEIC`, often without a sidecar of their own. These keep their
  export date and appear in the log as `no_sidecar`.
- **Videos get no location.** Only QuickTime dates are written.
- **Creation (birth) time is not set directly.** On macOS, Finder's Created date
  usually moves back when the modification time is set earlier. Linux and
  Windows leave it unchanged. Apps that read EXIF or modification time will
  show the right date.
- **Photo apps may cache old dates.** Synology Photos, Immich and similar apps
  may need a re-index or re-import before they show the corrected dates.
- **Google sidecars are not always correct.** The tool trusts
  `photoTakenTime`. If Google got it wrong for a photo, that photo will be wrong
  too.

## Troubleshooting

- **`Temporary file already exists`.** An earlier run was interrupted. ExifTool
  leaves a `<name>_exiftool_tmp` file behind. If the photo itself looks right,
  delete the `_exiftool_tmp` file and rerun.
- **Ran with the wrong `--default-tz`.** Rerunning with a different zone does
  not change files already processed, because their offsets now look like
  camera offsets. Restore those files from your backup, then rerun.
- **Run is slow or stalls.** Network drives and cloud-synced folders are slow
  for many small writes. Use `--start` and `--limit` to process the export in
  chunks; the tool is safe to rerun because it is idempotent.

## Tests

```sh
pip install -r requirements-dev.txt
python3 -m pytest
```

The end-to-end tests run real ExifTool and Pillow. They are skipped if ExifTool
is not installed.

## Licence

MIT. See [LICENSE](LICENSE).

This project is not affiliated with Google, Synology or ExifTool. ExifTool is
the work of Phil Harvey and is distributed under its own licence.
