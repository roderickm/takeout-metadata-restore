#!/usr/bin/env python3
"""Restore capture dates and GPS in a Google Takeout photo export.

Google Takeout replaces each photo's file times with the export date and keeps
the real capture time in a sidecar file (``*.supplemental-metadata.json``).
This tool reads those sidecars and writes the capture time back into:

  * EXIF (images) or QuickTime (videos): DateTimeOriginal/CreateDate/ModifyDate,
    with timezone offset tags so the local wall-clock time is correct;
  * GPS (images only), when the photo has no location and the sidecar does;
  * the file's modification and access times.

Pixel data is never re-encoded: ExifTool rewrites only the metadata.
See README.md for details.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    from timezonefinder import TimezoneFinder
except ImportError:  # optional; without it GPS-based timezones are skipped
    TimezoneFinder = None

IMAGE_EXT = {'.jpg', '.jpeg', '.heic', '.png', '.gif', '.webp'}
VIDEO_EXT = {'.mp4', '.mov', '.m4v', '.3gp'}
MEDIA_EXT = IMAGE_EXT | VIDEO_EXT
OFFSET_EXT = {'.jpg', '.jpeg', '.heic'}  # formats that can hold an offset tag
EXIF_FMT = '%Y:%m:%d %H:%M:%S'
DUPLICATE_RE = re.compile(r'^(.*)\((\d+)\)(\.[^.]+)$')
SUCCESS_RE = re.compile(r'^\s*1 (image )?files? updated', re.M)
BATCH = 400
LOG_COLUMNS = ['file', 'sidecar', 'status', 'local_time', 'offset', 'tz_source', 'gps', 'error']


def read_json(path):
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def parse_offset(text):
    """'+05:30' -> 330, '-04:00' -> -240. Returns None if not an offset."""
    m = re.fullmatch(r'([+-])(\d{2}):(\d{2})', str(text).strip())
    if not m:
        return None
    minutes = int(m[2]) * 60 + int(m[3])
    return minutes if m[1] == '+' else -minutes


def format_offset(minutes):
    sign = '+' if minutes >= 0 else '-'
    hours, mins = divmod(abs(minutes), 60)
    return f'{sign}{hours:02d}:{mins:02d}'


def implied_offset(exif_datetime, utc):
    """Offset (minutes) implied by a camera's local DateTimeOriginal, or None.

    Accepted only when the difference is a whole number of quarter hours
    (within two minutes), which is what real timezone offsets look like.
    """
    try:
        naive = dt.datetime.strptime(str(exif_datetime)[:19], EXIF_FMT)
    except ValueError:
        return None
    diff = (naive - utc.replace(tzinfo=None)).total_seconds()
    minutes = round(diff / 900) * 15
    if abs(diff - minutes * 60) <= 120 and -720 <= minutes <= 840:
        return minutes
    return None


def has_location(lat, lon):
    """True unless both coordinates are missing or zero (0,0 means "no fix")."""
    def nonzero(v):
        try:
            return float(v) != 0.0
        except (TypeError, ValueError):
            return False
    return nonzero(lat) or nonzero(lon)


def find_sidecar(media_path, title_cache):
    """Return the sidecar JSON path for a media file, or None.

    Tries, in order: exact name, old-style name, the "(n)" duplicate pattern
    (IMG(1).JPG -> IMG.JPG.supplemental-metadata(1).json), and finally a
    truncated sidecar name matched by its "title" field.
    """
    folder, name = os.path.split(media_path)
    candidates = [name + '.supplemental-metadata.json', name + '.json']
    m = DUPLICATE_RE.match(name)
    if m:
        base, n, ext = m.groups()
        candidates += [f'{base}{ext}.supplemental-metadata({n}).json',
                       f'{base}{ext}({n}).json']
    for candidate in candidates:
        path = os.path.join(folder, candidate)
        if os.path.isfile(path):
            return path

    if folder not in title_cache:
        index = {}
        for f in os.listdir(folder):
            # Skip "(n)" duplicates: their title is the original file's name.
            if f.endswith('.json') and 'supplemental' in f and '(' not in f:
                path = os.path.join(folder, f)
                try:
                    title = read_json(path).get('title')
                except (OSError, ValueError):
                    continue
                index.setdefault(title, []).append(path)
        title_cache[folder] = index
    hits = title_cache[folder].get(name, [])
    return hits[0] if len(hits) == 1 else None


class Restorer:
    def __init__(self, exiftool, default_tz='UTC'):
        self.exiftool = exiftool
        try:
            ZoneInfo(default_tz)  # fail early on a bad timezone name
        except ZoneInfoNotFoundError:
            raise SystemExit(f'Unknown timezone: {default_tz!r}')
        self.default_tz = default_tz
        self._finder = TimezoneFinder(in_memory=True) if TimezoneFinder else None
        self._title_cache = {}

    # ---- ExifTool helpers -------------------------------------------------

    def exif(self, args):
        cmd = [self.exiftool, '-charset', 'filename=UTF8'] + args
        return subprocess.run(cmd, capture_output=True, text=True,
                              encoding='utf-8', errors='replace')

    def _batch_json(self, paths, tags):
        """Read tags for many files, in batches, keyed by file path."""
        out = {}
        for i in range(0, len(paths), BATCH):
            chunk = paths[i:i + BATCH]
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', delete=False,
                                             suffix='.args') as fh:
                fh.write('\n'.join(chunk) + '\n')
                listfile = fh.name
            try:
                r = self.exif(['-j', '-n'] + ['-' + t for t in tags] + ['-@', listfile])
            finally:
                os.unlink(listfile)
            if r.stdout.strip():
                for rec in json.loads(r.stdout):
                    out[rec['SourceFile']] = rec
        return out

    def read_existing(self, paths):
        return self._batch_json(paths, ['DateTimeOriginal', 'OffsetTimeOriginal',
                                        'GPSLatitude', 'GPSLongitude'])

    # ---- Planning -----------------------------------------------------------

    def tz_offset(self, tz_name, utc):
        offset = utc.astimezone(ZoneInfo(tz_name)).utcoffset()
        return int(offset.total_seconds() // 60)

    def choose_offset(self, existing, utc, lat, lon, has_geo):
        """Return (offset_minutes, source) for a capture time."""
        parsed = parse_offset(existing.get('OffsetTimeOriginal', ''))
        if parsed is not None:
            return parsed, 'exif_offset'
        if existing.get('DateTimeOriginal'):
            implied = implied_offset(existing['DateTimeOriginal'], utc)
            if implied is not None:
                return implied, 'exif_datetime'
        if has_geo and self._finder is not None:
            name = self._finder.timezone_at(lng=lon, lat=lat)
            if name:
                return self.tz_offset(name, utc), 'gps_tz:' + name
        return self.tz_offset(self.default_tz, utc), 'default_tz:' + self.default_tz

    def build_plan(self, path, meta, existing):
        ts = int(meta['photoTakenTime']['timestamp'])
        utc = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
        geo = meta.get('geoData') or {}
        lat = float(geo.get('latitude') or 0.0)
        lon = float(geo.get('longitude') or 0.0)
        alt = float(geo.get('altitude') or 0.0)
        has_geo = not (lat == 0.0 and lon == 0.0)  # Google writes 0,0 for "no location"
        ext = os.path.splitext(path)[1].lower()
        offset, tz_source = self.choose_offset(existing, utc, lat, lon, has_geo)
        local = (utc + dt.timedelta(minutes=offset)).strftime(EXIF_FMT)
        plan = {'path': path, 'ts': ts, 'ext': ext, 'local': local,
                'offset': format_offset(offset), 'tz_source': tz_source,
                'gps': '', 'args': [], 'check': {}}

        if ext in VIDEO_EXT:
            utc_str = utc.strftime(EXIF_FMT)  # QuickTime dates are stored in UTC
            plan['args'] = ['-overwrite_original']
            for tag in ['QuickTime:CreateDate', 'QuickTime:ModifyDate',
                        'QuickTime:TrackCreateDate', 'QuickTime:TrackModifyDate',
                        'QuickTime:MediaCreateDate', 'QuickTime:MediaModifyDate']:
                plan['args'].append(f'-{tag}={utc_str}')
            plan['args'].append(f'-Keys:CreationDate={local}{format_offset(offset)}')
            plan['check'] = {'CreateDate': utc_str}
            return plan

        args = ['-overwrite_original',
                f'-DateTimeOriginal={local}', f'-CreateDate={local}',
                f'-ModifyDate={local}']
        if ext in OFFSET_EXT:
            args += [f'-OffsetTimeOriginal={format_offset(offset)}',
                     f'-OffsetTimeDigitized={format_offset(offset)}',
                     f'-OffsetTime={format_offset(offset)}']
            plan['check']['OffsetTimeOriginal'] = format_offset(offset)
        plan['check']['DateTimeOriginal'] = local
        if has_geo and not has_location(existing.get('GPSLatitude'), existing.get('GPSLongitude')):
            args += [f'-GPSLatitude={abs(lat)}', f'-GPSLatitudeRef={"N" if lat >= 0 else "S"}',
                     f'-GPSLongitude={abs(lon)}', f'-GPSLongitudeRef={"E" if lon >= 0 else "W"}']
            if alt:
                args += [f'-GPSAltitude={abs(alt)}', f'-GPSAltitudeRef={0 if alt >= 0 else 1}']
            plan['gps'] = f'{lat:.6f},{lon:.6f}'
        plan['args'] = args
        return plan

    # ---- Applying and verifying ------------------------------------------

    def apply(self, plan):
        """Write metadata and file times. Returns (status, error_text)."""
        status, err = 'ok', ''
        if plan['args']:
            r = self.exif(plan['args'] + [plan['path']])
            if not SUCCESS_RE.search(r.stdout):
                status = 'exif_error'
                err = (r.stderr or r.stdout).strip()[:300]
            elif r.stderr.strip():
                err = r.stderr.strip()[:300]
        # Set file times even if EXIF was refused: for those files the
        # modification time is the only date they carry.
        os.utime(plan['path'], (plan['ts'], plan['ts']))
        return status, err

    def verify(self, plans):
        """Re-read every written file. Returns a list of mismatches."""
        problems = []
        for i in range(0, len(plans), BATCH):
            chunk = plans[i:i + BATCH]
            recs = self._batch_json([p['path'] for p in chunk],
                                    ['DateTimeOriginal', 'OffsetTimeOriginal', 'CreateDate'])
            for p in chunk:
                rec = recs.get(p['path'], {})
                for key, expected in p['check'].items():
                    got = str(rec.get(key, ''))
                    same = got == expected if key == 'OffsetTimeOriginal' else got[:19] == expected[:19]
                    if not same:
                        problems.append((p['path'], key, expected, got))
                mtime = int(os.stat(p['path']).st_mtime)
                if abs(mtime - p['ts']) > 2:  # FAT32 stores file times in 2-second steps
                    problems.append((p['path'], 'mtime', p['ts'], mtime))
        return problems

    # ---- Whole-tree run ---------------------------------------------------

    def collect(self, root):
        media = []
        for folder, _, files in os.walk(root):
            for f in files:
                if os.path.splitext(f)[1].lower() in MEDIA_EXT:
                    media.append(os.path.join(folder, f))
        return sorted(media)

    def plan_tree(self, root, start=0, limit=0):
        """Match media to sidecars and build plans. Returns (plans, skipped)."""
        media = self.collect(root)[start:]
        if limit:
            media = media[:limit]
        matched, skipped = [], []
        for path in media:
            sidecar = find_sidecar(path, self._title_cache)
            if not sidecar:
                skipped.append((path, '', 'no_sidecar'))
                continue
            try:
                meta = read_json(sidecar)
            except (OSError, ValueError):
                skipped.append((path, sidecar, 'bad_sidecar'))
                continue
            if not (meta.get('photoTakenTime') or {}).get('timestamp'):
                skipped.append((path, sidecar, 'no_photoTakenTime'))
                continue
            matched.append((path, sidecar, meta))
        existing = self.read_existing([p for p, _, _ in matched])
        plans = [(self.build_plan(p, meta, existing.get(p, {})), os.path.basename(s))
                 for p, s, meta in matched]
        return plans, skipped

    def run(self, root, log_path, start=0, limit=0, dry_run=False, progress=print):
        plans, skipped = self.plan_tree(root, start, limit)
        if dry_run:
            return {'planned': len(plans), 'skipped': skipped, 'plans': plans}

        results = []
        for n, (plan, sidecar) in enumerate(plans, 1):
            status, err = self.apply(plan)
            if status != 'ok':
                plan['check'] = {}  # EXIF not written; verify the file time only
            results.append((plan, sidecar, status, err))
            if n % 100 == 0:
                progress(f'  processed {n}/{len(plans)}')

        problems = self.verify([plan for plan, _, _, _ in results])
        with open(log_path, 'w', encoding='utf-8') as fh:
            fh.write('\t'.join(LOG_COLUMNS) + '\n')
            for plan, sidecar, status, err in results:
                row = [os.path.relpath(plan['path'], root), sidecar, status, plan['local'],
                       plan['offset'], plan['tz_source'], plan['gps'], err]
                fh.write('\t'.join(row) + '\n')
            for path, sidecar, reason in skipped:
                row = [os.path.relpath(path, root), os.path.basename(sidecar), reason,
                       '', '', '', '', '']
                fh.write('\t'.join(row) + '\n')
        return {'planned': len(plans), 'skipped': skipped, 'results': results,
                'problems': problems, 'log': log_path}


def find_exiftool(explicit):
    path = explicit or shutil.which('exiftool')
    if not path or not os.path.isfile(path):
        raise SystemExit('ExifTool not found. Install it (for example: brew install exiftool '
                         'on macOS, or apt install libimage-exiftool-perl) or pass --exiftool.')
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('root', help='folder containing the Takeout photos (e.g. "Takeout/Google Photos")')
    ap.add_argument('--default-tz', required=True, metavar='ZONE',
                    help='IANA timezone for photos with no timezone clue (no EXIF offset, no GPS), '
                         'e.g. America/New_York. Choose it before the first real run: offsets '
                         'written by a run are kept by later runs.')
    ap.add_argument('--exiftool', help='path to the exiftool binary (default: found on PATH)')
    ap.add_argument('--dry-run', action='store_true', help='show the plan without changing files')
    ap.add_argument('--start', type=int, default=0, help='skip this many files (sorted order)')
    ap.add_argument('--limit', type=int, default=0, help='process at most this many files')
    ap.add_argument('--log', help='TSV log path (default: restore-log-<time>.tsv in the current folder)')
    args = ap.parse_args(argv)

    if not os.path.isdir(args.root):
        raise SystemExit(f'Not a folder: {args.root}')
    restorer = Restorer(find_exiftool(args.exiftool), args.default_tz)
    if restorer._finder is None:
        print('Note: timezonefinder is not installed; GPS-based timezones will be skipped '
              '(pip install timezonefinder).')

    if args.dry_run:
        info = restorer.run(args.root, log_path=None, start=args.start, limit=args.limit, dry_run=True)
        print(f'media files with sidecar: {info["planned"]}  skipped: {len(info["skipped"])}')
        sources = {}
        for plan, _ in info['plans']:
            key = plan['tz_source'].split(':')[0]
            sources[key] = sources.get(key, 0) + 1
        print('timezone source counts:', ', '.join(f'{k}={v}' for k, v in sorted(sources.items())))
        for plan, sidecar in info['plans'][:20]:
            print(os.path.relpath(plan['path'], args.root), '|', plan['local'], plan['offset'],
                  plan['tz_source'], '| gps:', plan['gps'] or '-')
        return 0

    log_path = args.log or time.strftime('restore-log-%Y%m%d-%H%M%S.tsv')
    info = restorer.run(args.root, log_path, start=args.start, limit=args.limit)
    results = info['results']
    errors = [r for r in results if r[2] != 'ok']
    print(f'files written: {len(results) - len(errors)}  EXIF not written: {len(errors)}  '
          f'skipped (no sidecar or bad data): {len(info["skipped"])}')
    print(f'verification mismatches: {len(info["problems"])}')
    for problem in info['problems'][:20]:
        print('  MISMATCH', problem)
    print('log:', info['log'])
    return 1 if info['problems'] else 0


if __name__ == '__main__':
    sys.exit(main())
