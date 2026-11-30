"""Tests for blueprints/music_assistant_room_transfer.yaml.

The tests load the blueprint into a real Home Assistant core with the conversation integration and
speak each sentence through the default conversation agent. Fake Music Assistant players carry the
registry data and attributes the real integration sets:

* an entity with platform music_assistant, listed in entity_sources, which integration_entities()
  reads;
* a device whose identifier is ("music_assistant", player_id), which the blueprint compares with the
  active_queue attribute to find the player that owns a queue;
* the attributes mass_player_type and active_queue.

A fake music_assistant.transfer_queue service records the calls. The last part of the file compares
the blueprint with an independent Python model over randomised worlds.
"""
import asyncio
import random
import re
import shutil
from pathlib import Path

import pytest
from homeassistant.components import conversation
from homeassistant.core import Context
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


async def setup(hass, playing=None, rooms=None, inputs=None, drop=(), no_device=(), foreign=None, delay=0):
    """Create players and the automation. Returns the satellite device IDs."""
    calls.clear()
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
    for label, area in (("den", "den"), ("none", None)):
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

    hass.services.async_register("music_assistant", "transfer_queue", transfer)

    blueprint_inputs = {"rooms": ROOMS if rooms is None else rooms}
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
        "play disco in the den",
        "disco",
        "disco music in the den",
        "transfer",
        "move the music",
        "move the music from the den",
        "stop the music in the den",
        "play the music from the den to the cellar",
        "what is the music in the den",
        "turn the music off in the den",
    ],
)
async def test_sentences_that_must_not_run_the_blueprint(hass, sentence):
    await setup(hass, playing={"den_speaker": "playing"})
    await say(hass, sentence)
    assert calls == []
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


# --- running several commands ----------------------------------------------------------------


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

SPOKEN = [
    "den", "snug", "cellar", "hall", "loft", "attic", "living room", "kitchen", "sync", "screen",
    "garage", "moon", "back porch area",
]
REPLY_CLASS = [
    ("Moved", "ok"), ("Disco in", "ok"), ("I do not know a room", "unknown_room"),
    ("I have no default player", "unknown_target"), ("Nothing is playing", "nothing_playing"),
    ("Music is playing in more than one", "ambiguous"), ("That music is already", "same"),
    ("I cannot find a LedFX group", "no_disco_group"),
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

    if kind == "disco":
        destination = None
        if source_room and source_room.get("disco_player"):
            destination = obj(source_room["disco_player"])
        elif source_key:
            names = source_room["names"] if source_room else source_name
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
                    destination = g
                    break
    else:
        destination = obj(target_room["default_player"]) if target_room else None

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
    kind = rnd.choices(["transfer", "move", "disco"], weights=[55, 25, 20])[0]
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
    room = rnd.choice(SPOKEN)
    return "disco", room, None, case(f"disco in {the()}{room}")


@pytest.mark.parametrize("include_paused", [False, True])
@pytest.mark.parametrize("seed", [1, 2])
async def test_blueprint_agrees_with_the_model(hass, include_paused, seed):
    sats = await setup(hass, inputs={"include_paused": include_paused})
    rnd = random.Random(seed * 1000 + int(include_paused))
    sat_choices = [(None, None), (sats["den"], "den"), (sats["none"], None)]
    seen = set()
    for i in range(220):
        world = random_world(rnd)
        for o in PLAYERS:
            set_player(hass, o, world.states[o], world.queues[o], kind=world.kinds[o])
        kind, src, dst, text = random_request(rnd)
        device_id, sat_area = rnd.choice(sat_choices)
        calls.clear()
        reply = await say(hass, text, device_id=device_id)
        status = classify(reply)
        outcomes = model(world, include_paused, kind, src, dst, sat_area)
        actual = (
            status,
            calls[0]["source_player"].removeprefix("media_player.") if calls else None,
            calls[0]["entity_id"][0].removeprefix("media_player.") if calls else None,
        )
        assert len(calls) == (1 if status == "ok" else 0), (i, text, reply, calls)
        assert actual in outcomes, f"iteration {i}: {text!r} sat={sat_area} -> {actual} not in {sorted(outcomes, key=str)}"
        seen.add(status)
    # Every outcome must occur, otherwise the comparison proves little.
    expected = {
        "ok", "same", "nothing_playing", "unknown_room", "unknown_target",
        "no_disco_group", "ambiguous", "target_unavailable", "cannot_play",
    }
    assert seen >= expected, expected - seen
