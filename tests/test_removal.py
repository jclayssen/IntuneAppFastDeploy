import base64
import json
import re

import pytest

from iafd import removal


def embedded(script: str) -> dict:
    match = re.search(r"\$ConfigBase64 = '([A-Za-z0-9+/=]+)'", script)
    return json.loads(base64.b64decode(match.group(1)).decode("utf-8"))


def test_render_embeds_settings_as_data_and_sets_the_mode():
    script = removal.render_script({"names": ["7-Zip 19.00 (x64 edition)"]}, "Uninstall")
    assert "[string]$Mode = 'Uninstall'" in script
    assert "@@" not in script
    config = embedded(script)
    assert config["names"] == ["7-Zip 19.00 (x64 edition)"]
    assert config["kind"] == "auto" and config["versions"] == {"mode": "any"}
    assert config["slug"] == "7-zip-19-00-x64-edition"


def test_hostile_text_cannot_become_code():
    hostile = "x'; Remove-Item C:\\ -Recurse; '"
    script = removal.render_script(
        {"names": [hostile], "command": '{UninstallString} /S & echo "$(whoami)"'}, "Detect"
    )
    # Nothing typed by a person appears in the script: only its base64 form does.
    assert "Remove-Item C:" not in script and "whoami" not in script
    assert embedded(script)["names"] == [hostile]
    # The template itself is unchanged apart from the two placeholders.
    template = removal.TEMPLATE.read_text(encoding="utf-8")
    assert len(script.splitlines()) == len(template.splitlines())


def test_names_are_trimmed_and_deduplicated_ignoring_case():
    config = removal.clean_config({"names": [" VLC ", "vlc", "", "Zoom"]})
    assert config["names"] == ["VLC", "Zoom"]


def test_accents_survive():
    script = removal.render_script({"names": ["Éditeur de schémas"]}, "Detect")
    assert embedded(script)["names"] == ["Éditeur de schémas"]


@pytest.mark.parametrize(
    ("raw", "error"),
    [
        ({"names": []}, "error.removal_no_name"),
        ({"names": ["  "]}, "error.removal_no_name"),
        ({"names": "Chrome"}, "error.removal_bad_name"),
        ({"names": {"Chrome": 1}}, "error.removal_bad_name"),
        ({"names": ["a"] * 1 + [str(i) for i in range(60)]}, "error.removal_bad_name"),
        ({"names": ["a"], "kind": "everything"}, "error.removal_bad_kind"),
        (
            {"names": ["a"], "versions": {"mode": "list", "values": []}},
            "error.removal_bad_versions",
        ),
        (
            {"names": ["a"], "versions": {"mode": "below", "value": "latest"}},
            "error.removal_bad_versions",
        ),
        ({"names": ["a"], "versions": {"mode": "older"}}, "error.removal_bad_versions"),
        ({"names": ["a"], "command": "a\nb"}, "error.removal_bad_command"),
    ],
)
def test_invalid_settings_are_refused(raw, error):
    with pytest.raises(removal.RemovalError, match=error):
        removal.clean_config(raw)


def test_version_rules_and_limits():
    below = removal.clean_config({"names": ["a"], "versions": {"mode": "below", "value": "24.8"}})
    assert below["versions"] == {"mode": "below", "value": "24.8"}
    listed = removal.clean_config(
        {"names": ["a"], "versions": {"mode": "list", "values": ["1.0", " "]}}
    )
    assert listed["versions"] == {"mode": "list", "values": ["1.0"]}
    assert removal.clean_config({"names": ["a"], "timeout_seconds": 1})["timeout_seconds"] == 5
    assert (
        removal.clean_config({"names": ["a"], "timeout_seconds": 99999})["timeout_seconds"] == 7200
    )
    assert removal.clean_config({"names": ["a"], "timeout_seconds": "x"})["timeout_seconds"] == 1800
    # A Store app is removed by Windows: a command would be meaningless.
    assert (
        removal.clean_config({"names": ["a"], "kind": "store", "command": "x /S"})["command"] == ""
    )


@pytest.mark.parametrize(
    "versions",
    [
        "list",
        ["1.0"],
        {"mode": "list", "values": "1.0"},
        {"mode": "list", "values": [{"a": 1}]},
        {"mode": "below", "value": ["1.0"]},
    ],
)
def test_a_version_rule_of_the_wrong_shape_is_refused(versions):
    with pytest.raises(removal.RemovalError, match="error.removal_bad_versions"):
        removal.clean_config({"names": ["a"], "versions": versions})


@pytest.mark.parametrize("raw", ["Chrome", ["Chrome"], 1])
def test_settings_that_are_not_an_object_are_refused(raw):
    with pytest.raises(removal.RemovalError, match="error.removal_no_name"):
        removal.clean_config(raw)


def test_a_version_list_is_bounded():
    """The settings travel in the detection script, read back from Intune by its length."""
    most = [f"1.{i}" for i in range(removal.MAX_VERSIONS)]
    kept = removal.clean_config({"names": ["a"], "versions": {"mode": "list", "values": most}})
    assert kept["versions"]["values"] == most
    for values in (
        [*most, "2.0"],
        ["1." + "0" * removal.MAX_VERSION_LENGTH],
    ):
        with pytest.raises(removal.RemovalError, match="error.removal_too_many_versions"):
            removal.clean_config({"names": ["a"], "versions": {"mode": "list", "values": values}})


def test_the_longest_settings_still_fit_the_line_read_back_from_intune():
    """Every name, version and the command at their limit, in four-byte characters."""
    wide = "\U0001f600"  # four bytes in UTF-8
    config = {
        "names": [wide * 298 + f"{i:02d}" for i in range(removal.MAX_NAMES)],
        "versions": {
            "mode": "list",
            "values": [
                wide * (removal.MAX_VERSION_LENGTH - 3) + f"{i:03d}"
                for i in range(removal.MAX_VERSIONS)
            ],
        },
        "command": wide * 1000,
    }
    rule = removal.detection_rule(config)
    assert removal.config_from_rules([rule]) == removal.clean_config(config)


@pytest.mark.parametrize("number", [float("inf"), float("-inf"), float("nan"), 10**400])
def test_a_number_out_of_range_falls_back_to_the_default(number):
    cleaned = removal.clean_config({"names": ["a"], "timeout_seconds": number})
    assert cleaned["timeout_seconds"] in (1800, 7200)


def test_unknown_mode_is_refused():
    with pytest.raises(removal.RemovalError, match="error.removal_bad_mode"):
        removal.render_script({"names": ["a"]}, "Library")


def test_command_line_entry_point_writes_a_script_with_a_byte_order_mark(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"names": ["Été"]}), encoding="utf-8")
    out = tmp_path / "out.ps1"
    assert removal.main(["Detect", str(config), str(out)]) == 0
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")
    assert removal.main([]) == 2


def test_the_template_avoids_syntax_newer_than_windows_powershell_5():
    template = removal.TEMPLATE.read_text(encoding="utf-8")
    code = "\n".join(line.split("#")[0] for line in template.splitlines())
    for newer in ("??", "?.", "-AsHashtable", " ? ", "&&", "||"):
        assert newer not in code, newer


def test_command_line_entry_point_writes_a_replacement_package(tmp_path, capsys):
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps({"removal": {"names": ["Old App"]}, "install_command": "install.cmd 0"}), "utf-8"
    )
    assert removal.main(["Package", str(config), str(tmp_path / "pkg")]) == 0
    assert capsys.readouterr().out.strip() == "Replace-old-app.ps1"
    assert sorted(p.name for p in (tmp_path / "pkg").iterdir()) == [
        "Remove-old-app.ps1",
        "Replace-old-app.ps1",
    ]


def test_the_replacement_template_avoids_newer_syntax():
    template = removal.REPLACE_TEMPLATE.read_text(encoding="utf-8")
    code = "\n".join(line.split("#")[0] for line in template.splitlines())
    for newer in ("??", "?.", " ? ", "&&", "||"):
        assert newer not in code, newer
