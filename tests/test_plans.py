from takeout_restore import Restorer

TS = 1773498333  # 2026-03-14 14:25:33 UTC
META = {'photoTakenTime': {'timestamp': str(TS)}, 'geoData': {'latitude': 0.0, 'longitude': 0.0}}


def restorer():
    return Restorer('exiftool-not-run', 'UTC')


def test_image_plan_writes_local_time_and_offset():
    plan = restorer().build_plan('/x/a.jpg', META, {'OffsetTimeOriginal': '-04:00'})
    assert plan['local'] == '2026:03:14 10:25:33'
    assert plan['offset'] == '-04:00'
    assert '-DateTimeOriginal=2026:03:14 10:25:33' in plan['args']
    assert '-OffsetTimeOriginal=-04:00' in plan['args']
    assert plan['check']['DateTimeOriginal'] == '2026:03:14 10:25:33'


def test_gps_written_only_when_missing_from_photo():
    meta = dict(META, geoData={'latitude': 34.9, 'longitude': -82.2, 'altitude': 0.0})
    plan = restorer().build_plan('/x/a.jpg', meta, {})
    assert '-GPSLatitude=34.9' in plan['args']
    assert '-GPSLatitudeRef=N' in plan['args']
    assert '-GPSLongitudeRef=W' in plan['args']

    untouched = restorer().build_plan('/x/a.jpg', meta, {'GPSLatitude': 34.9, 'GPSLongitude': -82.2})
    assert not any(a.startswith('-GPSLatitude=') for a in untouched['args'])


def test_video_plan_uses_utc_quicktime_dates_and_local_keys_date():
    plan = restorer().build_plan('/x/clip.mov', META, {})
    assert '-QuickTime:CreateDate=2026:03:14 14:25:33' in plan['args']
    assert '-Keys:CreationDate=2026:03:14 14:25:33+00:00' in plan['args']
    assert plan['check'] == {'CreateDate': '2026:03:14 14:25:33'}


def test_png_plan_skips_offset_tags():
    plan = restorer().build_plan('/x/a.png', META, {})
    assert not any('OffsetTimeOriginal' in a for a in plan['args'])
    assert 'OffsetTimeOriginal' not in plan['check']


def test_zero_gps_in_photo_counts_as_no_location():
    meta = dict(META, geoData={'latitude': 34.9, 'longitude': -82.2, 'altitude': 0.0})
    plan = restorer().build_plan('/x/a.jpg', meta, {'GPSLatitude': 0, 'GPSLongitude': 0})
    assert '-GPSLatitude=34.9' in plan['args']


def test_sidecar_without_location_writes_no_gps():
    plan = restorer().build_plan('/x/a.jpg', META, {})
    assert not any(a.startswith('-GPS') for a in plan['args'])
