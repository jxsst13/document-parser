"""JSON, YAML, and reading JSON back."""
import json

import pytest
import yaml

from document_parser import from_dict, parse, to_json, to_yaml


def test_json_and_yaml_say_the_same(pdf):
    d = parse(pdf)
    assert json.loads(to_json(d)) == yaml.safe_load(to_yaml(d)) == d.to_dict()


def test_dict_round_trip(pdf):
    d = parse(pdf)
    e = from_dict(json.loads(to_json(d)))
    assert e.to_dict() == d.to_dict() and e.to_markdown() == d.to_markdown()
    assert e.find("risks").path == ["1 Purpose", "1.1 Risks: known & unknown"]


@pytest.mark.parametrize("s", ["", " lead", "yes", "0123", "a: b", "- x", "#c", "'q'", 'say "hi"', "multi\nline", "tab\t", "\x01", "é≥", "1e3", "~", "x #y", "\u2028", "[a]", "null", "12:30", "2020-01-01"])
def test_yaml_strings(s):
    from document_parser.output.data import _yaml_lines
    data = {"k": s, "l": [s, {"m": s}], "empty": [], "none": {}}
    assert yaml.safe_load("\n".join(_yaml_lines(data, ""))) == data


def test_json_from_elsewhere_is_checked(pdf):
    d = parse(pdf).to_dict()
    section = next(s for s in d["sections"][0]["children"] + d["sections"] if any(b["type"] == "table" for b in s["blocks"]))
    table = next(b for b in section["blocks"] if b["type"] == "table")
    table["cells"][0]["links"] = [{"text": "Name", "url": "javascript:alert(1)"}]
    assert "javascript" not in from_dict(d).to_markdown()
    table["cells"][0]["row"] = 9999
    with pytest.raises(ValueError, match="outside"):
        from_dict(d)
