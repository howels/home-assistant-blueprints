"""Tests for blueprints/music_assistant_room_transfer.yaml.

The tests load the blueprint into a real Home Assistant core with the conversation integration and
speak each sentence through the default conversation agent. Fake Music Assistant players carry the
registry data and attributes the real integration sets:

* an entity with platform music_assistant, listed in entity_sources, which integration_entities()
  reads;
* a device whose identifier is ("music_assistant", player_id), which the blueprint compares with the
  active_queue attribute to find the player that owns a queue;
* the attributes mass_player_type and active_queue.

Fake music_assistant.transfer_queue, music_assistant.play_media, media_player.shuffle_set and
media_player.media_pause
services record the calls. The last part of the file compares
the blueprint with an independent Python model over randomised worlds.
"""
import asyncio
import random
import re
import shutil
from pathlib import Path

import pytest
from homeassistant.components import conversation
from homeassistant.core import Context, HomeAssistantError, SupportsResponse
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import entity_sources
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

BP = Path(__file__).resolve().parents[1] / "blueprints/music_assistant_room_transfer.yaml"

AREAS = ["den", "cellar", "hall", "loft", "garage", "attic", "kitchen"]

ROOMS = [
    {"names": "den, the snug", "default_player": "media_player.den_speaker", "area": "den"},
    {"names": "cellar", "default_player": "media_player.cellar_speaker", "area": "cellar"},
    {"names": "hall", "default_player": "media_player.hall_a", "area": "hall"},
    {"names": "loft", "default_player": "media_player.loft_speaker"},
    {
        "names": "attic",
        "default_player": "media_player.attic_speaker",
        "disco_player": "media_player.attic_show",
    },
    {"names": "living room", "default_player": "media_player.living_speaker"},
    {
        "names": "kitchen",
        "default_player": "media_player.kitchen_speaker",
        "extra_players": ["media_player.kitchen_radio"],
    },
    {"names": "sync", "default_player": "media_player.sq_m1"},
    {"names": "screen", "default_player": "media_player.den_display"},
    {"names": "back porch area", "default_player": "media_player.porch_speaker"},
]

# object id: (type, player id, default active queue, friendly name, area)
PLAYERS = {
    "den_speaker": ("player", "q_den", "q_den", "Den speaker", "den"),
    "den_tv": ("player", "q_dentv", "q_dentv", "Den TV", "den"),
    "den_ledfx_group": ("group", "sync_den", "sync_den", "Den LedFX group", None),
    "den_ledfx_sendspin": ("group", "sync_densendspin", "sync_densendspin", "Den LedFX sendspin", None),
    "a_ledfx_den": ("player", "q_ledfxden", "q_ledfxden", "LedFX Den", None),
    "den_all_group": ("group", "sync_denall", "sync_denall", "Den all", None),
    "den_display": ("visualizer", "q_dendisplay", "q_dendisplay", "Den display", None),
    "garden_ledfx": ("group", "sync_garden", "sync_garden", "Garden LedFX", None),
    "cellar_speaker": ("player", "q_cellar", "q_cellar", "Cellar speaker", "cellar"),
    "cellar_party": ("group", "sync_cellar", "sync_cellar", "Cellar LedFX", None),
    "hall_a": ("player", "p_hall_a", "sync_hall", "Hall A", "hall"),
    "hall_b": ("player", "p_hall_b", "sync_hall", "Hall B", "hall"),
    "hall_sync": ("group", "sync_hall", "sync_hall", "Hall sync", None),
    "hall_ledfx": ("group", "sync_hallfx", "sync_hallfx", "Hall LedFX", None),
    "loft_speaker": ("player", "q_loft", "q_loft", "Loft speaker", "loft"),
    "garage_speaker": ("player", "q_garage", "q_garage", "Garage speaker", "garage"),
    "garage_ledfx": ("group", "sync_garage", "sync_garage", "Party LedFX", None),
    "porch_speaker": ("player", "q_porch", "q_porch", "Porch speaker", None),
    "back_porch_area_ledfx": ("group", "sync_porch", "sync_porch", "Back Porch Area LedFX", None),
    "attic_speaker": ("player", "q_attic", "q_attic", "Attic speaker", "attic"),
    "attic_show": ("group", "sync_attic", "sync_attic", "Attic show", None),
    "living_speaker": ("player", "q_living", "q_living", "Living speaker", None),
    "living_room_ledfx": ("group", "sync_living", "sync_living", "Living Room LedFX", None),
    "kitchen_speaker": ("player", "q_kitchen", "q_kitchen", "Kitchen speaker", "kitchen"),
    "kitchen_radio": ("player", "q_kitchenradio", "q_kitchenradio", "Kitchen radio", None),
    "kitchen_ledfx": ("group", "sync_kitchen", "sync_kitchen", "Kitchen LedFX", None),
    "sq_lead": ("player", "sq_lead", "sq_lead", "Sync leader", None),
    "sq_m1": ("player", "p_sq_m1", "sq_lead", "Sync member 1", None),
    "sq_m2": ("player", "p_sq_m2", "sq_lead", "Sync member 2", None),
    "cafe_speaker": ("player", "q_cafe", "q_cafe", "Cafe speaker", None),
    "cafe_ledfx": ("group", "sync_cafe", "sync_cafe", "Café LedFX", None),
}

NON_AUDIO = {"display", "visualizer", "light", "source", "controller", "protocol"}

calls = []
plays = []
shuffles = []
pauses = []
searches = []
search_calls = []


def ents(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return list(value)


def set_player(hass, object_id, state, queue="default", kind=None):
    """Set a player state. queue None gives the attribute no value, as Music Assistant does."""
    p_kind, _pid, default_queue, name, _area = PLAYERS[object_id]
    entity_id = f"media_player.{object_id}"
    if state is None:
        hass.states.async_remove(entity_id)
        return
    hass.states.async_set(
        entity_id,
        state,
        {
            "mass_player_type": kind or p_kind,
            "active_queue": default_queue if queue == "default" else queue,
            "friendly_name": name,
            "group_members": [],
        },
    )


async def setup(hass, playing=None, rooms=None, inputs=None, drop=(), no_device=(), foreign=None, delay=0, results=None):
    """Create players and the automation. Returns the satellite device IDs."""
    calls.clear()
    plays.clear()
    shuffles.clear()
    pauses.clear()
    searches.clear()
    search_calls.clear()
    dest = Path(hass.config.path("blueprints/automation/howels"))
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy(BP, dest)

    area_reg = ar.async_get(hass)
    for area in AREAS:
        area_reg.async_create(area.title())
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    ma_entry = MockConfigEntry(domain="music_assistant", title="Music Assistant")
    ma_entry.add_to_hass(hass)
    # Reverse order, so the registry order differs from the sorted entity ID order.
    for object_id, (_kind, pid, _queue, _name, area) in reversed(list(PLAYERS.items())):
        if object_id in drop:
            continue
        entry = ent_reg.async_get_or_create(
            "media_player", "music_assistant", pid, suggested_object_id=object_id
        )
        if area:
            ent_reg.async_update_entity(entry.entity_id, area_id=area)
        if object_id in (foreign or {}):
            # A device whose only identifier belongs to another integration.
            device = dev_reg.async_get_or_create(
                config_entry_id=ma_entry.entry_id, identifiers={("other", foreign[object_id])}
            )
            ent_reg.async_update_entity(entry.entity_id, device_id=device.id)
        elif object_id not in no_device:
            device = dev_reg.async_get_or_create(
                config_entry_id=ma_entry.entry_id, identifiers={("music_assistant", pid)}
            )
            ent_reg.async_update_entity(entry.entity_id, device_id=device.id)
        # integration_entities() reads the entity sources that an entity platform fills in.
        entity_sources(hass)[entry.entity_id] = {"domain": "music_assistant", "custom_component": False}
        set_player(hass, object_id, "idle")
    # A player from another integration must never be chosen.
    entry = ent_reg.async_get_or_create("media_player", "cast", "other", suggested_object_id="other_group")
    ent_reg.async_update_entity(entry.entity_id, area_id="den")
    entity_sources(hass)[entry.entity_id] = {"domain": "cast", "custom_component": False}
    hass.states.async_set(
        "media_player.other_group",
        "playing",
        {"mass_player_type": "group", "active_queue": "q_den", "friendly_name": "Den LedFX other"},
    )
    for key, value in (playing or {}).items():
        state, queue = value if isinstance(value, tuple) else (value, "default")
        set_player(hass, key, state, queue)

    sat_entry = MockConfigEntry(domain="test")
    sat_entry.add_to_hass(hass)
    satellites = {}
    for label, area in (("den", "den"), ("garage", "garage"), ("none", None)):
        device = dev_reg.async_get_or_create(
            config_entry_id=sat_entry.entry_id, identifiers={("test", f"satellite_{label}")}
        )
        if area:
            dev_reg.async_update_device(device.id, area_id=area)
        satellites[label] = device.id

    async def transfer(call):
        await asyncio.sleep(delay)
        calls.append(
            {
                "entity_id": ents(call.data.get("entity_id")),
                "source_player": call.data.get("source_player"),
                "auto_play": call.data.get("auto_play"),
            }
        )

    async def play_media(call):
        record = {
            "entity_id": ents(call.data.get("entity_id")),
            "media_id": call.data.get("media_id"),
            "media_type": call.data.get("media_type"),
        }
        if "artist" in call.data:
            record["artist"] = call.data["artist"]
        if "enqueue" in call.data:
            record["enqueue"] = call.data["enqueue"]
        record["extra"] = sorted(set(call.data) - {"entity_id", "media_id", "media_type", "artist", "enqueue"})
        plays.append(record)

    async def shuffle_set(call):
        shuffles.append({"entity_id": ents(call.data.get("entity_id")), "shuffle": call.data.get("shuffle")})

    async def media_pause(call):
        pauses.append({"entity_id": ents(call.data.get("entity_id"))})

    hass.services.async_register("music_assistant", "transfer_queue", transfer)
    hass.services.async_register("media_player", "media_pause", media_pause)
    hass.services.async_register("music_assistant", "play_media", play_media)
    hass.services.async_register("media_player", "shuffle_set", shuffle_set)

    async def music_search(call):
        name = call.data["name"]
        searches.append(name)
        search_calls.append(dict(call.data))
        if results == "error":
            raise HomeAssistantError("Music Assistant is not reachable")
        # Music Assistant ranks by "artist - title" when the call names an artist. A result keyed by
        # (title, artist) is returned only for such a call.
        found = results.get((name.lower(), (call.data.get("artist") or "").lower()), results.get(name.lower(), []))
        key = {"track": "tracks", "artist": "artists", "album": "albums", "playlist": "playlists", "radio": "radio"}[
            call.data["media_type"][0]
        ]
        response = {"artists": [], "albums": [], "playlists": [], "radio": [], "tracks": []}
        response[key] = found
        return response

    if results is not None:
        hass.services.async_register("music_assistant", "search", music_search, supports_response=SupportsResponse.ONLY)

    blueprint_inputs = {
        "rooms": ROOMS if rooms is None else rooms,
        "fallback_player": "media_player.garage_speaker",
    }
    if results is not None:
        blueprint_inputs["ma_config_entry"] = ma_entry.entry_id
    blueprint_inputs.update(inputs or {})
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "id": "room_transfer",
                    "alias": "Room transfer",
                    "use_blueprint": {
                        "path": "howels/music_assistant_room_transfer.yaml",
                        "input": blueprint_inputs,
                    },
                }
            ]
        },
    )
    await hass.async_block_till_done()
    return satellites


async def say(hass, text, device_id=None):
    result = await conversation.async_converse(
        hass, text, None, Context(), "en", device_id=device_id
    )
    return result.response.speech["plain"]["speech"]


def triggered(hass):
    return hass.states.get("automation.room_transfer").attributes.get("last_triggered") is not None


@pytest.fixture(autouse=True)
def no_template_errors(caplog):
    """A template that fails could still let a test pass if the failure produced a plausible reply."""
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


# --- sentences that run the blueprint ---------------------------------------------------------


@pytest.mark.parametrize(
    "sentence",
    [
        "transfer the music from the den to the cellar",
        "move the music from the den to the cellar",
        "transfer music from den to cellar",
        "move music from the den to cellar",
        "move the music from den to the cellar",
        "Move the music from the den to the cellar.",
        "MOVE THE MUSIC FROM THE DEN TO THE CELLAR",
        "move the music from the den to the cellar?",
    ],
)
async def test_transfer_sentences(hass, sentence):
    await setup(hass, playing={"den_speaker": "playing"})
    reply = await say(hass, sentence)
    assert reply == "Moved the music from den to cellar."
    assert calls == [
        {
            "entity_id": ["media_player.cellar_speaker"],
            "source_player": "media_player.den_speaker",
            "auto_play": True,
        }
    ]


@pytest.mark.parametrize(
    "sentence",
    [
        "move the music to the cellar",
        "transfer the music to the cellar",
        "move music to cellar",
        "transfer music to the cellar",
    ],
)
async def test_to_only_sentences(hass, sentence):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, sentence) == "Moved the music to cellar."
    assert calls[0]["source_player"] == "media_player.den_speaker"
    assert calls[0]["entity_id"] == ["media_player.cellar_speaker"]


@pytest.mark.parametrize("sentence", ["disco in the den", "disco in den", "Disco in the den.", "DISCO IN THE DEN"])
async def test_disco_sentences(hass, sentence):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, sentence) == "Disco in the den."
    assert calls[0]["entity_id"] == ["media_player.den_ledfx_group"]


@pytest.mark.parametrize(
    "sentence",
    [
        "move the furniture from the den to the cellar",
        "disco",
        "disco music in the den",
        "transfer",
        "move the music",
        "move the music from the den",
        "move the den to the cellar",
        "move den music",
        "play",
        "pause the music",
        "stop the music",
        "pause",
        "stop",
        "pause den music",
        "next track",
        "what is the music in the den",
        "turn the music off in the den",
    ],
)
async def test_sentences_that_must_not_run_the_blueprint(hass, sentence):
    await setup(hass, playing={"den_speaker": "playing"})
    await say(hass, sentence)
    assert calls == []
    assert plays == []
    assert shuffles == []
    assert pauses == []
    assert not triggered(hass)


# --- room names -------------------------------------------------------------------------------


async def test_spoken_name_alias_for_the_target(hass):
    await setup(hass, playing={"cellar_speaker": "playing"})
    assert await say(hass, "move the music from the cellar to the snug") == "Moved the music from cellar to den."
    assert calls[0]["entity_id"] == ["media_player.den_speaker"]


async def test_spoken_name_alias_for_the_source(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "move the music from the snug to the cellar") == "Moved the music from den to cellar."
    assert calls[0]["source_player"] == "media_player.den_speaker"


async def test_two_word_room_name_as_target(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "move the music from the den to the living room") == "Moved the music from den to living room."
    assert calls[0]["entity_id"] == ["media_player.living_speaker"]


async def test_two_word_room_as_source(hass):
    await setup(hass, playing={"living_speaker": "playing"})
    assert await say(hass, "move the music from the living room to the den") == "Moved the music from living room to den."
    assert calls[0]["source_player"] == "media_player.living_speaker"


@pytest.mark.parametrize("names", ["  Den ,THE SNUG ", "DEN,snug", "the den, the snug", "den ,   snug"])
async def test_configured_names_are_normalised(hass, names):
    rooms = [{"names": names, "default_player": "media_player.den_speaker"}, ROOMS[1]]
    await setup(hass, rooms=rooms, playing={"cellar_speaker": "playing"})
    assert (await say(hass, "move the music from the cellar to the snug")).startswith("Moved the music from cellar to")
    assert calls[0]["entity_id"] == ["media_player.den_speaker"]


async def test_hyphen_in_a_configured_name_matches_the_spoken_words(hass):
    rooms = [{"names": "play-room", "default_player": "media_player.den_speaker"}, ROOMS[1]]
    await setup(hass, rooms=rooms, playing={"cellar_speaker": "playing"})
    assert await say(hass, "move the music from the cellar to the play room") == "Moved the music from cellar to play-room."
    assert calls[0]["entity_id"] == ["media_player.den_speaker"]


async def test_first_room_wins_when_two_rooms_share_a_name(hass):
    rooms = [
        {"names": "den", "default_player": "media_player.den_speaker"},
        {"names": "den", "default_player": "media_player.den_tv"},
        ROOMS[1],
    ]
    await setup(hass, rooms=rooms, playing={"cellar_speaker": "playing"})
    await say(hass, "move the music from the cellar to the den")
    assert calls[0]["entity_id"] == ["media_player.den_speaker"]


async def test_optional_room_fields_may_be_blank(hass):
    rooms = [
        {"names": "den", "default_player": "media_player.den_speaker", "area": "", "extra_players": [], "disco_player": ""},
        ROOMS[1],
    ]
    await setup(hass, rooms=rooms, playing={"den_speaker": "playing"})
    assert await say(hass, "move the music from the den to the cellar") == "Moved the music from den to cellar."
    await say(hass, "disco in the den")
    assert calls[1]["entity_id"] == ["media_player.den_ledfx_group"]


async def test_no_rooms_configured(hass):
    await setup(hass, rooms=[], playing={"den_speaker": "playing"})
    assert "cellar" in await say(hass, "move the music from the den to the cellar")
    assert calls == []


async def test_unlisted_room_is_a_source_when_an_area_has_that_name(hass):
    await setup(hass, playing={"garage_speaker": "playing"})
    assert await say(hass, "move the music from the garage to the cellar") == "Moved the music from garage to cellar."
    assert calls[0]["source_player"] == "media_player.garage_speaker"


async def test_unlisted_room_cannot_be_a_target(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert "garage" in await say(hass, "move the music from the den to the garage")
    assert calls == []


async def test_unknown_source_room(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert "moon" in await say(hass, "move the music from the moon to the cellar")
    assert calls == []


async def test_unknown_target_is_reported_before_an_unknown_source(hass):
    await setup(hass)
    assert "sun" in await say(hass, "move the music from the moon to the sun")


# --- which player is the source ---------------------------------------------------------------


async def test_player_with_its_own_queue_is_the_source(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    await say(hass, "move the music from the den to the cellar")
    assert calls[0]["source_player"] == "media_player.den_speaker"


async def test_group_that_owns_the_queue_is_the_source(hass):
    await setup(hass, playing={"hall_a": "playing", "hall_sync": "playing"})
    assert await say(hass, "move the music from the hall to the den") == "Moved the music from hall to den."
    assert calls[0]["source_player"] == "media_player.hall_sync"
    assert calls[0]["entity_id"] == ["media_player.den_speaker"]


async def test_group_is_the_source_when_only_the_member_reports_playing(hass):
    await setup(hass, playing={"hall_a": "playing"})
    await say(hass, "move the music from the hall to the den")
    assert calls[0]["source_player"] == "media_player.hall_sync"


async def test_sync_leader_that_is_not_a_group_is_the_source(hass):
    # sq_m2 plays the queue of sq_lead. sq_lead has type player, so only its device identifier shows it.
    await setup(hass, playing={"sq_m2": "playing"}, rooms=ROOMS + [{"names": "sq", "default_player": "media_player.sq_m2"}])
    await say(hass, "move the music from the sq to the den")
    assert calls[0]["source_player"] == "media_player.sq_lead"


async def test_owner_is_found_when_the_leader_reports_idle(hass):
    await setup(hass, playing={"sq_m1": "playing", "sq_lead": "idle"})
    await say(hass, "move the music from the sync to the den")
    assert calls[0]["source_player"] == "media_player.sq_lead"


async def test_group_player_is_used_when_the_owner_has_no_device(hass):
    # With no device identifier the blueprint falls back to a group player that reports the queue.
    await setup(hass, playing={"hall_a": "playing"}, no_device=("hall_sync",))
    await say(hass, "move the music from the hall to the den")
    assert calls[0]["source_player"] == "media_player.hall_sync"


async def test_playing_player_is_used_when_the_owner_cannot_be_found(hass):
    await setup(hass, playing={"hall_a": "playing"}, drop=("hall_sync",))
    await say(hass, "move the music from the hall to the den")
    assert calls[0]["source_player"] == "media_player.hall_a"


async def test_player_without_a_queue_attribute_is_still_moved(hass):
    await setup(hass, playing={"den_speaker": ("playing", None)})
    assert await say(hass, "move the music from the den to the cellar") == "Moved the music from den to cellar."
    assert calls[0]["source_player"] == "media_player.den_speaker"


async def test_area_players_are_searched_for_the_source(hass):
    await setup(hass, playing={"den_tv": "playing"})
    assert await say(hass, "move the music from the den to the cellar") == "Moved the music from den to cellar."
    assert calls[0]["source_player"] == "media_player.den_tv"


async def test_default_player_wins_over_area_players(hass):
    await setup(hass, playing={"den_tv": "playing", "den_speaker": "playing"})
    await say(hass, "move the music from the den to the cellar")
    assert calls[0]["source_player"] == "media_player.den_speaker"


async def test_extra_players_win_over_area_players(hass):
    rooms = [dict(ROOMS[0], extra_players=["media_player.kitchen_radio"])] + ROOMS[1:]
    await setup(hass, rooms=rooms, playing={"den_tv": "playing", "kitchen_radio": "playing"})
    await say(hass, "move the music from the den to the cellar")
    assert calls[0]["source_player"] == "media_player.kitchen_radio"


@pytest.mark.parametrize("default", ["den_speaker", "den_tv"])
async def test_default_player_wins_whichever_way_the_area_lists_players(hass, default):
    rooms = [dict(ROOMS[0], default_player=f"media_player.{default}")] + ROOMS[1:]
    await setup(hass, rooms=rooms, playing={"den_speaker": "playing", "den_tv": "playing"})
    await say(hass, "move the music from the den to the cellar")
    assert calls[0]["source_player"] == f"media_player.{default}"


async def test_area_player_from_another_integration_is_not_a_source(hass):
    # other_group is a cast player in the den area, playing queue q_den.
    await setup(hass)
    assert await say(hass, "move the music from the den to the cellar") == "Nothing is playing in the den."
    assert calls == []


async def test_device_identifier_of_another_integration_does_not_own_a_queue(hass):
    # den_tv has a device with the identifier ("other", "sync_hall"). hall_sync has no device.
    await setup(hass, playing={"hall_a": "playing"}, no_device=("hall_sync",), foreign={"den_tv": "sync_hall"})
    await say(hass, "move the music from the hall to the cellar")
    assert calls[0]["source_player"] == "media_player.hall_sync"


async def test_extra_players_are_searched(hass):
    await setup(hass, playing={"kitchen_radio": "playing"})
    await say(hass, "move the music from the kitchen to the cellar")
    assert calls[0]["source_player"] == "media_player.kitchen_radio"


async def test_default_player_is_ahead_of_extra_players(hass):
    await setup(hass, playing={"kitchen_radio": "playing", "kitchen_speaker": "playing"})
    await say(hass, "move the music from the kitchen to the cellar")
    assert calls[0]["source_player"] == "media_player.kitchen_speaker"


async def test_player_in_another_room_is_not_a_source(hass):
    await setup(hass, playing={"cellar_speaker": "playing"})
    assert await say(hass, "move the music from the den to the loft") == "Nothing is playing in the den."
    assert calls == []


# --- what counts as playing -------------------------------------------------------------------


@pytest.mark.parametrize("state", ["idle", "off", "unavailable", "unknown", "standby", "on", "paused"])
async def test_states_that_do_not_count_as_playing(hass, state):
    await setup(hass, playing={"den_speaker": state})
    assert await say(hass, "move the music from the den to the cellar") == "Nothing is playing in the den."
    assert calls == []


@pytest.mark.parametrize("state", ["playing", "buffering"])
async def test_states_that_count_as_playing(hass, state):
    await setup(hass, playing={"den_speaker": state})
    assert await say(hass, "move the music from the den to the cellar") == "Moved the music from den to cellar."


async def test_paused_counts_when_enabled(hass):
    await setup(hass, playing={"den_speaker": "paused"}, inputs={"include_paused": True})
    assert await say(hass, "move the music from the den to the cellar") == "Moved the music from den to cellar."
    assert calls[0]["source_player"] == "media_player.den_speaker"


async def test_missing_default_player_is_not_playing(hass):
    await setup(hass, playing={"den_speaker": None, "den_tv": "playing"})
    assert await say(hass, "move the music from the den to the cellar") == "Moved the music from den to cellar."
    assert calls[0]["source_player"] == "media_player.den_tv"


# --- the target -------------------------------------------------------------------------------


async def test_moving_to_the_same_room_is_refused(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "move the music from the den to the den") == "That music is already playing there."
    assert calls == []


async def test_moving_to_an_alias_of_the_same_room_is_refused(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "move the music from the snug to the den") == "That music is already playing there."
    assert calls == []


async def test_target_already_playing_the_same_queue_is_refused(hass):
    await setup(hass, playing={"hall_a": "playing", "hall_sync": "playing", "den_speaker": ("playing", "sync_hall")})
    assert await say(hass, "move the music from the hall to the den") == "That music is already playing there."
    assert calls == []


async def test_target_that_is_the_owner_of_the_source_queue_is_refused(hass):
    rooms = ROOMS + [{"names": "hall group", "default_player": "media_player.hall_sync"}]
    await setup(hass, rooms=rooms, playing={"hall_a": "playing"})
    assert await say(hass, "move the music from the hall to the hall group") == "That music is already playing there."
    assert calls == []


async def test_target_playing_something_else_is_replaced(hass):
    await setup(hass, playing={"den_speaker": "playing", "cellar_speaker": "playing"})
    assert await say(hass, "move the music from the den to the cellar") == "Moved the music from den to cellar."
    assert calls[0]["entity_id"] == ["media_player.cellar_speaker"]


@pytest.mark.parametrize("state", ["off", "idle", "standby"])
async def test_target_that_is_switched_off_is_still_used(hass, state):
    await setup(hass, playing={"den_speaker": "playing", "cellar_speaker": state})
    assert await say(hass, "move the music from the den to the cellar") == "Moved the music from den to cellar."


@pytest.mark.parametrize("state", ["unavailable", None])
async def test_unavailable_or_missing_target_is_reported(hass, state):
    await setup(hass, playing={"den_speaker": "playing", "cellar_speaker": state})
    reply = await say(hass, "move the music from the den to the cellar")
    assert reply.endswith("is not available.")
    assert calls == []


async def test_target_that_cannot_play_audio_is_reported(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "move the music from the den to the screen") == "Den display cannot play audio."
    assert calls == []


@pytest.mark.parametrize("kind", sorted(NON_AUDIO))
async def test_every_non_audio_player_type_is_refused(hass, kind):
    await setup(hass, playing={"den_speaker": "playing"})
    set_player(hass, "den_display", "idle", kind=kind)
    assert await say(hass, "move the music from the den to the screen") == "Den display cannot play audio."
    assert calls == []


@pytest.mark.parametrize("kind", ["player", "group", "multi_channel", "stereo_pair"])
async def test_audio_player_types_are_accepted_as_targets(hass, kind):
    await setup(hass, playing={"den_speaker": "playing"})
    set_player(hass, "den_display", "idle", kind=kind)
    assert await say(hass, "move the music from the den to the screen") == "Moved the music from den to screen."
    assert calls[0]["entity_id"] == ["media_player.den_display"]


async def test_group_player_can_be_the_default_player(hass):
    rooms = ROOMS + [{"names": "party", "default_player": "media_player.kitchen_ledfx"}]
    await setup(hass, rooms=rooms, playing={"den_speaker": "playing"})
    assert await say(hass, "move the music from the den to the party") == "Moved the music from den to party."
    assert calls[0]["entity_id"] == ["media_player.kitchen_ledfx"]


# --- options and replies ----------------------------------------------------------------------


@pytest.mark.parametrize("value", [True, False])
async def test_auto_play_input_is_forwarded(hass, value):
    await setup(hass, playing={"den_speaker": "playing"}, inputs={"auto_play": value})
    await say(hass, "move the music from the den to the cellar")
    await say(hass, "disco in the den")
    assert [c["auto_play"] for c in calls] == [value, value]


async def test_custom_transfer_sentences(hass):
    await setup(
        hass,
        playing={"den_speaker": "playing"},
        inputs={"transfer_sentences": ["shift the tunes from [the] {source_room} over to [the] {target_room}"]},
    )
    assert await say(hass, "shift the tunes from the den over to the cellar") == "Moved the music from den to cellar."
    await say(hass, "move the music from the den to the cellar")
    assert len(calls) == 1


async def test_leading_the_in_a_slot_is_ignored_when_the_sentence_has_no_optional_the(hass):
    # "garage" is only an area name, so the area lookup needs the text without "the".
    await setup(
        hass,
        playing={"garage_speaker": "playing"},
        inputs={"transfer_sentences": ["shift {source_room} over to {target_room}"]},
    )
    assert await say(hass, "shift the garage over to the cellar") == "Moved the music from garage to cellar."
    assert calls[0]["source_player"] == "media_player.garage_speaker"
    assert calls[0]["entity_id"] == ["media_player.cellar_speaker"]


async def test_custom_disco_sentence(hass):
    await setup(hass, playing={"den_speaker": "playing"}, inputs={"disco_sentences": ["party in [the] {room}"]})
    assert await say(hass, "party in the den") == "Disco in the den."
    assert calls[0]["entity_id"] == ["media_player.den_ledfx_group"]


async def test_two_disco_sentences(hass):
    await setup(hass, playing={"den_speaker": "playing"}, inputs={"disco_sentences": ["disco in [the] {room}", "party in [the] {room}"]})
    await say(hass, "disco in the den")
    await say(hass, "party in the den")
    assert len(calls) == 2


REPLIES = {
    "response_moved": "M1 {{ source_label }} {{ target_label }}",
    "response_disco": "D1 {{ source_label }}",
    "response_unknown_room": "U1 {{ source_text }}",
    "response_unknown_target": "T1 {{ target_text }}",
    "response_nothing_playing": "N1 {{ source_label }}",
    "response_ambiguous": "A1",
    "response_same": "S1",
    "response_target_unavailable": "X1 {{ destination_name }}",
    "response_cannot_play": "C1 {{ destination_name }}",
    "response_no_disco_group": "G1 {{ source_label }}",
}


@pytest.mark.parametrize(
    ("setup_kwargs", "sentence", "key", "expected"),
    [
        ({"playing": {"den_speaker": "playing"}}, "move the music from the den to the cellar", "response_moved", "M1 den cellar"),
        ({"playing": {"den_speaker": "playing"}}, "disco in the den", "response_disco", "D1 den"),
        ({"playing": {"den_speaker": "playing"}}, "move the music from the moon to the cellar", "response_unknown_room", "U1 moon"),
        ({"playing": {"den_speaker": "playing"}}, "move the music from the den to the garage", "response_unknown_target", "T1 garage"),
        ({}, "move the music from the den to the cellar", "response_nothing_playing", "N1 den"),
        ({"playing": {"den_speaker": "playing", "loft_speaker": "playing"}}, "move the music to the cellar", "response_ambiguous", "A1"),
        ({"playing": {"den_speaker": "playing"}}, "move the music from the den to the den", "response_same", "S1"),
        ({"playing": {"den_speaker": "playing", "cellar_speaker": "unavailable"}}, "move the music from the den to the cellar", "response_target_unavailable", "X1 Cellar speaker"),
        ({"playing": {"den_speaker": "playing"}}, "move the music from the den to the screen", "response_cannot_play", "C1 Den display"),
        ({"playing": {"loft_speaker": "playing"}}, "disco in the loft", "response_no_disco_group", "G1 loft"),
    ],
)
async def test_every_reply_can_be_changed(hass, setup_kwargs, sentence, key, expected):
    await setup(hass, inputs={key: REPLIES[key]}, **setup_kwargs)
    assert await say(hass, sentence) == expected


# --- move the music to a room -----------------------------------------------------------------


async def test_to_only_uses_the_single_playing_queue(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "move the music to the cellar") == "Moved the music to cellar."
    assert calls[0]["source_player"] == "media_player.den_speaker"
    assert calls[0]["entity_id"] == ["media_player.cellar_speaker"]


async def test_to_only_with_two_queues_is_ambiguous(hass):
    await setup(hass, playing={"den_speaker": "playing", "loft_speaker": "playing"})
    reply = await say(hass, "move the music to the cellar")
    assert reply == "Music is playing in more than one place. Say which room to move it from."
    assert calls == []


async def test_to_only_prefers_the_satellite_area(hass):
    sats = await setup(hass, playing={"den_speaker": "playing", "loft_speaker": "playing"})
    assert await say(hass, "move the music to the cellar", device_id=sats["den"]) == "Moved the music to cellar."
    assert calls[0]["source_player"] == "media_player.den_speaker"


async def test_to_only_ignores_a_satellite_with_no_area(hass):
    sats = await setup(hass, playing={"den_speaker": "playing", "loft_speaker": "playing"})
    reply = await say(hass, "move the music to the cellar", device_id=sats["none"])
    assert reply.startswith("Music is playing in more than one place")
    assert calls == []


async def test_to_only_falls_back_to_all_players_when_the_satellite_area_is_silent(hass):
    sats = await setup(hass, playing={"loft_speaker": "playing"})
    assert await say(hass, "move the music to the cellar", device_id=sats["den"]) == "Moved the music to cellar."
    assert calls[0]["source_player"] == "media_player.loft_speaker"


async def test_to_only_with_a_group_playing_counts_one_queue(hass):
    await setup(hass, playing={"hall_a": "playing", "hall_b": "playing", "hall_sync": "playing"})
    assert await say(hass, "move the music to the cellar") == "Moved the music to cellar."
    assert calls[0]["source_player"] == "media_player.hall_sync"


async def test_to_only_with_a_sync_group_counts_one_queue(hass):
    await setup(hass, playing={"sq_m1": "playing", "sq_m2": "playing", "sq_lead": "playing"})
    assert await say(hass, "move the music to the cellar") == "Moved the music to cellar."
    assert calls[0]["source_player"] == "media_player.sq_lead"


async def test_to_only_nothing_playing(hass):
    await setup(hass)
    assert await say(hass, "move the music to the cellar") == "Nothing is playing."


async def test_to_only_into_the_room_that_is_playing(hass):
    await setup(hass, playing={"cellar_speaker": "playing"})
    assert await say(hass, "move the music to the cellar") == "That music is already playing there."
    assert calls == []


async def test_to_only_paused_counts_when_enabled(hass):
    await setup(hass, playing={"den_speaker": "paused"}, inputs={"include_paused": True})
    assert await say(hass, "move the music to the cellar") == "Moved the music to cellar."


async def test_to_only_unknown_target(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert "moon" in await say(hass, "move the music to the moon")


async def test_player_from_another_integration_is_never_chosen(hass):
    # other_group is a cast player that is playing queue q_den. Nothing from Music Assistant plays.
    await setup(hass)
    assert await say(hass, "move the music to the cellar") == "Nothing is playing."
    assert await say(hass, "move the music from the den to the cellar") == "Nothing is playing in the den."
    assert calls == []


# --- disco ------------------------------------------------------------------------------------


async def test_disco_finds_the_ledfx_group_by_entity_id(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "disco in the den") == "Disco in the den."
    assert calls == [
        {
            "entity_id": ["media_player.den_ledfx_group"],
            "source_player": "media_player.den_speaker",
            "auto_play": True,
        }
    ]


async def test_disco_finds_the_ledfx_group_by_friendly_name(hass):
    await setup(hass, playing={"cellar_speaker": "playing"})
    await say(hass, "disco in the cellar")
    assert calls[0]["entity_id"] == ["media_player.cellar_party"]


async def test_disco_takes_the_first_matching_group_in_entity_id_order(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    await say(hass, "disco in the den")
    assert calls[0]["entity_id"] == ["media_player.den_ledfx_group"]  # ahead of den_ledfx_sendspin


async def test_disco_uses_the_next_group_when_the_first_is_missing(hass):
    await setup(hass, playing={"den_speaker": "playing"}, drop=("den_ledfx_group",))
    await say(hass, "disco in the den")
    assert calls[0]["entity_id"] == ["media_player.den_ledfx_sendspin"]


async def test_disco_never_chooses_a_ledfx_player_that_is_not_a_group(hass):
    # a_ledfx_den has the room name and LedFX but is type player.
    await setup(hass, playing={"den_speaker": "playing"}, drop=("den_ledfx_group", "den_ledfx_sendspin"))
    assert await say(hass, "disco in the den") == "I cannot find a LedFX group for the den."
    assert calls == []


async def test_disco_does_not_match_a_room_name_inside_another_word(hass):
    # garden_ledfx is a LedFX group whose name contains the letters "den" inside another word.
    await setup(hass, playing={"den_speaker": "playing"}, drop=("den_ledfx_group", "den_ledfx_sendspin"))
    await say(hass, "disco in the den")
    assert calls == []


async def test_disco_ignores_a_group_without_the_word_ledfx(hass):
    # den_all_group sorts before den_ledfx_group and has the room name but not the word LedFX.
    await setup(hass, playing={"den_speaker": "playing"})
    await say(hass, "disco in the den")
    assert calls[0]["entity_id"] == ["media_player.den_ledfx_group"]


async def test_disco_any_alias_of_the_room_finds_the_group(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "disco in the snug") == "Disco in the den."
    assert calls[0]["entity_id"] == ["media_player.den_ledfx_group"]


async def test_disco_two_word_room_matches_a_joined_entity_id(hass):
    await setup(hass, playing={"living_speaker": "playing"})
    await say(hass, "disco in the living room")
    assert calls[0]["entity_id"] == ["media_player.living_room_ledfx"]


async def test_disco_accented_room_name_matches_an_ascii_entity_id(hass):
    rooms = ROOMS + [{"names": "café", "default_player": "media_player.cafe_speaker"}]
    await setup(hass, rooms=rooms, playing={"cafe_speaker": "playing"})
    assert await say(hass, "disco in the café") == "Disco in the café."
    assert calls[0]["entity_id"] == ["media_player.cafe_ledfx"]


async def test_disco_three_word_room_matches_three_joined_tokens(hass):
    await setup(hass, playing={"porch_speaker": "playing"})
    assert await say(hass, "disco in the back porch area") == "Disco in the back porch area."
    assert calls[0]["entity_id"] == ["media_player.back_porch_area_ledfx"]


async def test_disco_matches_the_entity_id_when_the_name_lacks_the_room(hass):
    # garage_ledfx is named "Party LedFX".
    await setup(hass, playing={"garage_speaker": "playing"})
    await say(hass, "disco in the garage")
    assert calls[0]["entity_id"] == ["media_player.garage_ledfx"]


async def test_disco_matches_the_friendly_name_when_the_entity_id_lacks_the_room(hass):
    # cellar_party has no "ledfx" in its entity ID, only in its name.
    await setup(hass, playing={"cellar_speaker": "playing"})
    await say(hass, "disco in the cellar")
    assert calls[0]["entity_id"] == ["media_player.cellar_party"]


async def test_disco_uses_the_explicit_disco_player(hass):
    await setup(hass, playing={"attic_speaker": "playing"})
    assert await say(hass, "disco in the attic") == "Disco in the attic."
    assert calls[0]["entity_id"] == ["media_player.attic_show"]


async def test_disco_explicit_player_need_not_be_a_group_or_named_ledfx(hass):
    rooms = [ROOMS[0], dict(ROOMS[1], disco_player="media_player.loft_speaker")] + ROOMS[2:]
    await setup(hass, rooms=rooms, playing={"cellar_speaker": "playing"})
    await say(hass, "disco in the cellar")
    assert calls[0]["entity_id"] == ["media_player.loft_speaker"]


async def test_disco_in_an_unlisted_area(hass):
    await setup(hass, playing={"garage_speaker": "playing"})
    assert await say(hass, "disco in the garage") == "Disco in the garage."
    assert calls[0]["entity_id"] == ["media_player.garage_ledfx"]
    assert calls[0]["source_player"] == "media_player.garage_speaker"


async def test_disco_without_a_ledfx_group_for_the_room(hass):
    await setup(hass, playing={"loft_speaker": "playing"})
    assert await say(hass, "disco in the loft") == "I cannot find a LedFX group for the loft."
    assert calls == []


async def test_disco_with_nothing_playing(hass):
    await setup(hass)
    assert await say(hass, "disco in the den") == "Nothing is playing in the den."
    assert calls == []


async def test_disco_when_the_group_already_has_the_queue(hass):
    await setup(hass, playing={"den_speaker": ("playing", "sync_den")})
    assert await say(hass, "disco in the den") == "That music is already playing there."
    assert calls == []


async def test_disco_moves_the_playing_group_not_the_member(hass):
    await setup(hass, playing={"hall_a": "playing", "hall_sync": "playing"})
    assert await say(hass, "disco in the hall") == "Disco in the hall."
    assert calls == [
        {
            "entity_id": ["media_player.hall_ledfx"],
            "source_player": "media_player.hall_sync",
            "auto_play": True,
        }
    ]


async def test_disco_unknown_room(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "disco in the moon") == "I do not know a room called moon."
    assert calls == []


async def test_disco_unavailable_group_is_reported(hass):
    await setup(hass, playing={"den_speaker": "playing", "den_ledfx_group": "unavailable"})
    assert await say(hass, "disco in the den") == "Den LedFX group is not available."
    assert calls == []


# --- move <room> music to <room> --------------------------------------------------------------


@pytest.mark.parametrize(
    "sentence",
    [
        "move den music to the cellar",
        "transfer den music to cellar",
        "Move the den music to the cellar.",
        "MOVE THE DEN MUSIC TO THE CELLAR",
        "transfer the den music to the cellar",
        "move the snug music to the cellar",
    ],
)
async def test_room_music_to_room_sentences(hass, sentence):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, sentence) == "Moved the music from den to cellar."
    assert calls == [
        {
            "entity_id": ["media_player.cellar_speaker"],
            "source_player": "media_player.den_speaker",
            "auto_play": True,
        }
    ]


async def test_two_word_source_room_in_the_room_music_form(hass):
    await setup(hass, playing={"living_speaker": "playing"})
    assert await say(hass, "move the living room music to the den") == "Moved the music from living room to den."
    assert calls[0]["source_player"] == "media_player.living_speaker"
    assert calls[0]["entity_id"] == ["media_player.den_speaker"]


async def test_room_music_form_with_an_unknown_source_room(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "move moon music to the cellar") == "I do not know a room called moon."
    assert calls == []


async def test_room_music_form_ignores_what_plays_elsewhere(hass):
    await setup(hass, playing={"den_speaker": "playing", "hall_a": "playing"})
    await say(hass, "move den music to the cellar")
    assert calls[0]["source_player"] == "media_player.den_speaker"


async def test_room_music_form_with_nothing_playing_in_that_room(hass):
    await setup(hass, playing={"hall_a": "playing"})
    assert await say(hass, "move den music to the cellar") == "Nothing is playing in the den."
    assert calls == []


async def test_the_article_is_not_read_as_a_source_room(hass):
    # "move the music to the cellar" also fits "move {source_room} music to {target_room}".
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "move the music to the cellar") == "Moved the music to cellar."
    assert calls[0]["source_player"] == "media_player.den_speaker"


# --- play -------------------------------------------------------------------------------------


def play(media_id, media_type, player, artist=None, enqueue=None):
    call = {"entity_id": [player], "media_id": media_id, "media_type": media_type, "extra": []}
    if artist is not None:
        call["artist"] = artist
    if enqueue is not None:
        call["enqueue"] = enqueue
    return call


@pytest.mark.parametrize(
    ("sentence", "media_id"),
    [
        ("play underworld in the den", "underworld"),
        ("Play Underworld in the den.", "Underworld"),
        ("PLAY UNDERWORLD IN THE DEN", "UNDERWORLD"),
        ("play underworld in den", "underworld"),
        ("listen to underworld in the den", "underworld"),
        ("play underworld on the den", "underworld"),
        ("play the artist underworld in the den", "underworld"),
        ("play artist underworld in the den", "underworld"),
        ("play band underworld in the den", "underworld"),
        ("play group underworld in the den", "underworld"),
    ],
)
async def test_artist_sentences(hass, sentence, media_id):
    await setup(hass)
    assert await say(hass, sentence) == f"Playing {media_id} on Den speaker."
    assert plays == [play(media_id, "artist", "media_player.den_speaker")]
    assert shuffles == [{"entity_id": ["media_player.den_speaker"], "shuffle": False}]
    assert calls == []


async def test_artist_keeps_the_full_name(hass):
    await setup(hass)
    await say(hass, "play artist Iron Maiden in the den")
    assert plays == [play("Iron Maiden", "artist", "media_player.den_speaker")]


@pytest.mark.parametrize(
    "sentence",
    [
        "play album Dark Side in the den",
        "play the album Dark Side in the den",
        "play record Dark Side in the den",
        "play compilation Dark Side in the den",
        "play ep Dark Side in the den",
        "play single Dark Side in the den",
    ],
)
async def test_album_words(hass, sentence):
    await setup(hass)
    await say(hass, sentence)
    assert plays == [play("Dark Side", "album", "media_player.den_speaker")]


@pytest.mark.parametrize(
    "sentence", ["play track Money in the den", "play song Money in the den", "play the song Money in the den"]
)
async def test_track_words(hass, sentence):
    await setup(hass)
    await say(hass, sentence)
    assert plays == [play("Money", "track", "media_player.den_speaker")]


async def test_playlist(hass):
    await setup(hass)
    assert await say(hass, "play playlist Classic Rock in the den") == "Playing Classic Rock on Den speaker."
    assert plays == [play("Classic Rock", "playlist", "media_player.den_speaker")]


@pytest.mark.parametrize(
    "sentence",
    [
        "play radio BBC Radio 1 in the den",
        "play radio station BBC Radio 1 in the den",
        "play the station BBC Radio 1 in the den",
    ],
)
async def test_radio(hass, sentence):
    await setup(hass)
    await say(hass, sentence)
    assert plays == [play("BBC Radio 1", "radio", "media_player.den_speaker")]


@pytest.mark.parametrize(
    ("sentence", "media_id", "kind", "artist"),
    [
        ("play album Dark Side by the artist Pink Floyd in the den", "Dark Side", "album", "Pink Floyd"),
        ("play album Dark Side by Pink Floyd in the den", "Dark Side", "album", "Pink Floyd"),
        ("play track Money by the band Pink Floyd in the den", "Money", "track", "Pink Floyd"),
        ("play track Money by group Pink Floyd in the den", "Money", "track", "Pink Floyd"),
        ("play Money by Pink Floyd in the den", "Money", "track", "Pink Floyd"),
        ("play Money by the artist Pink Floyd in the den", "Money", "track", "Pink Floyd"),
        ("play Money by Pink Floyd in the snug", "Money", "track", "Pink Floyd"),
        ("Play Money By Pink Floyd on the den.", "Money", "track", "Pink Floyd"),
        ("listen to Money by Pink Floyd in the den", "Money", "track", "Pink Floyd"),
    ],
)
async def test_by_artist(hass, sentence, media_id, kind, artist):
    await setup(hass)
    await say(hass, sentence)
    assert plays == [play(media_id, kind, "media_player.den_speaker", artist=artist)]


async def test_a_track_by_an_artist_in_a_disco_room(hass):
    await setup(hass, playing={"den_ledfx_group": "playing"})
    await say(hass, "play Money by Pink Floyd in the den")
    assert plays == [play("Money", "track", "media_player.den_ledfx_group", artist="Pink Floyd")]


async def test_the_first_by_separates_the_title_and_the_artist(hass):
    await setup(hass)
    await say(hass, "play album Dark Side by Pink Floyd by Queen in the den")
    assert plays == [play("Dark Side", "album", "media_player.den_speaker", artist="Pink Floyd by Queen")]


async def test_shuffle_is_recognised_in_any_case(hass):
    await setup(hass)
    assert await say(hass, "SHUFFLE THE ALBUM DARK SIDE IN THE DEN") == "Shuffling DARK SIDE on Den speaker."
    assert shuffles == [{"entity_id": ["media_player.den_speaker"], "shuffle": True}]


async def test_a_room_with_no_default_player_is_not_played_on_the_fallback(hass):
    rooms = [{"names": "den", "default_player": "", "area": "den"}]
    await setup(hass, rooms=rooms)
    assert await say(hass, "play underworld in the den") == "I have no default player for den."
    assert plays == []


async def test_by_is_not_split_for_an_artist_request(hass):
    await setup(hass)
    await say(hass, "play artist Crosby by Stills in the den")
    assert plays == [play("Crosby by Stills", "artist", "media_player.den_speaker")]


async def test_by_is_not_split_for_a_playlist(hass):
    await setup(hass)
    await say(hass, "play playlist Songs by Muse in the den")
    assert plays == [play("Songs by Muse", "playlist", "media_player.den_speaker")]


async def test_by_is_not_split_for_a_radio_station(hass):
    await setup(hass)
    await say(hass, "play radio Rock by Night in the den")
    assert plays == [play("Rock by Night", "radio", "media_player.den_speaker")]


async def test_leading_type_word_is_the_type(hass):
    # Known limit: a name that starts with a type word is read with that type. Say the type
    # word for the item to name the artist instead.
    await setup(hass)
    await say(hass, "play Album Art in the den")
    assert plays == [play("Art", "album", "media_player.den_speaker")]
    await say(hass, "play artist Album Art in the den")
    assert plays[1] == play("Album Art", "artist", "media_player.den_speaker")


async def test_shuffle_turns_shuffle_on(hass):
    await setup(hass)
    assert await say(hass, "shuffle the album Dark Side in the den") == "Shuffling Dark Side on Den speaker."
    assert shuffles == [{"entity_id": ["media_player.den_speaker"], "shuffle": True}]
    assert plays == [play("Dark Side", "album", "media_player.den_speaker")]


async def test_shuffle_in_the_name_does_not_turn_shuffle_on(hass):
    await setup(hass)
    await say(hass, "play Shuffle Dance in the den")
    assert shuffles == [{"entity_id": ["media_player.den_speaker"], "shuffle": False}]
    assert plays == [play("Shuffle Dance", "artist", "media_player.den_speaker")]


@pytest.mark.parametrize(
    ("sentence", "player"),
    [
        ("play underworld in the den", "media_player.den_speaker"),
        ("play underworld in the snug", "media_player.den_speaker"),
        ("play underworld in the kitchen", "media_player.kitchen_speaker"),
        ("play underworld in the living room", "media_player.living_speaker"),
        ("play underworld on the cellar", "media_player.cellar_speaker"),
        ("play underworld in the back porch area", "media_player.porch_speaker"),
    ],
)
async def test_room_default_player_is_used(hass, sentence, player):
    await setup(hass)
    await say(hass, sentence)
    assert plays == [play("underworld", "artist", player)]


async def test_room_names_are_case_and_punctuation_insensitive(hass):
    await setup(hass)
    await say(hass, "play underworld in The Living Room.")
    assert plays == [play("underworld", "artist", "media_player.living_speaker")]


async def test_unknown_room_is_answered_and_nothing_plays(hass):
    await setup(hass)
    assert await say(hass, "play underworld in the moon") == "I have no default player for moon."
    assert await say(hass, "play underworld in The Moon") == "I have no default player for moon."
    assert plays == []
    assert shuffles == []


async def test_an_area_that_is_not_a_room_is_unknown_for_play(hass):
    await setup(hass)
    assert await say(hass, "play underworld in the garage") == "I have no default player for garage."
    assert plays == []


async def test_no_room_uses_the_fallback_player(hass):
    await setup(hass)
    assert await say(hass, "play underworld") == "Playing underworld on Garage speaker."
    assert plays == [play("underworld", "artist", "media_player.garage_speaker")]


async def test_no_room_uses_the_satellite_room(hass):
    sats = await setup(hass)
    await say(hass, "play underworld", device_id=sats["den"])
    assert plays == [play("underworld", "artist", "media_player.den_speaker")]


async def test_a_spoken_room_beats_the_satellite_room(hass):
    sats = await setup(hass)
    await say(hass, "play underworld in the kitchen", device_id=sats["den"])
    assert plays == [play("underworld", "artist", "media_player.kitchen_speaker")]


async def test_satellite_area_without_a_room_uses_the_fallback(hass):
    sats = await setup(hass, inputs={"fallback_player": "media_player.hall_a"})
    await say(hass, "play underworld", device_id=sats["garage"])
    assert plays == [play("underworld", "artist", "media_player.hall_a")]


async def test_satellite_without_an_area_uses_the_fallback(hass):
    sats = await setup(hass)
    await say(hass, "play underworld", device_id=sats["none"])
    assert plays == [play("underworld", "artist", "media_player.garage_speaker")]


async def test_an_unknown_spoken_room_is_answered_even_with_a_satellite_room(hass):
    sats = await setup(hass)
    assert await say(hass, "play underworld in the moon", device_id=sats["den"]) == "I have no default player for moon."
    assert plays == []


async def test_no_room_and_no_fallback_asks_for_a_room(hass):
    await setup(hass, inputs={"fallback_player": ""})
    assert await say(hass, "play underworld") == "Say which room to play it in."
    assert plays == []
    assert shuffles == []


async def test_no_room_and_no_fallback_still_uses_the_satellite_room(hass):
    sats = await setup(hass, inputs={"fallback_player": ""})
    await say(hass, "play underworld", device_id=sats["den"])
    assert plays == [play("underworld", "artist", "media_player.den_speaker")]


async def test_two_rooms_with_the_same_name_use_the_first(hass):
    rooms = [
        {"names": "den", "default_player": "media_player.den_speaker"},
        {"names": "den", "default_player": "media_player.kitchen_speaker"},
    ]
    await setup(hass, rooms=rooms)
    await say(hass, "play underworld in the den")
    assert plays == [play("underworld", "artist", "media_player.den_speaker")]


async def test_no_rooms_configured_uses_the_fallback_player(hass):
    await setup(hass, rooms=[])
    await say(hass, "play underworld")
    assert plays == [play("underworld", "artist", "media_player.garage_speaker")]


async def test_play_with_no_item_is_answered_and_nothing_plays(hass):
    await setup(hass)
    assert await say(hass, "play in the den") == "I did not catch what to play."
    assert await say(hass, "play on the den") == "I did not catch what to play."
    assert plays == []
    assert shuffles == []


async def test_play_to_an_unavailable_output_is_refused(hass):
    await setup(hass, playing={"den_speaker": "unavailable"})
    assert await say(hass, "play underworld in the den") == "Den speaker is not available."
    assert plays == []
    assert shuffles == []


async def test_play_to_an_output_that_cannot_play_audio_is_refused(hass):
    await setup(hass)
    assert await say(hass, "play underworld in the screen") == "Den display cannot play audio."
    assert plays == []


async def test_custom_play_replies(hass):
    await setup(
        hass,
        inputs={
            "response_played": "Now {{ media_title }} in {{ destination_name }}, shuffle {{ shuffle }}.",
            "response_no_item": "What?",
            "response_no_room": "Where?",
        },
    )
    assert await say(hass, "shuffle underworld in the den") == "Now underworld in Den speaker, shuffle True."
    assert await say(hass, "play in the den") == "What?"


async def test_custom_no_room_reply(hass):
    await setup(hass, inputs={"fallback_player": "", "response_no_room": "Where?"})
    assert await say(hass, "play underworld") == "Where?"


async def test_custom_play_sentence(hass):
    await setup(hass, inputs={"play_sentences": ["put on {media_query} [in [the] {room}]"]})
    assert await say(hass, "put on underworld in the den") == "Playing underworld on Den speaker."
    assert plays == [play("underworld", "artist", "media_player.den_speaker")]
    assert await say(hass, "play underworld in the den") != "Playing underworld on Den speaker."


async def test_only_one_playback_per_request(hass):
    await setup(hass)
    await say(hass, "play album Dark Side by Pink Floyd in the den")
    assert len(plays) == 1
    assert len(shuffles) == 1


async def test_play_requests_spoken_together_are_all_played(hass):
    await setup(hass, delay=0.05)
    await asyncio.gather(
        say(hass, "play underworld in the den"),
        say(hass, "play album Dark Side in the kitchen"),
        say(hass, "play playlist Classic Rock in the cellar"),
    )
    assert sorted(p["entity_id"][0] for p in plays) == [
        "media_player.cellar_speaker",
        "media_player.den_speaker",
        "media_player.kitchen_speaker",
    ]


# --- output player: disco mode ----------------------------------------------------------------


async def test_play_uses_the_disco_group_while_the_room_is_in_disco_mode(hass):
    await setup(hass, playing={"den_ledfx_group": "playing"})
    assert await say(hass, "play underworld in the den") == "Playing underworld on Den LedFX group."
    assert plays == [play("underworld", "artist", "media_player.den_ledfx_group")]
    assert shuffles == [{"entity_id": ["media_player.den_ledfx_group"], "shuffle": False}]


async def test_shuffle_goes_to_the_disco_group(hass):
    await setup(hass, playing={"den_ledfx_group": "playing"})
    await say(hass, "shuffle underworld in the den")
    assert shuffles == [{"entity_id": ["media_player.den_ledfx_group"], "shuffle": True}]


@pytest.mark.parametrize("state", ["idle", "off", "unavailable", "paused", "standby"])
async def test_play_uses_the_default_player_when_the_disco_group_is_not_playing(hass, state):
    await setup(hass, playing={"den_ledfx_group": state})
    await say(hass, "play underworld in the den")
    assert plays == [play("underworld", "artist", "media_player.den_speaker")]


async def test_a_paused_disco_group_counts_when_paused_is_included(hass):
    await setup(hass, playing={"den_ledfx_group": "paused"}, inputs={"include_paused": True})
    await say(hass, "play underworld in the den")
    assert plays == [play("underworld", "artist", "media_player.den_ledfx_group")]


async def test_a_buffering_disco_group_counts(hass):
    await setup(hass, playing={"den_ledfx_group": "buffering"})
    await say(hass, "play underworld in the den")
    assert plays == [play("underworld", "artist", "media_player.den_ledfx_group")]


async def test_the_disco_group_found_by_name_is_the_one_checked(hass):
    # Another group whose name has a LedFX token for the den does not make the room a disco room
    # while the group the disco command would use is idle.
    await setup(hass, playing={"den_ledfx_sendspin": "playing"})
    await say(hass, "play underworld in the den")
    assert plays == [play("underworld", "artist", "media_player.den_speaker")]


async def test_a_disco_group_of_another_room_does_not_capture_the_request(hass):
    await setup(hass, playing={"den_ledfx_group": "playing"})
    await say(hass, "play underworld in the cellar")
    assert plays == [play("underworld", "artist", "media_player.cellar_speaker")]


async def test_a_disco_group_is_found_through_any_name_of_the_room(hass):
    rooms = [{"names": "snug, den", "default_player": "media_player.den_speaker"}]
    await setup(hass, rooms=rooms, playing={"den_ledfx_group": "playing"})
    await say(hass, "play underworld in the snug")
    assert plays == [play("underworld", "artist", "media_player.den_ledfx_group")]


async def test_an_explicit_disco_player_is_used_while_it_plays(hass):
    await setup(hass, playing={"attic_show": "playing"})
    await say(hass, "play underworld in the attic")
    assert plays == [play("underworld", "artist", "media_player.attic_show")]


async def test_an_explicit_disco_player_that_is_idle_is_not_the_output(hass):
    await setup(hass)
    await say(hass, "play underworld in the attic")
    assert plays == [play("underworld", "artist", "media_player.attic_speaker")]


async def test_a_room_without_a_disco_group_plays_on_its_default_player(hass):
    await setup(hass, playing={"hall_ledfx": "playing", "loft_speaker": "playing"})
    await say(hass, "play underworld in the loft")
    assert plays == [play("underworld", "artist", "media_player.loft_speaker")]


async def test_the_satellite_room_uses_its_disco_group(hass):
    sats = await setup(hass, playing={"den_ledfx_group": "playing"})
    await say(hass, "play underworld", device_id=sats["den"])
    assert plays == [play("underworld", "artist", "media_player.den_ledfx_group")]


async def test_the_fallback_player_is_not_replaced_by_a_disco_group(hass):
    await setup(hass, playing={"garage_ledfx": "playing"})
    await say(hass, "play underworld")
    assert plays == [play("underworld", "artist", "media_player.garage_speaker")]


async def test_a_disco_group_that_cannot_play_audio_is_refused(hass):
    await setup(hass, playing={"attic_show": "playing"})
    set_player(hass, "attic_show", "playing", kind="visualizer")
    assert await say(hass, "play underworld in the attic") == "Attic show cannot play audio."
    assert plays == []


async def test_move_to_a_room_in_disco_mode_uses_its_disco_group(hass):
    await setup(hass, playing={"hall_a": "playing", "cellar_party": "playing"})
    assert await say(hass, "move the music from the hall to the cellar") == "Moved the music from hall to cellar."
    assert calls == [
        {"entity_id": ["media_player.cellar_party"], "source_player": "media_player.hall_sync", "auto_play": True}
    ]


async def test_move_to_a_room_in_disco_mode_without_a_source_room(hass):
    # The disco group is itself playing music, so two queues are playing and the request is
    # ambiguous. Name the source room to move one of them.
    await setup(hass, playing={"den_speaker": "playing", "cellar_party": "playing"})
    assert await say(hass, "move the music to the cellar") == "Music is playing in more than one place. Say which room to move it from."
    assert calls == []


async def test_move_to_a_room_in_disco_mode_with_no_other_music_is_the_same_queue(hass):
    await setup(hass, playing={"cellar_party": "playing"})
    assert await say(hass, "move the music to the cellar") == "That music is already playing there."
    assert calls == []


async def test_move_room_music_to_a_room_in_disco_mode(hass):
    await setup(hass, playing={"den_speaker": "playing", "cellar_party": "playing"})
    await say(hass, "move den music to the cellar")
    assert calls[0]["entity_id"] == ["media_player.cellar_party"]
    assert calls[0]["source_player"] == "media_player.den_speaker"


async def test_move_to_a_room_whose_disco_group_is_idle_uses_the_default_player(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    await say(hass, "move the music to the cellar")
    assert calls[0]["entity_id"] == ["media_player.cellar_speaker"]


async def test_move_into_the_group_that_already_has_the_queue_is_refused(hass):
    # The cellar disco group owns queue sync_cellar and the hall speaker already plays it.
    await setup(hass, playing={"cellar_party": "playing", "hall_a": ("playing", "sync_cellar")})
    assert await say(hass, "move the music from the hall to the cellar") == "That music is already playing there."
    assert calls == []


async def test_a_move_from_a_disco_room_still_moves_its_music(hass):
    # The cellar speaker plays the queue that the disco group owns, as a group member does.
    await setup(hass, playing={"cellar_party": "playing", "cellar_speaker": ("playing", "sync_cellar")})
    await say(hass, "move cellar music to the den")
    assert calls[0]["entity_id"] == ["media_player.den_speaker"]
    assert calls[0]["source_player"] == "media_player.cellar_party"


async def test_the_disco_command_is_unchanged_in_disco_mode(hass):
    await setup(hass, playing={"den_speaker": "playing", "den_ledfx_group": "playing"})
    await say(hass, "disco in the den")
    assert len(calls) == 1
    assert calls[0]["entity_id"] == ["media_player.den_ledfx_group"]
    assert calls[0]["source_player"] == "media_player.den_speaker"


# --- pause and stop ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sentence",
    [
        "pause the music in the den",
        "stop the music in the den",
        "pause music in the den",
        "stop music in den",
        "Pause the music on the den.",
        "STOP THE MUSIC IN THE DEN",
        "pause the music in the snug",
    ],
)
async def test_pause_and_stop_sentences(hass, sentence):
    await setup(hass, playing={"den_speaker": "playing", "cellar_speaker": "playing"})
    assert await say(hass, sentence) == "Paused the music in the den."
    assert pauses == [{"entity_id": ["media_player.den_speaker"]}]
    assert calls == []
    assert plays == []


async def test_pause_pauses_the_queue_owner_of_a_group(hass):
    await setup(hass, playing={"hall_a": "playing", "hall_sync": "playing"})
    await say(hass, "pause the music in the hall")
    assert pauses == [{"entity_id": ["media_player.hall_sync"]}]


async def test_pause_in_an_area_that_is_not_a_room(hass):
    await setup(hass, playing={"garage_speaker": "playing"})
    assert await say(hass, "pause the music in the garage") == "Paused the music in the garage."
    assert pauses == [{"entity_id": ["media_player.garage_speaker"]}]


async def test_pause_uses_the_extra_players_of_the_room(hass):
    await setup(hass, playing={"kitchen_radio": "playing"})
    await say(hass, "stop the music in the kitchen")
    assert pauses == [{"entity_id": ["media_player.kitchen_radio"]}]


async def test_pause_with_nothing_playing_in_the_room(hass):
    await setup(hass, playing={"hall_a": "playing"})
    assert await say(hass, "pause the music in the den") == "Nothing is playing in the den."
    assert pauses == []


@pytest.mark.parametrize("state", ["idle", "off", "unavailable", "paused"])
async def test_pause_ignores_players_that_are_not_playing(hass, state):
    await setup(hass, playing={"den_speaker": state})
    assert await say(hass, "pause the music in the den") == "Nothing is playing in the den."
    assert pauses == []


async def test_pause_counts_a_paused_player_when_paused_is_included(hass):
    await setup(hass, playing={"den_speaker": "paused"}, inputs={"include_paused": True})
    await say(hass, "pause the music in the den")
    assert pauses == [{"entity_id": ["media_player.den_speaker"]}]


async def test_pause_in_an_unknown_room(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "pause the music in the moon") == "I do not know a room called moon."
    assert pauses == []


async def test_pause_pauses_the_disco_group(hass):
    await setup(hass, playing={"den_ledfx_group": "playing"})
    assert await say(hass, "pause the music in the den") == "Paused the music in the den."
    assert pauses == [{"entity_id": ["media_player.den_ledfx_group"]}]


async def test_pause_pauses_the_disco_group_when_a_member_also_plays_its_queue(hass):
    await setup(hass, playing={"den_ledfx_group": "playing", "den_speaker": ("playing", "sync_den")})
    await say(hass, "pause the music in the den")
    assert pauses == [{"entity_id": ["media_player.den_ledfx_group"]}]


async def test_pause_ignores_an_idle_disco_group(hass):
    await setup(hass, playing={"den_ledfx_group": "idle"})
    assert await say(hass, "pause the music in the den") == "Nothing is playing in the den."
    assert pauses == []


async def test_pause_pauses_an_explicit_disco_player(hass):
    await setup(hass, playing={"attic_show": "playing"})
    await say(hass, "stop the music in the attic")
    assert pauses == [{"entity_id": ["media_player.attic_show"]}]


async def test_pause_finds_the_disco_group_of_an_area_that_is_not_a_room(hass):
    await setup(hass, playing={"garage_ledfx": "playing"})
    await say(hass, "pause the music in the garage")
    assert pauses == [{"entity_id": ["media_player.garage_ledfx"]}]


async def test_pause_does_not_touch_the_disco_group_of_another_room(hass):
    await setup(hass, playing={"cellar_party": "playing"})
    assert await say(hass, "pause the music in the den") == "Nothing is playing in the den."
    assert pauses == []


async def test_custom_pause_reply_and_sentence(hass):
    await setup(
        hass,
        playing={"den_speaker": "playing"},
        inputs={
            "pause_sentences": ["hush {room}"],
            "response_paused": "Quiet in the {{ source_label }}.",
        },
    )
    assert await say(hass, "hush the den") == "Quiet in the den."
    assert pauses == [{"entity_id": ["media_player.den_speaker"]}]


# --- the request as spoken, with a dotted artist ----------------------------------------------


@pytest.mark.parametrize(
    "sentence",
    [
        "play the sidewinder sleeps tonight by R. E. M. in the study",
        "play the sidewinder sleeps tonight by R.E.M. in the study",
        "play the sidewinder sleeps tonight by R E M in the study",
        "play track the sidewinder sleeps tonight by R. E. M. in the study",
    ],
)
async def test_dotted_initials_artist_and_leading_the_are_normalised(hass, sentence):
    await setup(hass, rooms=[{"names": "study", "default_player": "media_player.den_speaker"}])
    assert await say(hass, sentence) == "Playing sidewinder sleeps tonight on Den speaker."
    assert plays == [play("sidewinder sleeps tonight", "track", "media_player.den_speaker", artist="R.E.M.")]
    assert shuffles == [{"entity_id": ["media_player.den_speaker"], "shuffle": False}]


async def test_the_title_keeps_the_casing_that_was_spoken(hass):
    await setup(hass, rooms=[{"names": "study", "default_player": "media_player.den_speaker"}])
    assert await say(hass, "Play The Sidewinder Sleeps Tonight by R. E. M. in the study.") == (
        "Playing Sidewinder Sleeps Tonight on Den speaker."
    )
    assert plays == [play("Sidewinder Sleeps Tonight", "track", "media_player.den_speaker", artist="R.E.M.")]


async def test_the_article_is_kept_for_an_artist_request(hass):
    await setup(hass)
    await say(hass, "play the beatles in the den")
    assert plays == [play("the beatles", "artist", "media_player.den_speaker")]


async def test_a_word_that_is_not_an_initial_stops_the_join(hass):
    await setup(hass)
    await say(hass, "play Money by Pink A in the den")
    assert plays == [play("Money", "track", "media_player.den_speaker", artist="Pink A")]


# --- track search, then play by URI -----------------------------------------------------------


def track(name, uri, *artists):
    return {"media_type": "track", "name": name, "uri": uri, "artists": [{"name": a} for a in artists]}


SIDEWINDER = [
    track("Sidewinder Sleeps Tonite", "library://track/101", "R.E.M."),
    track("Chemical Marriage", "library://track/102", "Mr. Bungle"),
    track("The Sidewinder Sleeps Tonite", "library://track/103", "R.E.M."),
]
SEARCH_RESULTS = {
    "sidewinder sleeps tonight": [track("Chemical Marriage", "library://track/102", "Mr. Bungle")],
    "sidewinder sleeps": SIDEWINDER,
    "money": [track("Money", "library://track/201", "Pink Floyd"), track("Money", "library://track/202", "Other Band")],
    "sleep tonight": [track("Sleep Tonight", "library://track/301", "Garbage")],
}


async def test_track_is_found_by_the_short_search_and_played_by_uri(hass):
    rooms = [{"names": "study", "default_player": "media_player.den_speaker"}]
    await setup(hass, rooms=rooms, results=SEARCH_RESULTS)
    reply = await say(hass, "play the sidewinder sleeps tonight by R. E. M. in the study")
    assert reply == "Playing Sidewinder Sleeps Tonite on Den speaker."
    assert searches == ["sidewinder sleeps tonight", "sidewinder sleeps"]
    assert plays == [
        {"entity_id": ["media_player.den_speaker"], "media_id": "library://track/101", "media_type": "track", "extra": []}
    ]
    assert shuffles == [{"entity_id": ["media_player.den_speaker"], "shuffle": False}]


async def test_a_full_title_match_needs_no_second_search(hass):
    await setup(hass, results=SEARCH_RESULTS)
    assert await say(hass, "play Money by Pink Floyd in the den") == "Playing Money on Den speaker."
    assert searches == ["Money"]
    assert plays == [{"entity_id": ["media_player.den_speaker"], "media_id": "library://track/201", "media_type": "track", "extra": []}]


async def test_a_title_of_two_words_is_searched_once(hass):
    await setup(hass, results=SEARCH_RESULTS)
    await say(hass, "play sleep tonight by Garbage in the den")
    assert searches == ["sleep tonight"]
    assert plays[0]["media_id"] == "library://track/301"


async def test_the_artist_must_match_the_spoken_artist(hass):
    await setup(hass, results={"money": [track("Money", "library://track/202", "Other Band")]})
    assert await say(hass, "play Money by Pink Floyd in the den") == "I cannot find the track Money by Pink Floyd in Music Assistant."
    assert plays == []
    assert shuffles == []


async def test_no_matching_track_is_answered_and_nothing_plays(hass):
    rooms = [{"names": "study", "default_player": "media_player.den_speaker"}]
    await setup(hass, rooms=rooms, results={})
    reply = await say(hass, "play the sidewinder sleeps tonight by R. E. M. in the study")
    assert reply == "I cannot find the track sidewinder sleeps tonight by R.E.M. in Music Assistant."
    assert plays == []
    assert searches == ["sidewinder sleeps tonight", "sidewinder sleeps"]


async def test_a_failed_search_is_answered_and_nothing_plays(hass):
    await setup(hass, results="error")
    assert await say(hass, "play Money by Pink Floyd in the den") == "Music Assistant did not answer the search for Money."
    assert plays == []


async def test_a_leading_the_on_the_title_is_ignored_when_matching(hass):
    await setup(hass, results={"money": [track("The Money", "library://track/301", "Pink Floyd")]})
    await say(hass, "play Money by Pink Floyd in the den")
    assert plays[0]["media_id"] == "library://track/301"


async def test_dotted_and_spaced_initials_match_the_same_artist(hass):
    await setup(hass, results={"sidewinder sleeps tonite": [track("Sidewinder Sleeps Tonite", "library://track/101", "R.E.M.")]})
    await say(hass, "play sidewinder sleeps tonite by R E M in the den")
    assert searches[0] == "sidewinder sleeps tonite"
    assert plays[0]["media_id"] == "library://track/101"


async def test_without_a_music_assistant_integration_the_title_is_played_by_name(hass):
    await setup(hass)
    await say(hass, "play Money by Pink Floyd in the den")
    assert searches == []
    assert plays == [play("Money", "track", "media_player.den_speaker", artist="Pink Floyd")]


async def test_a_candidate_without_a_uri_is_skipped(hass):
    results = {"money": [{"media_type": "track", "name": "Money", "artists": [{"name": "Pink Floyd"}]},
                         track("Money", "library://track/501", "Pink Floyd")]}
    await setup(hass, results=results)
    await say(hass, "play Money by Pink Floyd in the den")
    assert plays[0]["media_id"] == "library://track/501"


async def test_an_exact_title_beats_an_earlier_partial_match(hass):
    results = {"sidewinder sleeps tonite": [
        track("Sidewinder Sleeps Tonite Live", "library://track/401", "R.E.M."),
        track("Sidewinder Sleeps Tonite", "library://track/402", "R.E.M."),
    ]}
    await setup(hass, results=results)
    await say(hass, "play sidewinder sleeps tonite by R.E.M. in the den")
    assert plays[0]["media_id"] == "library://track/402"


async def test_an_artist_request_searches_for_artists(hass):
    results = {"underworld": [{"media_type": "artist", "name": "Underworld", "uri": "library://artist/9"}]}
    await setup(hass, results=results)
    assert await say(hass, "play underworld in the den") == "Playing Underworld on Den speaker."
    assert searches == ["underworld"]
    assert search_calls[0]["media_type"] == ["artist"]
    assert plays == [play("library://artist/9", "artist", "media_player.den_speaker")]


# --- running several commands ----------------------------------------------------------------


# --- queue ("play next") ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "sentence",
    [
        "queue Money by Pink Floyd in the den",
        "enqueue Money by Pink Floyd in the den",
        "Queue Money by Pink Floyd on the den.",
        "queue Money by Pink Floyd in den",
    ],
)
async def test_queue_sentences_play_the_item_next(hass, sentence):
    await setup(hass, playing={"den_speaker": "playing"})
    reply = await say(hass, sentence)
    assert reply.startswith("Queued ") and reply.endswith(" on Den speaker.")
    assert plays == [play(plays[0]["media_id"], "track", "media_player.den_speaker", artist="Pink Floyd", enqueue="next")]
    assert calls == []


async def test_queue_is_recognised_in_any_case(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, "ENQUEUE MONEY BY PINK FLOYD IN THE DEN") == "Queued MONEY on Den speaker."
    assert plays == [play("MONEY", "track", "media_player.den_speaker", artist="PINK FLOYD", enqueue="next")]


async def test_queue_keeps_the_queue_and_leaves_shuffle_alone(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    await say(hass, "queue album Dark Side in the den")
    assert plays == [play("Dark Side", "album", "media_player.den_speaker", enqueue="next")]
    assert shuffles == []


async def test_a_queue_request_is_never_a_shuffle(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    await say(hass, "queue shuffle dance in the den")
    assert shuffles == []
    assert plays[0]["enqueue"] == "next"


@pytest.mark.parametrize(
    ("sentence", "media_id", "media_type"),
    [
        ("queue underworld in the den", "underworld", "artist"),
        ("queue artist Iron Maiden in the den", "Iron Maiden", "artist"),
        ("queue album Dark Side in the den", "Dark Side", "album"),
        ("queue playlist Classic Rock in the den", "Classic Rock", "playlist"),
        ("queue radio BBC Radio 1 in the den", "BBC Radio 1", "radio"),
        ("queue song Money in the den", "Money", "track"),
    ],
)
async def test_queue_takes_every_item_type(hass, sentence, media_id, media_type):
    await setup(hass, playing={"den_speaker": "playing"})
    assert await say(hass, sentence) == f"Queued {media_id} on Den speaker."
    assert plays == [play(media_id, media_type, "media_player.den_speaker", enqueue="next")]


@pytest.mark.parametrize("state", ["playing", "buffering", "paused"])
async def test_queue_plays_next_while_the_output_has_music(hass, state):
    await setup(hass, playing={"den_speaker": state})
    await say(hass, "queue underworld in the den")
    assert plays[0]["enqueue"] == "next"


@pytest.mark.parametrize("state", ["idle", "off", "standby"])
async def test_queue_on_an_idle_output_plays_now(hass, state):
    await setup(hass, playing={"den_speaker": state})
    assert await say(hass, "queue underworld in the den") == "Queued underworld on Den speaker."
    assert plays == [play("underworld", "artist", "media_player.den_speaker", enqueue="play")]


async def test_queue_uses_the_satellite_room_and_the_fallback(hass):
    sats = await setup(hass, playing={"den_speaker": "playing"})
    await say(hass, "queue underworld", device_id=sats["den"])
    await say(hass, "queue underworld", device_id=sats["none"])
    assert [p["entity_id"] for p in plays] == [["media_player.den_speaker"], ["media_player.garage_speaker"]]


async def test_queue_uses_the_disco_group_while_the_room_is_in_disco_mode(hass):
    await setup(hass, playing={"den_ledfx_group": "playing"})
    assert await say(hass, "queue Money by Pink Floyd in the den") == "Queued Money on Den LedFX group."
    assert plays == [play("Money", "track", "media_player.den_ledfx_group", artist="Pink Floyd", enqueue="next")]


async def test_queue_with_no_item_or_room_is_answered(hass):
    await setup(hass, rooms=[])
    assert await say(hass, "queue in the den") == "I did not catch what to play."
    await say(hass, "queue underworld in the moon")
    assert plays == []


async def test_queue_to_an_unavailable_output_is_refused(hass):
    await setup(hass, playing={"den_speaker": "unavailable"})
    assert await say(hass, "queue underworld in the den") == "Den speaker is not available."
    assert plays == []


async def test_queue_finds_the_track_by_search_and_queues_its_uri(hass):
    rooms = [{"names": "study", "default_player": "media_player.den_speaker"}]
    await setup(hass, rooms=rooms, playing={"den_speaker": "playing"}, results=SEARCH_RESULTS)
    reply = await say(hass, "enqueue the sidewinder sleeps tonight by R. E. M. in the study")
    assert reply == "Queued Sidewinder Sleeps Tonite on Den speaker."
    assert plays == [
        {
            "entity_id": ["media_player.den_speaker"],
            "media_id": "library://track/101",
            "media_type": "track",
            "enqueue": "next",
            "extra": [],
        }
    ]


async def test_queue_without_a_matching_track_queues_nothing(hass):
    rooms = [{"names": "study", "default_player": "media_player.den_speaker"}]
    await setup(hass, rooms=rooms, playing={"den_speaker": "playing"}, results=SEARCH_RESULTS)
    reply = await say(hass, "queue money by nobody in the study")
    assert reply.startswith("I cannot find")
    assert plays == []


async def test_a_play_request_sets_no_enqueue(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    await say(hass, "play underworld in the den")
    assert "enqueue" not in plays[0]


async def test_custom_queue_sentence_and_reply(hass):
    await setup(
        hass,
        playing={"den_speaker": "playing"},
        inputs={
            "queue_sentences": ["add {media_query} next in [the ]{room}"],
            "response_queued": "Next up: {{ media_title }} in {{ destination_name }}",
        },
    )
    assert await say(hass, "add underworld next in the den") == "Next up: underworld in Den speaker"
    assert plays[0]["enqueue"] == "next"


PUMPKINS = [
    track("Today", "library://track/70553", "Smashing Pumpkins"),
    track("Today", "library://track/38192", "The Smashing Pumpkins"),
]
PUMPKIN_RESULTS = {
    # Without the artist the short title returns five tracks by other artists.
    "today": [track("Things We Said Today", "plex--x://track/1", "The Beatles")] * 5,
    ("today", "smashing pumpkins"): PUMPKINS,
}


@pytest.mark.parametrize(
    "sentence",
    [
        "play today by the smashing pumpkins in the den",
        "play today by The Smashing Pumpkins in the den",
        "play today by smashing pumpkins in the den",
        "queue today by the smashing pumpkins in the den",
    ],
)
async def test_a_short_title_is_found_through_the_spoken_artist(hass, sentence):
    await setup(hass, playing={"den_speaker": "playing"}, results=PUMPKIN_RESULTS)
    reply = await say(hass, sentence)
    assert reply.endswith("Today on Den speaker."), reply
    assert plays[0]["media_id"] == "library://track/70553"
    assert plays[0]["media_type"] == "track"
    assert "artist" not in plays[0]


async def test_the_search_names_the_spoken_artist_and_asks_for_25_results(hass):
    await setup(hass, results=SEARCH_RESULTS)
    await say(hass, "play Money by Pink Floyd in the den")
    assert search_calls == [
        {"config_entry_id": search_calls[0]["config_entry_id"], "name": "Money", "media_type": ["track"], "artist": "Pink Floyd", "limit": 25}
    ]


async def test_the_short_search_also_names_the_artist(hass):
    rooms = [{"names": "study", "default_player": "media_player.den_speaker"}]
    await setup(hass, rooms=rooms, results=SEARCH_RESULTS)
    await say(hass, "play the sidewinder sleeps tonight by R. E. M. in the study")
    assert [(c["name"], c["artist"], c["limit"]) for c in search_calls] == [
        ("sidewinder sleeps tonight", "R.E.M.", 25),
        ("sidewinder sleeps", "R.E.M.", 25),
    ]


async def test_a_track_request_without_an_artist_sends_no_artist(hass):
    await setup(hass, results=SEARCH_RESULTS)
    await say(hass, "play track Money in the den")
    assert "artist" not in search_calls[0]
    assert search_calls[0]["limit"] == 25


def item(kind, name, uri, *artists):
    result = {"media_type": kind, "name": name, "uri": uri}
    if artists:
        result["artists"] = [{"name": a} for a in artists]
    return result


async def test_spoken_numbers_find_an_artist_named_with_digits(hass):
    results = {
        ("65 days of static", ""): [item("artist", "65daysofstatic", "library://artist/5")],
        "sixty five days of static": [item("artist", "Sixty Five Dollars", "library://artist/6")],
    }
    await setup(hass, results=results)
    assert await say(hass, "play sixty five days of static in the den") == "Playing 65daysofstatic on Den speaker."
    assert plays == [play("library://artist/5", "artist", "media_player.den_speaker")]
    assert searches == ["sixty five days of static", "65 days of static", "sixty five", "65 days"]


async def test_a_hyphenated_spoken_number_is_converted(hass):
    results = {("65 days of static", ""): [item("artist", "65daysofstatic", "library://artist/5")]}
    await setup(hass, results=results)
    await say(hass, "play sixty-five days of static in the den")
    assert plays == [play("library://artist/5", "artist", "media_player.den_speaker")]


@pytest.mark.parametrize(
    ("sentence", "candidate", "uri"),
    [
        ("play one more time by daft punk in the den", item("track", "One More Time", "library://track/1", "Daft Punk"), "library://track/1"),
        ("play seven nation army by the white stripes in the den", item("track", "7 Nation Army", "library://track/2", "The White Stripes"), "library://track/2"),
        ("play track nineteen by paul hardcastle in the den", item("track", "19", "library://track/3", "Paul Hardcastle"), "library://track/3"),
        ("play artist twenty one pilots in the den", item("artist", "twenty one pilots", "library://artist/4"), "library://artist/4"),
        ("play artist twenty one pilots in the den", item("artist", "21 Pilots", "library://artist/4"), "library://artist/4"),
        ("play artist blink one eighty two in the den", item("artist", "blink 182", "library://artist/7"), "library://artist/7"),
    ],
)
async def test_numbers_match_in_words_or_digits(hass, sentence, candidate, uri):
    # The service returns the candidate for any query, as Music Assistant does for a fuzzy match.
    class Any(dict):
        def get(self, key, default=None):
            return [candidate]

    await setup(hass, results=Any())
    reply = await say(hass, sentence)
    assert [p["media_id"] for p in plays] == [uri], reply


async def test_a_title_without_numbers_makes_no_extra_search(hass):
    await setup(hass, results=SEARCH_RESULTS)
    await say(hass, "play Money by Pink Floyd in the den")
    assert searches == ["Money"]


async def test_the_digit_search_names_the_artist_in_digits(hass):
    await setup(hass, results={})
    await say(hass, "play track the first by sixty five days of static in the den")
    assert [(c["name"], c["artist"]) for c in search_calls] == [
        ("first", "sixty five days of static"),
        ("first", "65 days of static"),
    ]


@pytest.mark.parametrize(
    ("sentence", "candidates", "media_type", "uri"),
    [
        (
            "play album dark side by pink floyd in the den",
            [item("album", "Dark Side", "library://album/1", "Someone Else"), item("album", "Dark Side", "library://album/2", "Pink Floyd")],
            "album",
            "library://album/2",
        ),
        ("play playlist classic rock in the den", [item("playlist", "Classic Rock Playlist", "library://playlist/3")], "playlist", "library://playlist/3"),
        ("play radio bbc radio 6 music in the den", [item("radio", "BBC Radio 6 Music", "library://radio/4")], "radio", "library://radio/4"),
        ("play today by smashing pumpkins in the den", [item("track", "Today (Remastered)", "library://track/5", "Smashing Pumpkins")], "track", "library://track/5"),
        ("play sidewinder sleeps tonite by r e m in the den", [item("track", "Sidewinder Sleeps Tonite - 2001 Remaster", "library://track/6", "R.E.M.")], "track", "library://track/6"),
    ],
)
async def test_each_item_type_is_found_by_search_and_played_by_uri(hass, sentence, candidates, media_type, uri):
    class Any(dict):
        def get(self, key, default=None):
            return candidates

    await setup(hass, results=Any())
    await say(hass, sentence)
    assert plays == [play(uri, media_type, "media_player.den_speaker")]
    assert {c["media_type"][0] for c in search_calls} == {media_type}


@pytest.mark.parametrize(
    ("sentence", "kind"),
    [
        ("play underworld in the den", "artist"),
        ("play album dark side in the den", "album"),
        ("play playlist classic rock in the den", "playlist"),
        ("play radio bbc radio 6 music in the den", "radio"),
        ("play track money in the den", "track"),
    ],
)
async def test_no_match_names_the_item_type(hass, sentence, kind):
    await setup(hass, results={})
    reply = await say(hass, sentence)
    assert reply.startswith(f"I cannot find the {kind} ") and reply.endswith(" in Music Assistant."), reply
    assert plays == [] and shuffles == []


async def test_a_prefix_needs_at_least_three_characters(hass):
    await setup(hass, results={"to": [item("artist", "Tori Amos", "library://artist/8")]})
    assert (await say(hass, "play to in the den")).startswith("I cannot find the artist to")
    assert plays == []


async def test_an_exact_name_beats_a_longer_name_that_starts_with_it(hass):
    candidates = [item("artist", "Queens of the Stone Age", "library://artist/1"), item("artist", "Queen", "library://artist/2")]
    await setup(hass, results={"queen": candidates})
    await say(hass, "play queen in the den")
    assert plays == [play("library://artist/2", "artist", "media_player.den_speaker")]


async def test_a_search_that_failed_is_not_reported_as_no_match(hass):
    await setup(hass, results="error")
    assert await say(hass, "play underworld in the den") == "Music Assistant did not answer the search for underworld."
    assert plays == []


async def test_a_second_search_that_answers_means_no_match_rather_than_failure(hass):
    await setup(hass, results={})
    assert (await say(hass, "play the sidewinder sleeps tonight by R. E. M. in the den")).startswith("I cannot find the track")


async def test_the_not_found_and_failed_replies_can_be_changed(hass):
    await setup(
        hass,
        results={},
        inputs={"response_no_match": "No {{ media.kind }} called {{ media.title }}", "response_search_failed": "Search broke"},
    )
    assert await say(hass, "play underworld in the den") == "No artist called underworld"


async def test_a_queue_request_for_an_artist_queues_the_found_uri(hass):
    results = {"underworld": [item("artist", "Underworld", "library://artist/9")]}
    await setup(hass, playing={"den_speaker": "playing"}, results=results)
    assert await say(hass, "queue underworld in the den") == "Queued Underworld on Den speaker."
    assert plays == [play("library://artist/9", "artist", "media_player.den_speaker", enqueue="next")]


async def test_commands_one_after_another_each_use_the_current_state(hass):
    await setup(hass, playing={"den_speaker": "playing"})
    await say(hass, "move the music from the den to the cellar")
    set_player(hass, "den_speaker", "idle")
    set_player(hass, "cellar_speaker", "playing")
    assert await say(hass, "move the music from the cellar to the loft") == "Moved the music from cellar to loft."
    assert [c["source_player"] for c in calls] == ["media_player.den_speaker", "media_player.cellar_speaker"]


async def test_commands_spoken_together_are_all_run(hass):
    await setup(hass, playing={"den_speaker": "playing", "loft_speaker": "playing"}, delay=0.05)
    replies = await asyncio.gather(
        say(hass, "move the music from the den to the cellar"),
        say(hass, "move the music from the loft to the kitchen"),
        say(hass, "disco in the den"),
    )
    assert replies[0] == "Moved the music from den to cellar."
    assert replies[1] == "Moved the music from loft to kitchen."
    assert len(calls) == 3


# --- model comparison -------------------------------------------------------------------------
#
# An independent Python model of the rules in the blueprint description. Each test builds one set of
# players, then repeatedly randomises states and queues, speaks a random sentence, and checks that
# the blueprint's reply class and transfer call are among the outcomes the model allows. The model
# returns a set of outcomes because the blueprint does not define the order of players that share an
# area, or of group players that share a queue.

PLAY_ITEMS = [
    ("underworld", ("underworld", "artist", None)),
    ("artist Iron Maiden", ("Iron Maiden", "artist", None)),
    ("album Dark Side", ("Dark Side", "album", None)),
    ("album Dark Side by Pink Floyd", ("Dark Side", "album", "Pink Floyd")),
    ("Money by Pink Floyd", ("Money", "track", "Pink Floyd")),
    ("song Money by the band Pink Floyd", ("Money", "track", "Pink Floyd")),
    ("playlist Classic Rock", ("Classic Rock", "playlist", None)),
    ("radio BBC Radio 1", ("BBC Radio 1", "radio", None)),
    ("", None),
]

SPOKEN = [
    "den", "snug", "cellar", "hall", "loft", "attic", "living room", "kitchen", "sync", "screen",
    "garage", "moon", "back porch area",
]
REPLY_CLASS = [
    ("Moved", "ok"), ("Disco in", "ok"), ("I do not know a room", "unknown_room"),
    ("I have no default player", "unknown_target"), ("Nothing is playing", "nothing_playing"),
    ("Music is playing in more than one", "ambiguous"), ("That music is already", "same"),
    ("I cannot find a LedFX group", "no_disco_group"), ("Playing", "ok"), ("Shuffling", "ok"),
    ("I did not catch", "no_item"), ("Say which room", "no_room"), ("Paused", "ok"),
    ("Queued", "ok"),
]


def slug(text):
    return re.sub(r"^the_", "", re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_"))


def classify(reply):
    for prefix, status in REPLY_CLASS:
        if reply.startswith(prefix):
            return status
    if reply.endswith("is not available."):
        return "target_unavailable"
    if reply.endswith("cannot play audio."):
        return "cannot_play"
    raise AssertionError(f"unclassified reply: {reply!r}")


class World:
    """The state of every player, as the model sees it."""

    def __init__(self, states, queues, kinds):
        self.states = states      # object id -> state, or None when the entity has no state
        self.queues = queues      # object id -> active queue or None
        self.kinds = kinds        # object id -> mass_player_type
        self.ids = sorted(PLAYERS)
        self.owner_of = {PLAYERS[o][1]: o for o in self.ids}

    def state(self, o):
        return self.states.get(o) or "unknown"


def model(world, include_paused, kind, source_name, target_name, sat_area):
    playing_states = {"playing", "buffering"} | ({"paused"} if include_paused else set())
    rooms = {}
    for room in ROOMS:
        for n in room["names"].split(","):
            rooms.setdefault(slug(n.strip()), room)
    source_key, target_key = slug(source_name or ""), slug(target_name or "")

    def obj(entity_id):
        return entity_id.removeprefix("media_player.")

    def is_playing(o):
        return world.state(o) in playing_states

    def area_players(area):
        return [o for o in world.ids if PLAYERS[o][4] == area]

    source_room = rooms.get(source_key) if source_key else None
    target_room = rooms.get(target_key) if target_key else None
    area_name = source_key.replace("_", "")
    source_area = (source_room.get("area") if source_room else (area_name if area_name in AREAS else None)) or None
    known = bool(source_room) or bool(source_area)

    # Candidates for the first playing player.
    if source_key:
        ordered = []
        if source_room:
            ordered = [obj(source_room["default_player"])] + [obj(e) for e in source_room.get("extra_players", [])]
        playing_ordered = [o for o in ordered if is_playing(o)]
        if playing_ordered:
            firsts = [playing_ordered[0]]
        else:
            firsts = [o for o in area_players(source_area) if is_playing(o)] if source_area else []
        multiple = False
    else:
        sat_playing = [o for o in area_players(sat_area) if is_playing(o)] if sat_area else []
        firsts = sat_playing or [o for o in world.ids if is_playing(o)]
        multiple = len({world.queues[o] for o in firsts if world.queues.get(o)}) > 1

    def chosen_sources(first):
        queue = world.queues.get(first)
        if not queue:
            return {first}, ""
        owner = world.owner_of.get(queue)
        if owner:
            return {owner}, queue
        groups = {
            g for g in world.ids
            if g != first and world.states[g] is not None and world.kinds[g] == "group" and world.queues.get(g) == queue
        }
        return (groups or {first}), queue

    def find_disco(room, name):
        """The group player that the disco command uses for a room."""
        if room and room.get("disco_player"):
            return obj(room["disco_player"])
        if not (room or name):
            return None
        names = room["names"] if room else name
        keys = [slug(n.strip()).replace("_", "") for n in names.split(",")]
        keys = [k for k in keys if k]
        for g in world.ids:
            if world.states[g] is None or world.kinds[g] != "group":
                continue
            tokens = slug(f"{g} {PLAYERS[g][3]}").split("_")
            joins = list(tokens)
            for i in range(len(tokens)):
                if i + 1 < len(tokens):
                    joins.append(tokens[i] + tokens[i + 1])
                if i + 2 < len(tokens):
                    joins.append(tokens[i] + tokens[i + 1] + tokens[i + 2])
            if "ledfx" in tokens and any(k in joins for k in keys):
                return g
        return None

    def output(room):
        """The disco group while the room is in disco mode, otherwise the default player."""
        disco = find_disco(room, None)
        if disco and is_playing(disco):
            return disco
        return obj(room["default_player"]) if room else None

    if kind == "pause":
        if not known:
            return {("unknown_room", None, None)}
        disco = find_disco(source_room, source_name)
        ordered = []
        if source_room:
            ordered = [obj(source_room["default_player"])] + [obj(e) for e in source_room.get("extra_players", [])]
        playing_ordered = [o for o in ordered if is_playing(o)]
        area_playing = [o for o in area_players(source_area) if is_playing(o)] if source_area else []
        if playing_ordered:
            firsts = [playing_ordered[0]]
        elif area_playing:
            firsts = area_playing
        elif disco and is_playing(disco):
            firsts = [disco]
        else:
            return {("nothing_playing", None, None)}
        return {("ok", s, None) for first in firsts for s in chosen_sources(first)[0]}

    if kind == "play":
        sat_room = next((r for r in ROOMS if sat_area and r.get("area") == sat_area), None)
        query = source_name or ""
        if not query or query.lower().startswith(("in ", "on ")):
            return {("no_item", None, None)}
        if target_key and not target_room:
            return {("unknown_target", None, None)}
        if target_room:
            destination = output(target_room)
        elif sat_room:
            destination = output(sat_room)
        else:
            destination = "garage_speaker"
        if world.state(destination) in ("unavailable", "unknown"):
            return {("target_unavailable", None, None)}
        if world.kinds[destination] in NON_AUDIO:
            return {("cannot_play", None, None)}
        return {("ok", None, destination)}

    if kind == "disco":
        destination = find_disco(source_room, source_name if source_key else None) if source_key else None
    else:
        destination = output(target_room)

    outcomes = set()
    for first in firsts or [None]:
        sources, queue = chosen_sources(first) if first else (set(), "")
        for source in sources or {None}:
            status = None
            if kind == "disco":
                if not known:
                    status = "unknown_room"
                elif not destination:
                    status = "no_disco_group"
                elif not firsts:
                    status = "nothing_playing"
            else:
                if not target_key or not destination:
                    status = "unknown_target"
                elif source_key and not known:
                    status = "unknown_room"
                elif not firsts:
                    status = "nothing_playing"
                elif not source_key and multiple:
                    status = "ambiguous"
            if status is None:
                if world.state(destination) in ("unavailable", "unknown"):
                    status = "target_unavailable"
                elif world.kinds[destination] in NON_AUDIO:
                    status = "cannot_play"
                elif destination == source or (queue and world.queues.get(destination) == queue):
                    status = "same"
                else:
                    status = "ok"
            outcomes.add((status, source if status == "ok" else None, destination if status == "ok" else None))
    return outcomes


def random_world(rnd):
    states, queues = {}, {}
    kinds = {o: PLAYERS[o][0] for o in PLAYERS}
    shared = sorted({PLAYERS[o][2] for o in PLAYERS}) + ["sq_lead"]
    for o, (_kind, _pid, default_queue, _name, _area) in PLAYERS.items():
        states[o] = rnd.choices(
            ["idle", "playing", "paused", "buffering", "unavailable", "off", None],
            weights=[30, 30, 8, 5, 8, 7, 3],
        )[0]
        roll = rnd.random()
        if roll < 0.6:
            queues[o] = default_queue
        elif roll < 0.9:
            queues[o] = rnd.choice(shared)
        else:
            queues[o] = None
    if rnd.random() < 0.3:
        kinds["den_display"] = rnd.choice(["player", "group", "light", "visualizer", "multi_channel"])
    return World(states, queues, kinds)


def random_request(rnd):
    kind = rnd.choices(["transfer", "move", "disco", "play", "room_music", "pause"], weights=[25, 12, 12, 25, 8, 18])[0]
    the = lambda: rnd.choice(["the ", ""])  # noqa: E731
    case = lambda s: rnd.choice([s, s.title(), s.upper()])  # noqa: E731
    verb = rnd.choice(["move", "transfer"])
    music = rnd.choice(["the music", "music"])
    if kind == "transfer":
        src, dst = rnd.choice(SPOKEN), rnd.choice(SPOKEN)
        return "transfer", src, dst, case(f"{verb} {music} from {the()}{src} to {the()}{dst}")
    if kind == "move":
        dst = rnd.choice(SPOKEN)
        return "transfer", None, dst, case(f"{verb} {music} to {the()}{dst}")
    if kind == "pause":
        room = rnd.choice(SPOKEN)
        return "pause", room, None, case(f"{rnd.choice(['pause', 'stop'])} {music} in {the()}{room}")
    if kind == "room_music":
        src, dst = rnd.choice(SPOKEN), rnd.choice(SPOKEN)
        return "transfer", src, dst, case(f"{verb} {the()}{src} music to {the()}{dst}")
    if kind == "play":
        query, expected = rnd.choice(PLAY_ITEMS)
        room = rnd.choice(SPOKEN + [None, None])
        if not query and not room:
            room = rnd.choice(SPOKEN)
        shuffle = rnd.random() < 0.2
        queued = not shuffle and rnd.random() < 0.25
        verb = "shuffle" if shuffle else rnd.choice(["queue", "enqueue"] if queued else ["play", "listen to"])
        preposition = rnd.choice(["in", "on"])
        text = " ".join(filter(None, [verb, query] + ([preposition, the() + room] if room else [])))
        return "play", query, room, text, expected, shuffle, queued
    room = rnd.choice(SPOKEN)
    return "disco", room, None, case(f"disco in {the()}{room}")


@pytest.mark.parametrize("include_paused", [False, True])
@pytest.mark.parametrize("seed", [1, 2])
async def test_blueprint_agrees_with_the_model(hass, include_paused, seed):
    sats = await setup(hass, inputs={"include_paused": include_paused})
    rnd = random.Random(seed * 1000 + int(include_paused))
    sat_choices = [(None, None), (sats["den"], "den"), (sats["garage"], "garage"), (sats["none"], None)]
    seen = set()
    disco_groups = {o for o in PLAYERS if PLAYERS[o][0] == "group" and ("ledfx" in o or o in ("attic_show", "cellar_party"))}
    for i in range(300):
        world = random_world(rnd)
        for o in PLAYERS:
            set_player(hass, o, world.states[o], world.queues[o], kind=world.kinds[o])
        kind, src, dst, text, *play_args = random_request(rnd)
        device_id, sat_area = rnd.choice(sat_choices)
        calls.clear()
        plays.clear()
        shuffles.clear()
        pauses.clear()
        reply = await say(hass, text, device_id=device_id)
        status = classify(reply)
        outcomes = model(world, include_paused, kind, src, dst, sat_area)
        if kind == "pause":
            actual = (status, pauses[0]["entity_id"][0].removeprefix("media_player.") if pauses else None, None)
            assert len(pauses) == (1 if status == "ok" else 0), (i, text, reply, pauses)
            assert calls == [] and plays == [] and shuffles == [], (i, text)
        elif kind == "play":
            actual = (status, None, plays[0]["entity_id"][0].removeprefix("media_player.") if plays else None)
            queued = play_args[2]
            assert len(plays) == (1 if status == "ok" else 0), (i, text, reply, plays)
            assert len(shuffles) == (1 if status == "ok" and not queued else 0), (i, text, reply, shuffles)
            assert calls == [], (i, text, calls)
            if plays:
                media_id, media_type, artist = play_args[0]
                assert plays[0]["media_id"] == media_id, (i, text, plays)
                assert plays[0]["media_type"] == media_type, (i, text, plays)
                assert plays[0].get("artist") == artist, (i, text, plays)
                if queued:
                    assert plays[0]["enqueue"] in ("next", "play"), (i, text, plays)
                    assert reply.startswith("Queued "), (i, text, reply)
                else:
                    assert "enqueue" not in plays[0], (i, text, plays)
                    assert shuffles[0]["shuffle"] is play_args[1], (i, text, shuffles)
                    assert shuffles[0]["entity_id"] == plays[0]["entity_id"]
        else:
            actual = (
                status,
                calls[0]["source_player"].removeprefix("media_player.") if calls else None,
                calls[0]["entity_id"][0].removeprefix("media_player.") if calls else None,
            )
            assert len(calls) == (1 if status == "ok" else 0), (i, text, reply, calls)
            assert plays == [] and shuffles == [] and pauses == [], (i, text, plays)
        assert actual in outcomes, f"iteration {i}: {text!r} sat={sat_area} -> {actual} not in {sorted(outcomes, key=str)}"
        seen.add(status)
        if status == "ok" and kind not in ("disco", "pause") and actual[2] in disco_groups:
            seen.add(f"{kind}_to_disco")
        if status == "ok" and kind == "pause" and actual[1] in disco_groups:
            seen.add("pause_disco")
    # Every outcome must occur, otherwise the comparison proves little.
    expected = {
        "ok", "same", "nothing_playing", "unknown_room", "unknown_target",
        "no_disco_group", "ambiguous", "target_unavailable", "cannot_play", "no_item",
        "play_to_disco", "transfer_to_disco", "pause_disco",
    }
    assert seen >= expected, expected - seen
