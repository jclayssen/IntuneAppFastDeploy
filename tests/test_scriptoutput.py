"""Reading what a detection script wrote, whole and in columns."""

import json

from iafd import scriptoutput
from iafd.scriptoutput import columns, parse, sort_key


def test_a_json_object_gives_one_field_per_key_nested_keys_joined():
    result = parse('{"UptimeDays":12.4,"Disk":{"C":{"FreeGB":20}},"Ok":true,"Note":null}')
    assert result["kind"] == "json"
    assert result["fields"] == {
        "UptimeDays": "12.4",
        "Disk.C.FreeGB": "20",
        "Ok": "true",
        "Note": "",
    }


def test_a_json_list_of_objects_gives_items_and_their_count():
    result = parse('[{"Name":"Chrome","Version":"131"},{"Name":"7-Zip","Version":"23.01"}]')
    assert result["kind"] == "list"
    assert result["fields"] == {"count": "2"}
    assert result["items"][1] == {"Name": "7-Zip", "Version": "23.01"}


def test_a_json_list_of_plain_values_stays_text():
    assert parse("[1, 2, 3]")["kind"] == "text"


def test_deep_json_stops_flattening_and_keeps_the_rest_as_json():
    deep = '{"a":{"b":{"c":{"d":{"e":1}}}}}'
    assert parse(deep)["fields"] == {"a.b.c.d": '{"e":1}'}


def test_key_value_pairs_with_any_usual_separator():
    assert parse("UptimeDays=12; LastBoot=2026-11-17")["fields"] == {
        "UptimeDays": "12",
        "LastBoot": "2026-11-17",
    }
    assert parse("A=1 | B=2")["fields"] == {"A": "1", "B": "2"}
    assert parse("Uptime=12")["fields"] == {"Uptime": "12"}
    # A single "Label: sentence" reads as prose.
    assert parse("Fabricant : Contoso, version 1.24")["kind"] == "text"
    assert parse("Uptime: 12 jours\nBoot: lundi")["fields"] == {
        "Uptime": "12 jours",
        "Boot": "lundi",
    }


def test_folders_as_keys():
    result = parse(r"C:\Users=34.2 GB; C:\Windows\Temp=812 MB")
    assert result["kind"] == "kv"
    assert result["fields"] == {r"C:\Users": "34.2 GB", r"C:\Windows\Temp": "812 MB"}


def test_free_text_is_kept_whole():
    text = "Le poste a redémarré il y a 12 jours, see https://example.test/x"
    result = parse(text)
    assert result == {"kind": "text", "fields": {}, "items": [], "raw": text}


def test_a_line_that_is_only_partly_pairs_is_text():
    assert parse("A=1; something else")["kind"] == "text"


def test_broken_json_is_text_and_nothing_is_lost():
    raw = '{"UptimeDays": 12'
    assert parse(raw) == {"kind": "text", "fields": {}, "items": [], "raw": raw}


def test_nothing_written():
    assert parse(None)["kind"] == "empty"
    assert parse("   ")["kind"] == "empty"


def test_a_device_cannot_make_the_table_endless():
    rows = [{f"k{n}": "1" for n in range(500)}]
    assert len(columns(rows)) == scriptoutput.MAX_COLUMNS


def test_an_output_holds_a_bounded_number_of_fields_and_items():
    """Intune keeps about 2048 characters; an output far longer did not come from it and
    must not fill the session with thousands of fields per device."""
    many = {f"k{n}": n for n in range(scriptoutput.MAX_FIELDS + 50)}
    fields = parse(json.dumps(many))["fields"]
    assert list(fields) == [f"k{n}" for n in range(scriptoutput.MAX_FIELDS)]

    pairs = parse("; ".join(f"k{n}=1" for n in range(scriptoutput.MAX_FIELDS + 50)))
    assert pairs["kind"] == "kv" and len(pairs["fields"]) == scriptoutput.MAX_FIELDS

    listed = parse(json.dumps([{"n": n} for n in range(scriptoutput.MAX_ITEMS + 50)]))
    assert len(listed["items"]) == scriptoutput.MAX_ITEMS
    assert listed["fields"]["count"] == str(scriptoutput.MAX_ITEMS + 50)


def densest(make, limit=2048):
    """As many entries as ``make`` fits in what Intune keeps of an output."""
    count = 0
    while len(make(count + 1)) <= limit:
        count += 1
    return make(count), count


def test_what_intune_keeps_is_never_cut():
    """The bounds sit above anything 2048 characters can hold."""
    keys = [f"{a}{b}" for a in "abcdefghijklmnopqrstuvwxyz" for b in "abcdefghijklmnopqrstuvwxyz"]
    text, count = densest(lambda n: json.dumps(dict.fromkeys(keys[:n], 1), separators=(",", ":")))
    assert len(parse(text)["fields"]) == count
    text, count = densest(lambda n: "|".join(f"{key}=1" for key in keys[:n]))
    assert parse(text)["kind"] == "kv" and len(parse(text)["fields"]) == count
    text, count = densest(lambda n: json.dumps([{}] * n, separators=(",", ":")))
    assert len(parse(text)["items"]) == count


def test_columns_most_frequent_first_then_in_order_of_appearance():
    rows = [{"B": "1", "A": "1"}, {"A": "2"}, {"C": "3", "A": "1"}]
    assert columns(rows) == ["A", "B", "C"]


def test_sort_numbers_sizes_dates_text_and_empty_last():
    values = ["", "Zeta", "12", "2.5", "1.0 GB", "900 MB", "2026-11-17T08:02:00", "alpha"]
    ordered = sorted(values, key=sort_key)
    numbers = [value for value in ordered if sort_key(value)[0] == 0]
    assert numbers == ["2.5", "12", "900 MB", "1.0 GB"]
    assert ordered[-1] == ""
    assert ordered[-3:-1] == ["alpha", "Zeta"]


def test_decimal_comma_and_french_units():
    assert sort_key("12,5")[1] == 12.5
    assert sort_key("2 Go")[1] == 2 * 1024**3


def test_dates_with_and_without_zone_compare():
    assert sort_key("2026-11-17T08:00:00Z") < sort_key("2026-11-18")
    assert scriptoutput.sort_key("2026-11-18")[0] == 1
