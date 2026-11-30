"""Tests for blueprints/music_assistant_play_in_rooms.yaml.

The tests load the blueprint into a real Home Assistant core and speak each request through the
default conversation agent. Fake services record music_assistant.play_media and
media_player.shuffle_set.
"""
import asyncio
import shutil
from pathlib import Path

import pytest
from homeassistant.components import conversation
from homeassistant.core import Context
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

BP = Path(__file__).resolve().parents[1] / "blueprints/music_assistant_play_in_rooms.yaml"

PLAYERS = {
    "media_player.study_speaker": "Study speaker",
    "media_player.den_speaker": "Den speaker",
    "media_player.kitchen_speaker": "Kitchen speaker",
    "media_player.lounge_speaker": "Lounge speaker",
    "media_player.cellar_speaker": "Cellar speaker",
    "media_player.hall_speaker": "Hall speaker",
}

ROOMS = [
    {"names": "study", "default_player": "media_player.study_speaker", "area": "study"},
    {"names": "den, the snug", "default_player": "media_player.den_speaker"},
    {"names": "kitchen", "default_player": "media_player.kitchen_speaker", "area": "kitchen"},
    {"names": "living room, lounge", "default_player": "media_player.lounge_speaker"},
    {"names": "cellar", "default_player": "media_player.cellar_speaker", "area": "cellar"},
]

AREAS = ["study", "kitchen", "cellar", "hall"]

plays = []
shuffles = []


def ents(value):
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)


async def setup(hass, rooms=None, inputs=None, satellite_area=None):
    """Create the players and the automation. Returns the satellite device ID, or None."""
    plays.clear()
    shuffles.clear()
    dest = Path(hass.config.path("blueprints/automation/howels"))
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy(BP, dest)

    area_reg = ar.async_get(hass)
    for area in AREAS:
        area_reg.async_create(area.title())
    for entity_id, name in PLAYERS.items():
        hass.states.async_set(entity_id, "idle", {"friendly_name": name})

    async def play_media(call):
        record = {
            "entity_id": ents(call.data.get("entity_id")),
            "media_id": call.data.get("media_id"),
            "media_type": call.data.get("media_type"),
        }
        if "artist" in call.data:
            record["artist"] = call.data["artist"]
        record["extra"] = sorted(set(call.data) - {"entity_id", "media_id", "media_type", "artist"})
        plays.append(record)

    async def shuffle_set(call):
        shuffles.append({"entity_id": ents(call.data.get("entity_id")), "shuffle": call.data.get("shuffle")})

    hass.services.async_register("music_assistant", "play_media", play_media)
    hass.services.async_register("media_player", "shuffle_set", shuffle_set)

    device_id = None
    if satellite_area:
        sat_entry = MockConfigEntry(domain="test")
        sat_entry.add_to_hass(hass)
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id=sat_entry.entry_id, identifiers={("test", "satellite")}
        )
        dr.async_get(hass).async_update_device(device.id, area_id=satellite_area)
        device_id = device.id

    blueprint_inputs = {
        "rooms": ROOMS if rooms is None else rooms,
        "default_player": "media_player.hall_speaker",
    }
    blueprint_inputs.update(inputs or {})
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "id": "play_in_rooms",
                    "alias": "Play in rooms",
                    "use_blueprint": {
                        "path": "howels/music_assistant_play_in_rooms.yaml",
                        "input": blueprint_inputs,
                    },
                }
            ]
        },
    )
    await hass.async_block_till_done()
    return device_id


async def say(hass, text, device_id=None):
    result = await conversation.async_converse(hass, text, None, Context(), "en", device_id=device_id)
    return result.response.speech["plain"]["speech"]


def triggered(hass):
    return hass.states.get("automation.play_in_rooms").attributes.get("last_triggered") is not None


@pytest.fixture(autouse=True)
def no_template_errors(caplog):
    """A failing template can still give a plausible reply, so check the logs as well."""
    yield
    bad = [
        f"{r.name}: {r.getMessage()}"
        for r in caplog.records
        if r.levelname in ("WARNING", "ERROR", "CRITICAL")
        and r.name.startswith(
            (
                "homeassistant.helpers.template",
                "homeassistant.helpers.script",
                "homeassistant.components.automation",
                "homeassistant.components.conversation",
            )
        )
    ]
    assert not bad, bad


def play(media_id, media_type, player, artist=None):
    call = {"entity_id": [player], "media_id": media_id, "media_type": media_type, "extra": []}
    if artist is not None:
        call["artist"] = artist
    return call


# --- item type --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sentence", "media_id"),
    [
        ("play underworld in the study", "underworld"),
        ("Play Underworld in the study.", "Underworld"),
        ("PLAY UNDERWORLD IN THE STUDY", "UNDERWORLD"),
        ("play underworld in study", "underworld"),
        ("listen to underworld in the study", "underworld"),
        ("play the artist underworld in the study", "underworld"),
        ("play artist underworld in the study", "underworld"),
        ("play band underworld in the study", "underworld"),
        ("play group underworld in the study", "underworld"),
    ],
)
async def test_artist_sentences(hass, sentence, media_id):
    await setup(hass)
    assert await say(hass, sentence) == f"Playing {media_id} on Study speaker."
    assert plays == [play(media_id, "artist", "media_player.study_speaker")]
    assert shuffles == [{"entity_id": ["media_player.study_speaker"], "shuffle": False}]


async def test_artist_with_iron_maiden_keeps_the_full_name(hass):
    await setup(hass)
    await say(hass, "play artist Iron Maiden in the den")
    assert plays == [play("Iron Maiden", "artist", "media_player.den_speaker")]


@pytest.mark.parametrize(
    "sentence",
    ["play album Dark Side in the study", "play the album Dark Side in the study", "play record Dark Side in the study",
     "play compilation Dark Side in the study", "play ep Dark Side in the study", "play single Dark Side in the study"],
)
async def test_album_words(hass, sentence):
    await setup(hass)
    await say(hass, sentence)
    assert plays == [play("Dark Side", "album", "media_player.study_speaker")]


@pytest.mark.parametrize("sentence", ["play track Money in the study", "play song Money in the study", "play the song Money in the study"])
async def test_track_words(hass, sentence):
    await setup(hass)
    await say(hass, sentence)
    assert plays == [play("Money", "track", "media_player.study_speaker")]


async def test_playlist(hass):
    await setup(hass)
    assert await say(hass, "play playlist Classic Rock in the study") == "Playing Classic Rock on Study speaker."
    assert plays == [play("Classic Rock", "playlist", "media_player.study_speaker")]


@pytest.mark.parametrize("sentence", ["play radio BBC Radio 1 in the study", "play radio station BBC Radio 1 in the study", "play the station BBC Radio 1 in the study"])
async def test_radio(hass, sentence):
    await setup(hass)
    await say(hass, sentence)
    assert plays == [play("BBC Radio 1", "radio", "media_player.study_speaker")]


@pytest.mark.parametrize(
    ("sentence", "media_id", "artist"),
    [
        ("play album Dark Side by the artist Pink Floyd in the study", "Dark Side", "Pink Floyd"),
        ("play album Dark Side by Pink Floyd in the study", "Dark Side", "Pink Floyd"),
        ("play track Money by the band Pink Floyd in the study", "Money", "Pink Floyd"),
        ("play track Money by group Pink Floyd in the study", "Money", "Pink Floyd"),
    ],
)
async def test_by_artist(hass, sentence, media_id, artist):
    await setup(hass)
    await say(hass, sentence)
    kind = "album" if "album" in sentence else "track"
    assert plays == [play(media_id, kind, "media_player.study_speaker", artist=artist)]


async def test_by_is_not_split_for_an_artist_request(hass):
    await setup(hass)
    await say(hass, "play artist Crosby by Stills in the study")
    assert plays == [play("Crosby by Stills", "artist", "media_player.study_speaker")]


async def test_by_is_not_split_for_a_playlist(hass):
    await setup(hass)
    await say(hass, "play playlist Songs by Muse in the study")
    assert plays == [play("Songs by Muse", "playlist", "media_player.study_speaker")]


async def test_leading_type_word_is_the_type(hass):
    # Known limit: a name that starts with a type word is read with that type. Say the type
    # word for the item to name the artist instead.
    await setup(hass)
    await say(hass, "play Album Art in the study")
    assert plays == [play("Art", "album", "media_player.study_speaker")]
    await say(hass, "play artist Album Art in the study")
    assert plays[1] == play("Album Art", "artist", "media_player.study_speaker")


async def test_shuffle_turns_shuffle_on(hass):
    await setup(hass)
    assert await say(hass, "shuffle the album Dark Side in the study") == "Shuffling Dark Side on Study speaker."
    assert shuffles == [{"entity_id": ["media_player.study_speaker"], "shuffle": True}]
    assert plays == [play("Dark Side", "album", "media_player.study_speaker")]


async def test_shuffle_in_the_name_does_not_turn_shuffle_on(hass):
    await setup(hass)
    await say(hass, "play Shuffle Dance in the study")
    assert shuffles == [{"entity_id": ["media_player.study_speaker"], "shuffle": False}]
    assert plays == [play("Shuffle Dance", "artist", "media_player.study_speaker")]


# --- rooms ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sentence", "player"),
    [
        ("play underworld in the den", "media_player.den_speaker"),
        ("play underworld in the snug", "media_player.den_speaker"),
        ("play underworld in the kitchen", "media_player.kitchen_speaker"),
        ("play underworld in the living room", "media_player.lounge_speaker"),
        ("play underworld in the lounge", "media_player.lounge_speaker"),
        ("play underworld on the cellar", "media_player.cellar_speaker"),
    ],
)
async def test_room_default_player_is_used(hass, sentence, player):
    await setup(hass)
    await say(hass, sentence)
    assert plays == [play("underworld", "artist", player)]


async def test_room_names_are_case_and_punctuation_insensitive(hass):
    await setup(hass)
    await say(hass, "play underworld in The Living Room.")
    assert plays == [play("underworld", "artist", "media_player.lounge_speaker")]


async def test_room_text_is_not_the_media_title(hass):
    await setup(hass)
    await say(hass, "play underworld in the kitchen")
    assert plays[0]["media_id"] == "underworld"


async def test_unknown_room_is_answered_and_nothing_plays(hass):
    await setup(hass)
    assert await say(hass, "play underworld in the garage") == "I do not know a room called garage."
    assert plays == []
    assert shuffles == []


async def test_unknown_room_reply_is_lower_case_whatever_was_spoken(hass):
    await setup(hass)
    assert await say(hass, "play underworld in The Garage") == "I do not know a room called garage."
    assert plays == []


async def test_unknown_room_is_answered_for_a_room_without_a_player(hass):
    await setup(hass, rooms=[{"names": "study", "default_player": "media_player.study_speaker"}])
    assert await say(hass, "play underworld in the hall") == "I do not know a room called hall."
    assert plays == []


async def test_no_room_uses_the_fallback_player(hass):
    await setup(hass)
    assert await say(hass, "play underworld") == "Playing underworld on Hall speaker."
    assert plays == [play("underworld", "artist", "media_player.hall_speaker")]


async def test_no_room_uses_the_satellite_room(hass):
    device = await setup(hass, satellite_area="kitchen")
    await say(hass, "play underworld", device_id=device)
    assert plays == [play("underworld", "artist", "media_player.kitchen_speaker")]


async def test_a_spoken_room_beats_the_satellite_room(hass):
    device = await setup(hass, satellite_area="kitchen")
    await say(hass, "play underworld in the study", device_id=device)
    assert plays == [play("underworld", "artist", "media_player.study_speaker")]


async def test_satellite_area_without_a_room_uses_the_fallback(hass):
    device = await setup(hass, satellite_area="hall")
    await say(hass, "play underworld", device_id=device)
    assert plays == [play("underworld", "artist", "media_player.hall_speaker")]


async def test_satellite_without_an_area_uses_the_fallback(hass):
    device = await setup(hass)
    await say(hass, "play underworld", device_id=device)
    assert plays == [play("underworld", "artist", "media_player.hall_speaker")]


async def test_a_satellite_room_with_no_spoken_room_and_an_unknown_room_is_answered(hass):
    device = await setup(hass, satellite_area="kitchen")
    assert await say(hass, "play underworld in the garage", device_id=device) == "I do not know a room called garage."
    assert plays == []


async def test_two_rooms_with_the_same_name_use_the_first(hass):
    rooms = [
        {"names": "den", "default_player": "media_player.den_speaker"},
        {"names": "den", "default_player": "media_player.kitchen_speaker"},
    ]
    await setup(hass, rooms=rooms)
    await say(hass, "play underworld in the den")
    assert plays == [play("underworld", "artist", "media_player.den_speaker")]


async def test_blank_optional_fields_are_ignored(hass):
    rooms = [{"names": "den", "default_player": "media_player.den_speaker", "area": ""}]
    device = await setup(hass, rooms=rooms, satellite_area="kitchen")
    await say(hass, "play underworld", device_id=device)
    assert plays == [play("underworld", "artist", "media_player.hall_speaker")]


async def test_no_rooms_configured_uses_the_fallback_player(hass):
    await setup(hass, rooms=[])
    await say(hass, "play underworld")
    assert plays == [play("underworld", "artist", "media_player.hall_speaker")]


async def test_room_can_be_a_two_word_name_with_the_article(hass):
    rooms = [{"names": "the living room", "default_player": "media_player.lounge_speaker"}]
    await setup(hass, rooms=rooms)
    await say(hass, "play underworld in the living room")
    assert plays == [play("underworld", "artist", "media_player.lounge_speaker")]


# --- sentences that must not run the blueprint ------------------------------------------------


@pytest.mark.parametrize(
    "sentence",
    ["pause the music in the study", "next track", "turn off the study lights", "disco in the kitchen",
     "play", "move the music from the den to the kitchen", "what is playing in the study"],
)
async def test_other_sentences_do_not_run_the_blueprint(hass, sentence):
    await setup(hass)
    await say(hass, sentence)
    assert plays == []
    assert shuffles == []
    assert not triggered(hass)


# --- replies and options ----------------------------------------------------------------------


async def test_custom_played_reply(hass):
    await setup(hass, inputs={"response_played": "Now {{ media_title }} in {{ player_name }}."})
    assert await say(hass, "play underworld in the study") == "Now underworld in Study speaker."


async def test_play_with_no_item_is_answered_and_nothing_plays(hass):
    await setup(hass)
    assert await say(hass, "play in the study") == "I did not catch what to play."
    assert await say(hass, "play on the study") == "I did not catch what to play."
    assert plays == []
    assert shuffles == []


async def test_custom_unknown_room_reply(hass):
    await setup(hass, inputs={"response_unknown_room": "No {{ room_text }} here."})
    assert await say(hass, "play underworld in the garage") == "No garage here."


async def test_custom_play_sentence(hass):
    await setup(hass, inputs={"play_sentences": ["put on {media_query} [in [the] {room}]"]})
    assert await say(hass, "put on underworld in the study") == "Playing underworld on Study speaker."
    assert plays == [play("underworld", "artist", "media_player.study_speaker")]


async def test_only_one_playback_per_request(hass):
    await setup(hass)
    await say(hass, "play album Dark Side by Pink Floyd in the study")
    assert len(plays) == 1
    assert len(shuffles) == 1


async def test_requests_in_a_row_each_use_their_own_room(hass):
    await setup(hass)
    await say(hass, "play underworld in the study")
    await say(hass, "play underworld in the kitchen")
    assert [p["entity_id"] for p in plays] == [["media_player.study_speaker"], ["media_player.kitchen_speaker"]]


async def test_requests_spoken_together_are_all_played(hass):
    await setup(hass)
    await asyncio.gather(
        say(hass, "play underworld in the study"),
        say(hass, "play album Dark Side in the kitchen"),
        say(hass, "play playlist Classic Rock in the den"),
    )
    assert len(plays) == 3
