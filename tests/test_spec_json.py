"""A spec with a lost bracket is mended and saved; anything else fails with the spot marked."""
import json

import pytest

from lumacode.office import spec_json


@pytest.mark.parametrize("bad, good, note", [
    ('{"rows": [["a", "b"], ["c", {"t": 1}]}', {"rows": [["a", "b"], ["c", {"t": 1}]]}, "line 1: added a missing ]"),
    ('{"a": [1, 2,],}', {"a": [1, 2]}, "trailing comma"),
    ('{"a": [1]],\n "b": 2}', {"a": [1], "b": 2}, "line 1: removed an extra ]"),
    ('{"a": [{"b": "x]}"', {"a": [{"b": "x]}"}]}, "end of file: added }]}"),
    ('{"a": "say \\"hi\\" ]", "b": [1}', {"a": 'say "hi" ]', "b": [1]}, "added a missing ]"),
])
def test_mended(tmp_path, bad, good, note):
    p = tmp_path / "s.json"
    p.write_text(bad)
    value, notes = spec_json.load(p)
    assert value == good and note in " ".join(notes)
    assert json.loads(p.read_text()) == good and spec_json.load(p) == (good, [])


def test_a_good_file_is_left_alone(tmp_path):
    p = tmp_path / "s.json"
    p.write_text('{"a":   [1,2]}')
    assert spec_json.load(p) == ({"a": [1, 2]}, []) and p.read_text() == '{"a":   [1,2]}'


def test_other_errors_show_the_spot(tmp_path):
    p = tmp_path / "s.json"
    p.write_text('{"a": "he said "no" to it"}')
    with pytest.raises(ValueError, match=r"line 1, near: .*he said \" <<HERE>> no"):
        spec_json.load(p)
    assert p.read_text() == '{"a": "he said "no" to it"}'
