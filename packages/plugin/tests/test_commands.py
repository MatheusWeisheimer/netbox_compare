import pytest

from netbox_compare import commands as c

PARAMS = [{"name": "interface"}, {"name": "count", "choices": ["1", "5"], "default": "5"}]
TEMPLATE = "ping -c {count} {interface}"


def test_render_fills_values_and_defaults():
    declared = c.validate_template(TEMPLATE, PARAMS)
    assert c.render(TEMPLATE, declared, {"interface": "GigabitEthernet0/0/1"}) == (
        "ping -c 5 GigabitEthernet0/0/1"
    )
    assert c.render(TEMPLATE, declared, {"interface": "x", "count": 1}) == "ping -c 1 x"


@pytest.mark.parametrize(
    "value",
    ["a; reboot", "a b", "a|b", "$(id)", "a`id`", "a\nreload", "a\x00", "", "x" * 129, None],
)
def test_values_that_could_chain_commands_are_rejected(value):
    declared = c.validate_template(TEMPLATE, PARAMS)
    with pytest.raises(c.CommandError):
        c.render(TEMPLATE, declared, {"interface": value})


def test_choices_and_custom_pattern():
    declared = c.validate_template(TEMPLATE, PARAMS)
    with pytest.raises(c.CommandError, match="one of"):
        c.render(TEMPLATE, declared, {"interface": "x", "count": 9})
    spaced = c.validate_template("show {what}", [{"name": "what", "pattern": "[a-z ]+"}])
    assert c.render("show {what}", spaced, {"what": "ip route"}) == "show ip route"
    # A permissive pattern still cannot let a control character through.
    loose = c.validate_template("show {what}", [{"name": "what", "pattern": ".+"}])
    with pytest.raises(c.CommandError, match="control"):
        c.render("show {what}", loose, {"what": "a\nb"})


def test_missing_and_unknown_arguments():
    declared = c.validate_template(TEMPLATE, PARAMS)
    with pytest.raises(c.CommandError, match="required"):
        c.render(TEMPLATE, declared, {})
    with pytest.raises(c.CommandError, match="Unknown"):
        c.render(TEMPLATE, declared, {"interface": "x", "other": "y"})


@pytest.mark.parametrize(
    ("template", "params", "message"),
    [
        ("show {a}", [], "without a declared"),
        ("show", [{"name": "a"}], "not used"),
        ("show {a", [{"name": "a"}], "unbalanced"),
        ("show {A}", [{"name": "A"}], "Invalid"),
        ("show {a}\nreload", [{"name": "a"}], "single line"),
        ("show {a}", [{"name": "a"}, {"name": "a"}], "twice"),
        ("show {a}", [{"name": "a", "x": 1}], "Unknown parameter keys"),
        ("show {a}", [{"name": "a", "pattern": "("}], "invalid pattern"),
        ("show {a}", [{"name": "a", "default": "a;b"}], "not allowed"),
        ("  ", [], "empty"),
    ],
)
def test_invalid_declarations(template, params, message):
    with pytest.raises(c.CommandError, match=message):
        c.validate_template(template, params)


def test_a_template_without_parameters_is_valid():
    assert c.render("display cpu-usage", c.validate_template("display cpu-usage", []), {}) == (
        "display cpu-usage"
    )
