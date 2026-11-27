"""Runs ExifTool and Pillow for real. Skipped if either is missing."""
import json
import os
import shutil
import subprocess

import pytest

from takeout_restore import Restorer, main

PIL = pytest.importorskip('PIL.Image')
EXIFTOOL = shutil.which('exiftool')
pytestmark = pytest.mark.skipif(EXIFTOOL is None, reason='exiftool not installed')

TS = 1773498333  # 2026-03-14 14:25:33 UTC  ->  10:25:33 at -04:00 (Eastern, DST)


def make_export(root):
    photos = root / 'Photos from 2026'
    photos.mkdir(parents=True)
    PIL.new('RGB', (16, 16), (200, 30, 30)).save(photos / 'IMG_9.jpg', 'JPEG')
    sidecar = {'title': 'IMG_9.jpg', 'photoTakenTime': {'timestamp': str(TS)},
               'creationTime': {'timestamp': '1795756756'},
               'geoData': {'latitude': 34.905, 'longitude': -82.179, 'altitude': 0.0}}
    (photos / 'IMG_9.jpg.supplemental-metadata.json').write_text(json.dumps(sidecar))
    return photos / 'IMG_9.jpg'


def read_tags(path):
    out = subprocess.run([EXIFTOOL, '-j', '-n', '-DateTimeOriginal', '-OffsetTimeOriginal',
                          '-GPSLatitude', str(path)], capture_output=True, text=True).stdout
    return json.loads(out)[0]


def test_round_trip_sets_exif_and_file_time(tmp_path):
    media = make_export(tmp_path)
    r = Restorer(EXIFTOOL, 'America/Chicago')
    info = r.run(str(tmp_path), log_path=str(tmp_path / 'log.tsv'))
    assert info['problems'] == []
    assert int(os.stat(media).st_mtime) == TS

    tags = read_tags(media)
    assert tags['DateTimeOriginal'] == '2026:03:14 10:25:33'
    assert tags['OffsetTimeOriginal'] == '-04:00'
    assert abs(tags['GPSLatitude'] - 34.905) < 0.001


def test_second_run_changes_nothing(tmp_path):
    make_export(tmp_path)
    r = Restorer(EXIFTOOL, 'UTC')
    r.run(str(tmp_path), log_path=str(tmp_path / 'a.tsv'))
    info = r.run(str(tmp_path), log_path=str(tmp_path / 'b.tsv'))
    assert info['problems'] == []


def test_dry_run_leaves_files_alone(tmp_path):
    media = make_export(tmp_path)
    before = os.stat(media).st_mtime
    Restorer(EXIFTOOL, 'UTC').run(str(tmp_path), log_path=None, dry_run=True)
    assert os.stat(media).st_mtime == before
    assert read_tags(media).get('DateTimeOriginal') is None


def test_cli_requires_default_tz(tmp_path):
    make_export(tmp_path)
    with pytest.raises(SystemExit):
        main([str(tmp_path), '--dry-run'])


def test_cli_dry_run(tmp_path, capsys):
    make_export(tmp_path)
    assert main([str(tmp_path), '--dry-run', '--default-tz', 'America/Chicago']) == 0
    out = capsys.readouterr().out
    assert 'media files with sidecar: 1' in out
    assert 'timezone source counts:' in out
