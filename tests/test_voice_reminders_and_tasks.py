"""Tests for blueprints/voice_reminders_and_tasks.yaml.

The tests load the blueprint into a real Home Assistant core with conversation,
a Local Calendar for timed reminders, Local to-do for tasks, and input_text
helpers for fired, cancelled, and pending state.
"""
import asyncio
import json
import shutil
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.components import conversation
from homeassistant.core import Context, SupportsResponse
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

ROOT = Path(__file__).resolve().parents[1] / "blueprints"
CALENDAR = "calendar.reminders"
TASKS = "todo.tasks"
SHOPPING = "todo.shopping"
FIRED = "input_text.reminders_fired"
CANCELLED = "input_text.reminders_cancelled"
PENDING = "input_text.reminders_pending"
ANSWERS = "automation.voice_reminder_answers"
CONTROLS = "automation.voice_reminder_controls"
SHOPPING_AUTOMATION = "automation.voice_shopping_list"


async def pump(n=400):
    for _ in range(n):
        await asyncio.sleep(0)


async def say(hass, text):
    result = await conversation.async_converse(hass, text, None, Context(), "en")
    return result.response.speech["plain"]["speech"]


async def items(hass, entity_id, status=None):
    data = {"entity_id": entity_id}
    if status:
        data["status"] = status
    response = await hass.services.async_call(
        "todo", "get_items", data, blocking=True, return_response=True
    )
    return response[entity_id]["items"]


async def cal_events(hass, start="2026-12-16 00:00:00", end="2027-12-31 00:00:00"):
    response = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": CALENDAR,
            "start_date_time": start,
            "end_date_time": end,
        },
        blocking=True,
        return_response=True,
    )
    events = response[CALENDAR]["events"]
    cancelled = hass.states.get(CANCELLED).state or ""
    cancelled_set = [part for part in cancelled.split(";;") if part]
    return [
        ev
        for ev in events
        if f"{ev.get('summary', '')}|||{ev.get('start', '')}" not in cancelled_set
    ]


async def clear_calendar(hass):
    from homeassistant.components.calendar import DATA_COMPONENT
    from homeassistant.util import dt as dt_util

    entity = hass.data[DATA_COMPONENT].get_entity(CALENDAR)
    start = dt_util.parse_datetime("2026-01-01T00:00:00-08:00")
    end = dt_util.parse_datetime("2028-01-01T00:00:00-08:00")
    events = await entity.async_get_events(hass, start, end)
    for event in events:
        if event.uid:
            await entity.async_delete_event(event.uid)
    await hass.services.async_call(
        "input_text",
        "set_value",
        {"entity_id": CANCELLED, "value": ""},
        blocking=True,
    )
    await hass.async_block_till_done()


async def add_list(hass, name, key):
    entry = MockConfigEntry(
        domain="local_todo",
        title=name,
        data={"todo_list_name": name, "storage_key": key},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def add_calendar(hass, name, key):
    entry = MockConfigEntry(
        domain="local_calendar",
        title=name,
        data={"calendar_name": name, "storage_key": key},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
def frozen(freezer):
    freezer.move_to("2026-12-16 15:00:00-08:00")
    return freezer


async def setup(hass, inputs=None):
    bp = Path(hass.config.path("blueprints/automation/howels"))
    bp.mkdir(parents=True, exist_ok=True)
    for name in (
        "voice_reminders_and_tasks.yaml",
        "voice_reminder_answers.yaml",
        "voice_reminder_controls.yaml",
        "voice_shopping_list.yaml",
    ):
        shutil.copy(ROOT / name, bp / name)
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    assert await async_setup_component(hass, "todo", {})
    assert await async_setup_component(hass, "calendar", {})
    assert await async_setup_component(hass, "persistent_notification", {})
    assert await async_setup_component(
        hass,
        "input_text",
        {
            "input_text": {
                "reminders_fired": {"name": "Reminders fired", "max": 255, "initial": "[]"},
                "reminders_cancelled": {"name": "Reminders cancelled", "max": 255, "initial": ""},
                "reminders_pending": {"name": "Reminders pending", "max": 255, "initial": ""},
            }
        },
    )
    storage = Path(hass.config.path(".storage"))
    storage.mkdir(parents=True, exist_ok=True)
    for leftover in storage.glob("local_todo.*.ics"):
        leftover.unlink()
    for leftover in storage.glob("local_calendar.*.ics"):
        leftover.unlink()
    await add_calendar(hass, "Reminders", "reminders")
    await add_list(hass, "Tasks", "tasks")
    await add_list(hass, "Shopping", "shopping")
    blueprint_inputs = {
        "reminder_calendar": CALENDAR,
        "task_list": TASKS,
        "reminders_fired": FIRED,
        "reminders_cancelled": CANCELLED,
        "reminders_pending": PENDING,
        "reminder_answers": ANSWERS,
        "reminder_controls": CONTROLS,
    }
    blueprint_inputs.update(inputs or {})
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "id": "voice_reminders",
                    "alias": "Voice reminders",
                    "use_blueprint": {
                        "path": "howels/voice_reminders_and_tasks.yaml",
                        "input": blueprint_inputs,
                    },
                },
                {
                    "id": "voice_reminder_answers",
                    "alias": "Voice reminder answers",
                    "use_blueprint": {
                        "path": "howels/voice_reminder_answers.yaml",
                        "input": {"reminders_pending": PENDING},
                    },
                },
                {
                    "id": "voice_reminder_controls",
                    "alias": "Voice reminder controls",
                    "use_blueprint": {
                        "path": "howels/voice_reminder_controls.yaml",
                        "input": {
                            "reminder_calendar": CALENDAR,
                            "reminders_fired": FIRED,
                        },
                    },
                },
                {
                    "id": "voice_shopping_list",
                    "alias": "Voice shopping list",
                    "use_blueprint": {
                        "path": "howels/voice_shopping_list.yaml",
                        "input": {"shopping_list": SHOPPING},
                    },
                },
            ]
        },
    )
    await hass.async_block_till_done()
    assert hass.states.get(ANSWERS).state == "off"
    assert hass.states.get(CONTROLS).state == "off"
    assert hass.states.get(SHOPPING_AUTOMATION).state == "on"


@pytest.fixture(autouse=True)
def no_template_errors(caplog):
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


def fired_rows(hass):
    raw = hass.states.get(FIRED).state
    if raw in ("unknown", "unavailable", "", "[]"):
        return []
    return json.loads(raw)


async def test_entities_exist(hass, frozen):
    await setup(hass)
    assert hass.states.get(CALENDAR) is not None
    assert hass.states.get(TASKS) is not None
    assert hass.states.get(SHOPPING) is not None
    assert hass.states.get(FIRED) is not None


@pytest.mark.parametrize(
    "sentence,title,due",
    [
        ("remind me to call mom at noon tomorrow", "Call mom", "2026-12-17T12:00:00"),
        ("remind me to check the oven in 20 minutes", "Check the oven", "2026-12-16T15:20:00"),
        ("remind me in twenty minutes to check the oven", "Check the oven", "2026-12-16T15:20:00"),
        ("set a reminder for tomorrow morning to call the dentist", "Call the dentist", "2026-12-17T08:00:00"),
        ("remind me to take the bins out every wednesday at 8 pm", "Take the bins out", "2026-12-16T20:00:00"),
        ("remind me at 5 pm to leave", "Leave", "2026-12-16T17:00:00"),
        ("create a reminder to buy milk at 9 am", "Buy milk", "2026-12-17T09:00:00"),
    ],
)
async def test_create_reminder(hass, frozen, sentence, title, due):
    await setup(hass)
    reply = await say(hass, sentence)
    assert "remind you" in reply.lower()
    events = await cal_events(hass)
    assert len(events) == 1
    assert events[0]["summary"] == title
    assert events[0]["start"].startswith(due[:16])


async def test_untimed_reminder_goes_to_tasks(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me to call mom")
    assert "Added" in reply
    assert "What time" not in reply
    rows = await items(hass, TASKS, "needs_action")
    assert len(rows) == 1
    assert rows[0]["summary"] == "Call mom"
    assert "kind=reminder" in rows[0].get("description", "")
    assert hass.states.get(ANSWERS).state == "off"
    assert await cal_events(hass) == []


async def test_buy_five_apples_is_not_a_time(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me to buy 5 apples")
    assert "Added" in reply
    rows = await items(hass, TASKS, "needs_action")
    assert rows[0]["summary"] == "Buy 5 apples"


async def test_query_and_cancel(hass, frozen):
    await setup(hass)
    await say(hass, "remind me to call mom at noon tomorrow")
    reply = await say(hass, "what are my reminders")
    assert "Call mom" in reply
    reply = await say(hass, "cancel my reminder to call mom")
    assert "cancelled" in reply.lower()
    reply = await say(hass, "what are my reminders")
    assert "no reminders" in reply.lower()


async def test_task_and_shopping(hass, frozen):
    await setup(hass)
    reply = await say(hass, "add a task to buy milk")
    assert "Buy milk" in reply
    reply = await say(hass, "what are my tasks")
    assert "Buy milk" in reply
    reply = await say(hass, "add eggs and bread to my shopping list")
    assert "Eggs" in reply and "Bread" in reply
    reply = await say(hass, "what's on my shopping list")
    assert "Eggs" in reply and "Bread" in reply
    reply = await say(hass, "remove eggs from my shopping list")
    assert "Eggs" in reply
    reply = await say(hass, "mark buy milk as done")
    assert "Completed" in reply


@pytest.mark.parametrize(
    "sentence",
    [
        "set a timer for 5 minutes",
        "turn off the lights",
        "what is the temperature in the kitchen",
        "play the beatles",
        "pause the music in the study",
        "next track",
        "what's the weather tomorrow",
        "never mind",
        "timer for 5 minutes",
        "add milk to my list",
        "complete milk from my shopping list",
        "add milk to the jobs list",
        "turn off the lights at 5 pm",
        "at home",
        "at the store",
        "i am",
        "yes i am",
        "see you at 5 pm",
        "tomorrow",
        "5 pm",
        "snooze",
        "dismiss",
    ],
)
async def test_unrelated_sentences_do_not_trigger(hass, frozen, sentence):
    await setup(hass)
    watched = (
        "automation.voice_reminders",
        ANSWERS,
        CONTROLS,
        SHOPPING_AUTOMATION,
    )
    before = {
        entity_id: hass.states.get(entity_id).attributes.get("last_triggered")
        for entity_id in watched
    }
    await conversation.async_converse(hass, sentence, None, Context(), "en")
    after = {
        entity_id: hass.states.get(entity_id).attributes.get("last_triggered")
        for entity_id in watched
    }
    assert after == before


async def test_location_reminder_refused(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me when i get home to take the bins out")
    assert "place" in reply.lower()
    assert await cal_events(hass) == []


async def test_work_at_home_is_not_a_place_reminder(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me to work at home tomorrow")
    assert "remind you" in reply.lower()
    events = await cal_events(hass)
    assert events[0]["summary"] == "Work at home"
    assert events[0]["start"].startswith("2026-12-17T08:00")


async def test_reminder_fires(hass, frozen):
    await setup(hass)
    notes = []

    async def created(call):
        notes.append(dict(call.data))

    hass.services.async_register("persistent_notification", "create", created)
    await say(hass, "remind me to call mom in 20 minutes")
    frozen.tick(timedelta(minutes=21))
    async_fire_time_changed(hass)
    await pump()
    await hass.async_block_till_done()
    assert any("Call mom" in (n.get("message") or "") for n in notes)
    assert fired_rows(hass)
    assert hass.states.get(CONTROLS).state == "on"
    assert hass.states.get(ANSWERS).state == "off"
    reply = await say(hass, "dismiss")
    assert "Dismissed" in reply
    assert fired_rows(hass) == []
    assert hass.states.get(CONTROLS).state == "off"


async def test_repeat_moves_forward(hass, frozen):
    await setup(hass)
    await say(hass, "remind me to drink water every day at 4 pm")
    events = await cal_events(hass)
    assert events[0]["start"].startswith("2026-12-16T16:00")
    frozen.tick(timedelta(hours=1, minutes=1))
    async_fire_time_changed(hass)
    await pump()
    await hass.async_block_till_done()
    assert fired_rows(hass)
    reply = await say(hass, "snooze")
    assert "Snoozed" in reply
    assert fired_rows(hass) == []
    events = await cal_events(hass, start="2026-12-16 16:10:00")
    snoozed = [e for e in events if e["start"].startswith("2026-12-16T16:11")]
    assert snoozed
    assert "repeat=day" in (snoozed[0].get("description") or "")
    await hass.services.async_call(
        "input_text",
        "set_value",
        {
            "entity_id": FIRED,
            "value": json.dumps(
                [
                    {
                        "uid": "test-uid",
                        "summary": "Drink water",
                        "start": snoozed[0]["start"],
                        "description": snoozed[0].get("description")
                        or "voice=1;repeat=day;series=2026-12-16T16:00:00-08:00",
                    }
                ]
            ),
        },
        blocking=True,
    )
    await hass.services.async_call(
        "automation", "turn_on", {"entity_id": CONTROLS}, blocking=True
    )
    reply = await say(hass, "dismiss")
    assert "Dismissed" in reply
    events = await cal_events(hass, start="2026-12-17 00:00:00")
    assert any(
        e["start"].startswith("2026-12-17T16:00") and "repeat=day" in (e.get("description") or "")
        for e in events
    )


async def test_time_without_title_keeps_the_time_in_the_question(hass, frozen):
    await setup(hass)
    reply = await say(hass, "set a reminder for friday at 9")
    assert "Friday" in reply
    assert "09:00" in reply
    assert hass.states.get(PENDING).state.startswith("pending=title")
    assert hass.states.get(ANSWERS).state == "on"
    reply = await say(hass, "remind me to call mom")
    assert "Call mom" in reply
    events = await cal_events(hass)
    assert len(events) == 1
    assert events[0]["summary"] == "Call mom"
    assert events[0]["start"].startswith("2026-12-18T09:00")
    assert hass.states.get(PENDING).state in ("", "unknown")


async def test_half_past_and_colon_time(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me to leave at half past 5")
    assert "05:30" in reply
    events = await cal_events(hass)
    assert events[0]["start"].startswith("2026-12-17T05:30")
    await say(hass, "cancel my reminder to leave")
    reply = await say(hass, "remind me to leave at half past 5 pm")
    assert "17:30" in reply
    events = await cal_events(hass)
    assert any(e["start"].startswith("2026-12-16T17:30") for e in events)


async def test_next_reminder_is_the_soonest(hass, frozen):
    await setup(hass)
    await say(hass, "remind me to call mom tomorrow at noon")
    await say(hass, "remind me to leave at 5 pm")
    reply = await say(hass, "what is my next reminder")
    assert "Leave" in reply
    assert "Call mom" not in reply


async def test_snooze_moves_a_fired_reminder(hass, frozen):
    await setup(hass)
    await say(hass, "remind me to call mom in 20 minutes")
    frozen.tick(timedelta(minutes=21))
    async_fire_time_changed(hass)
    await pump()
    await hass.async_block_till_done()
    reply = await say(hass, "snooze for 20 minutes")
    assert "Snoozed" in reply
    assert fired_rows(hass) == []
    events = await cal_events(hass, start="2026-12-16 15:40:00")
    assert any(e["start"].startswith("2026-12-16T15:41") for e in events)


async def test_pending_title_expires(hass, frozen):
    await setup(hass)
    await say(hass, "set a reminder for friday at 9")
    assert hass.states.get(PENDING).state.startswith("pending=title")
    frozen.tick(timedelta(minutes=6))
    async_fire_time_changed(hass)
    await pump()
    await hass.async_block_till_done()
    assert hass.states.get(PENDING).state in ("", "unknown")
    assert hass.states.get(ANSWERS).state == "off"


async def test_untimed_does_not_ask_satellite(hass, frozen):
    await setup(hass)
    entry = MockConfigEntry(domain="demo", title="Kitchen satellite")
    entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("demo", "kitchen-satellite")},
    )
    entities.async_get_or_create(
        "assist_satellite",
        "demo",
        "kitchen",
        device_id=device.id,
        suggested_object_id="kitchen",
    )
    asked = []

    async def ask(call):
        asked.append(call.data["question"])
        return {"id": None, "sentence": "tomorrow at noon"}

    hass.services.async_register(
        "assist_satellite",
        "ask_question",
        ask,
        supports_response=SupportsResponse.ONLY,
    )
    result = await conversation.async_converse(
        hass, "remind me to call mom", None, Context(), "en", device_id=device.id
    )
    reply = result.response.speech["plain"]["speech"]
    assert asked == []
    assert "Added" in reply
    rows = await items(hass, TASKS, "needs_action")
    assert rows[0]["summary"] == "Call mom"


async def test_bare_number_stays_in_the_title(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me to buy 5 apples tomorrow")
    assert "Buy 5 apples" in reply
    events = await cal_events(hass)
    assert events[0]["summary"] == "Buy 5 apples"
    assert events[0]["start"].startswith("2026-12-17T08:00")


async def test_someone_is_not_one_oclock(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me to call someone tomorrow")
    assert "Call someone" in reply
    events = await cal_events(hass)
    assert events[0]["summary"] == "Call someone"
    assert events[0]["start"].startswith("2026-12-17T08:00")


async def test_later_at_time_wins_over_a_title_number(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me to take 2 pills at 8")
    assert "remind you" in reply.lower()
    events = await cal_events(hass)
    assert events[0]["summary"] == "Take 2 pills"
    assert events[0]["start"].startswith("2026-12-17T08:00")


async def test_impossible_clock_is_refused(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me to call mom at 24")
    assert "did not catch the time" in reply.lower()
    assert await cal_events(hass) == []
    reply = await say(hass, "remind me to call mom at 5:99 pm")
    assert "did not catch the time" in reply.lower()
    assert await cal_events(hass) == []


async def test_delete_the_task_sentence(hass, frozen):
    await setup(hass)
    await say(hass, "add a task to buy milk")
    reply = await say(hass, "delete the task to buy milk")
    assert "deleted" in reply.lower()
    assert await items(hass, TASKS, "needs_action") == []


async def test_colon_time(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me to leave at 5:30 pm")
    assert "17:30" in reply
    events = await cal_events(hass)
    assert events[0]["summary"] == "Leave"


async def test_mac_and_cheese_stays_one_item(hass, frozen):
    await setup(hass)
    reply = await say(hass, "add mac and cheese to my shopping list")
    assert "Mac and cheese" in reply
    rows = await items(hass, SHOPPING, "needs_action")
    assert [row["summary"] for row in rows] == ["Mac and cheese"]


async def test_untimed_reminders_leave_tasks_alone(hass, frozen):
    await setup(hass)
    await say(hass, "remind me to call mom")
    await say(hass, "add a task to buy milk")
    reply = await say(hass, "what are my reminders")
    assert "Call mom" in reply
    assert "Buy milk" not in reply
    reply = await say(hass, "what are my tasks")
    assert "Buy milk" in reply
    assert "Call mom" not in reply
    await say(hass, "cancel all reminders")
    rows = await items(hass, TASKS, "needs_action")
    assert [row["summary"] for row in rows] == ["Buy milk"]


async def test_remind_me_at_nine_am_is_not_stolen(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me at 9 am")
    assert "What should I remind you about" in reply
    assert "no reminder waiting" not in reply.lower()
    reply = await say(hass, "remind me to call mom")
    events = await cal_events(hass)
    assert len(events) == 1
    assert events[0]["summary"] == "Call mom"
    assert events[0]["start"].startswith("2026-12-17T09:00")


async def test_google_article_and_shopping_forms(hass, frozen):
    await setup(hass)
    await say(hass, "remind me to empty the dishwasher at noon tomorrow")
    reply = await say(hass, "delete the reminder to empty the dishwasher")
    assert "cancelled" in reply.lower() or "deleted" in reply.lower()
    reply = await say(hass, "add buy milk to the to do list")
    assert "Buy milk" in reply
    await say(hass, "add milk to my shopping list")
    reply = await say(hass, "whats on my shopping list")
    assert "Milk" in reply
    reply = await say(hass, "check milk off my shopping list")
    assert "Milk" in reply
    reply = await say(hass, "please remind me to call mom at noon tomorrow")
    assert "Call mom" in reply


async def test_parser_keeps_relative_and_weekday_rules(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me in a minute to check the oven")
    assert "Check the oven" in reply
    events = await cal_events(hass)
    assert events[0]["start"].startswith("2026-12-16T15:01")
    await clear_calendar(hass)
    await say(hass, "remind me to check the oven in 2 days at 5 pm")
    events = await cal_events(hass)
    assert events[0]["summary"] == "Check the oven"
    assert events[0]["start"].startswith("2026-12-18T17:00")
    await clear_calendar(hass)
    await say(hass, "remind me to take the bins out every wednesday at 8 am")
    events = await cal_events(hass)
    assert events[0]["start"].startswith("2026-12-23T08:00")
    await clear_calendar(hass)
    reply = await say(hass, "remind me to watch monday night football tomorrow")
    assert "monday night football" in reply.lower()
    events = await cal_events(hass)
    assert events[0]["summary"] == "Watch monday night football"
    assert events[0]["start"].startswith("2026-12-17T08:00")
    await clear_calendar(hass)
    await say(hass, "remind me to call mom on december 25")
    events = await cal_events(hass)
    assert events[0]["summary"] == "Call mom"
    assert events[0]["start"].startswith("2026-12-25T08:00")
    await clear_calendar(hass)
    await say(hass, "remind me in twenty five minutes to stretch")
    events = await cal_events(hass)
    assert events[0]["summary"] == "Stretch"
    assert events[0]["start"].startswith("2026-12-16T15:25")
    await clear_calendar(hass)
    await say(hass, "remind me to call mom every month")
    events = await cal_events(hass)
    assert events[0]["start"].startswith("2027-01-16T08:00")
    assert "day=16" in (events[0].get("description") or "")


async def test_query_lists_untimed_reminders(hass, frozen):
    await setup(hass)
    await say(hass, "remind me to call mom")
    reply = await say(hass, "what are my reminders")
    assert "Call mom" in reply


async def test_shopping_remove_requires_the_item_name(hass, frozen):
    await setup(hass)
    await say(hass, "add almond milk to my shopping list")
    reply = await say(hass, "remove milk from my shopping list")
    assert "cannot find" in reply.lower()
    rows = await items(hass, SHOPPING, "needs_action")
    assert rows[0]["summary"] == "Almond milk"
    await say(hass, "add peanut butter and jelly to my shopping list")
    rows = await items(hass, SHOPPING, "needs_action")
    assert "Peanut butter and jelly" in [row["summary"] for row in rows]


async def test_shopping_sentences_stay_quiet_when_the_shopping_automation_is_off(hass, frozen):
    await setup(hass)
    await hass.services.async_call(
        "automation", "turn_off", {"entity_id": SHOPPING_AUTOMATION}, blocking=True
    )
    before = hass.states.get(SHOPPING_AUTOMATION).attributes.get("last_triggered")
    reply = await say(hass, "add milk to my shopping list")
    assert hass.states.get(SHOPPING_AUTOMATION).attributes.get("last_triggered") == before
    assert "milk" in reply.lower()
    rows = await items(hass, SHOPPING, "needs_action")
    assert [row["summary"] for row in rows] == ["Milk"]


async def test_passed_weekday_moves_to_next_week(hass, frozen):
    frozen.move_to("2026-12-18 15:00:00-08:00")
    await setup(hass)
    reply = await say(hass, "remind me to call mom friday at 9 am")
    assert "09:00" in reply
    events = await cal_events(hass)
    assert events[0]["start"].startswith("2026-12-25T09:00")


@pytest.mark.parametrize(
    "sentence",
    [
        "add reminder at 11:32 to get laundry",
        "add a reminder at 11:32 to get laundry",
        "remind me at 11:32 to get laundry",
        "set a reminder at 11:32 to get laundry",
        "remind me to get laundry at 11:32",
        "remind me to get laundry at 11.32",
        "remind me to get laundry at 11 32",
    ],
)
async def test_exact_24h_times_and_add_reminder(hass, frozen, sentence):
    await setup(hass)
    reply = await say(hass, sentence)
    assert "remind you" in reply.lower()
    assert "11:32" in reply
    events = await cal_events(hass)
    assert len(events) == 1
    assert events[0]["summary"] == "Get laundry"
    assert events[0]["start"].startswith("2026-12-17T11:32")


async def test_exact_24h_afternoon_time(hass, frozen):
    await setup(hass)
    reply = await say(hass, "remind me to leave at 17:05")
    assert "17:05" in reply
    events = await cal_events(hass)
    assert events[0]["start"].startswith("2026-12-16T17:05")


async def test_spoken_word_clock(hass, frozen):
    await setup(hass)
    reply = await say(hass, "set a reminder for eleven fifty three to do a little dance")
    assert "remind you" in reply.lower()
    assert "11:53" in reply
    events = await cal_events(hass)
    assert events[0]["summary"] == "Do a little dance"
    assert events[0]["start"].startswith("2026-12-17T11:53")


async def test_cancel_waiting_title(hass, frozen):
    await setup(hass)
    await say(hass, "set a reminder for friday at 9")
    assert hass.states.get(ANSWERS).state == "on"
    reply = await say(hass, "never mind")
    assert "cancelled" in reply.lower()
    assert hass.states.get(PENDING).state in ("", "unknown")
    assert hass.states.get(ANSWERS).state == "off"
