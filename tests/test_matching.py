import json

from takeout_restore import find_sidecar


def write_json(path, title, ts=1700000000):
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump({'title': title, 'photoTakenTime': {'timestamp': str(ts)}}, fh)


def touch(path):
    with open(path, 'wb') as fh:
        fh.write(b'x')


def test_exact_sidecar(tmp_path):
    media = tmp_path / 'IMG_1.jpg'
    touch(media)
    sidecar = tmp_path / 'IMG_1.jpg.supplemental-metadata.json'
    write_json(sidecar, 'IMG_1.jpg')
    assert find_sidecar(str(media), {}) == str(sidecar)


def test_old_style_sidecar(tmp_path):
    media = tmp_path / 'IMG_2.jpg'
    touch(media)
    sidecar = tmp_path / 'IMG_2.jpg.json'
    write_json(sidecar, 'IMG_2.jpg')
    assert find_sidecar(str(media), {}) == str(sidecar)


def test_duplicate_gets_its_own_sidecar(tmp_path):
    original = tmp_path / 'IMG_3.jpg'
    duplicate = tmp_path / 'IMG_3(1).jpg'
    touch(original)
    touch(duplicate)
    orig_sc = tmp_path / 'IMG_3.jpg.supplemental-metadata.json'
    dup_sc = tmp_path / 'IMG_3.jpg.supplemental-metadata(1).json'
    write_json(orig_sc, 'IMG_3.jpg', 1700000000)
    # Real Takeout duplicates carry the ORIGINAL's title, so title matching must not pick them.
    write_json(dup_sc, 'IMG_3.jpg', 1700000999)
    assert find_sidecar(str(duplicate), {}) == str(dup_sc)
    assert find_sidecar(str(original), {}) == str(orig_sc)


def test_truncated_sidecar_matched_by_title(tmp_path):
    name = 'a_very_long_photo_name_that_google_truncates_1234.jpg'
    media = tmp_path / name
    touch(media)
    sidecar = tmp_path / 'a_very_long_photo_name_that_google_trunc.supplemental-me.json'
    write_json(sidecar, name)
    assert find_sidecar(str(media), {}) == str(sidecar)


def test_no_sidecar_returns_none(tmp_path):
    media = tmp_path / 'lonely.jpg'
    touch(media)
    assert find_sidecar(str(media), {}) is None


def test_ambiguous_title_returns_none(tmp_path):
    name = 'same.jpg'
    touch(tmp_path / name)
    write_json(tmp_path / 'same_a.supplemental-metadata.json', name)
    write_json(tmp_path / 'same_b.supplemental-metadata.json', name)
    assert find_sidecar(str(tmp_path / name), {}) is None
