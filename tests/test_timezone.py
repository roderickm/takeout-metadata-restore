import datetime as dt

from takeout_restore import Restorer, format_offset, implied_offset, parse_offset

UTC_1425 = dt.datetime(2026, 3, 14, 14, 25, 33, tzinfo=dt.timezone.utc)


def restorer(default_tz='America/Chicago'):
    return Restorer('exiftool-not-run', default_tz)


def test_parse_and_format_offsets_round_trip():
    assert parse_offset('-04:00') == -240
    assert parse_offset('+05:30') == 330
    assert format_offset(-240) == '-04:00'
    assert format_offset(330) == '+05:30'


def test_parse_offset_rejects_non_offsets():
    assert parse_offset('') is None
    assert parse_offset('Z') is None
    assert parse_offset(None) is None


def test_implied_offset_from_camera_clock():
    assert implied_offset('2026:03:14 10:25:33', UTC_1425) == -240


def test_implied_offset_rejects_unrelated_clock():
    # Three days off is not a timezone; the camera clock is ignored.
    assert implied_offset('2026:03:17 10:25:33', UTC_1425) is None


def test_exif_offset_wins_over_everything():
    r = restorer()
    offset, src = r.choose_offset({'OffsetTimeOriginal': '+01:00'}, UTC_1425, 0, 0, False)
    assert (offset, src) == (60, 'exif_offset')


def test_exif_datetime_used_when_no_offset_tag():
    r = restorer()
    offset, src = r.choose_offset({'DateTimeOriginal': '2026:03:14 10:25:33'},
                                  UTC_1425, 0, 0, False)
    assert (offset, src) == (-240, 'exif_datetime')


def test_default_timezone_used_without_clues():
    r = restorer('America/Chicago')
    offset, src = r.choose_offset({}, UTC_1425, 0, 0, False)
    # US daylight time began 8 March 2026, so 14 March is CDT (-05:00).
    assert offset == -300
    assert src == 'default_tz:America/Chicago'
