"""Persona loading and validation.

The persona file is the one thing every user edits, so a bad one has to fail at
startup with a message that says what's wrong, not at 3am with a KeyError.
"""

import textwrap

import pytest

from persona import Persona, PersonaError, REQUIRED_REPLIES, load_persona

REPLIES = "\n".join(f'{k} = "x"' for k in sorted(REQUIRED_REPLIES))


def build(top: str = "", moods: str = 'calm = "Calm."', tables: str = "") -> str:
    """Compose a persona file.

    `top` holds bare top-level keys, which in TOML must precede the first table
    header or they get absorbed into it. `tables` is appended last for whole
    table sections like [[mood_schedule]].
    """
    return f"""
name = "Test"
system_prompt = "You are a test."
default_mood = "calm"
{top}

[moods]
{moods}

[replies]
{REPLIES}
{textwrap.dedent(tables)}
"""


MINIMAL = build()


def write(tmp_path, body: str):
    p = tmp_path / "persona.toml"
    p.write_text(body)
    return p


def test_minimal_persona_loads(tmp_path):
    p = load_persona(write(tmp_path, MINIMAL))
    assert isinstance(p, Persona)
    assert p.name == "Test"
    assert p.default_mood == "calm"
    assert p.fatigue_mood == "calm"  # defaults to default_mood
    assert p.wake_pattern is None  # no wake_words -> mention only
    assert p.reactions == ()


def test_missing_file(tmp_path):
    with pytest.raises(PersonaError, match="not found"):
        load_persona(tmp_path / "nope.toml")


def test_invalid_toml(tmp_path):
    with pytest.raises(PersonaError, match="invalid TOML"):
        load_persona(write(tmp_path, "name = = ="))


@pytest.mark.parametrize("field", ["name", "system_prompt"])
def test_required_string_fields(tmp_path, field):
    body = MINIMAL.replace(f'{field} = ', f'{field}_disabled = ', 1)
    with pytest.raises(PersonaError, match=field):
        load_persona(write(tmp_path, body))


def test_empty_moods_rejected(tmp_path):
    body = MINIMAL.replace('[moods]\ncalm = "Calm."', "[moods]")
    with pytest.raises(PersonaError, match="at least one mood"):
        load_persona(write(tmp_path, body))


def test_default_mood_must_exist(tmp_path):
    body = MINIMAL.replace('default_mood = "calm"', 'default_mood = "ghost"')
    with pytest.raises(PersonaError, match="default_mood 'ghost'"):
        load_persona(write(tmp_path, body))


def test_fatigue_mood_must_exist(tmp_path):
    body = build(top='fatigue_mood = "ghost"')
    with pytest.raises(PersonaError, match="fatigue_mood 'ghost'"):
        load_persona(write(tmp_path, body))


def test_missing_replies_are_listed(tmp_path):
    body = MINIMAL.replace(REPLIES, 'forget = "x"')
    with pytest.raises(PersonaError, match="missing required keys"):
        load_persona(write(tmp_path, body))


def test_schedule_rejects_unknown_mood(tmp_path):
    body = build(tables="""
        [[mood_schedule]]
        from_hour = 0
        to_hour = 12
        pool = ["nonexistent"]
    """)
    with pytest.raises(PersonaError, match="unknown mood 'nonexistent'"):
        load_persona(write(tmp_path, body))


def test_schedule_rejects_bad_hours(tmp_path):
    body = build(tables="""
        [[mood_schedule]]
        from_hour = 25
        to_hour = 12
        pool = ["calm"]
    """)
    with pytest.raises(PersonaError, match="from_hour"):
        load_persona(write(tmp_path, body))


def test_bad_reaction_regex_is_caught(tmp_path):
    body = build(tables="""
        [[reactions]]
        pattern = "([unclosed"
        emoji = "x"
    """)
    with pytest.raises(PersonaError, match="is invalid"):
        load_persona(write(tmp_path, body))


def test_wake_words_match_whole_words_only(tmp_path):
    p = load_persona(write(tmp_path, build(top='wake_words = ["bot"]')))
    assert p.wake_pattern.search("hey bot")
    assert p.wake_pattern.search("BOT?")  # case insensitive
    assert not p.wake_pattern.search("robot")  # substring must not fire
    assert not p.wake_pattern.search("bottom")


def test_wake_words_are_regex_escaped(tmp_path):
    """A persona author is not writing regex; dots are dots."""
    p = load_persona(write(tmp_path, build(top='wake_words = ["c.c"]')))
    assert p.wake_pattern.search("hey c.c")
    assert not p.wake_pattern.search("hey cxc")


class TestMoodSchedule:
    def test_weighting_is_preserved(self, tmp_path):
        """A repeated mood is how a persona author expresses weight."""
        p = load_persona(
            write(
                tmp_path,
                build(tables="""
                    [[mood_schedule]]
                    from_hour = 9
                    to_hour = 17
                    pool = ["calm", "calm"]
                """),
            )
        )
        assert p.mood_pool(10) == ("calm", "calm")

    def test_hour_outside_any_window_falls_back(self, tmp_path):
        p = load_persona(
            write(
                tmp_path,
                build(tables="""
                    [[mood_schedule]]
                    from_hour = 9
                    to_hour = 17
                    pool = ["calm"]
                """),
            )
        )
        assert p.mood_pool(3) == ("calm",)  # default_mood

    def test_window_wrapping_midnight(self, tmp_path):
        p = load_persona(
            write(
                tmp_path,
                build(
                    moods='calm = "Calm."\nnight = "Night."',
                    tables="""
                        [[mood_schedule]]
                        from_hour = 22
                        to_hour = 6
                        pool = ["night"]
                    """,
                ),
            )
        )
        assert p.mood_pool(23) == ("night",)  # after from_hour
        assert p.mood_pool(3) == ("night",)  # before to_hour, next day
        assert p.mood_pool(12) == ("calm",)  # outside -> default


class TestReply:
    def test_formats_fields(self, tmp_path):
        body = MINIMAL.replace(
            'mood_report = "x"', 'mood_report = "{name} is {mood}"'
        )
        p = load_persona(write(tmp_path, body))
        assert p.reply("mood_report", name="Bo", mood="calm") == "Bo is calm"

    def test_shipped_personas_are_valid(self):
        """The examples must load; they're the first thing anyone copies."""
        for path in ("personas/default.toml", "personas/example_character.toml"):
            p = load_persona(path)
            assert p.name
            assert p.default_mood in p.moods
            assert p.fatigue_mood in p.moods
            assert not REQUIRED_REPLIES - set(p.replies)
