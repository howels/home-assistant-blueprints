# home-assistant-blueprints

Home Assistant blueprints by howels.

| Path | Contents |
|----|----|
| `blueprints/pause_automations_on_service_restart.yaml` | Turns selected automations off while a service restarts, runs an action, and turns back on only the automations that were on. Restores them if that run is aborted. Usage with the Mosquitto broker and ha-midi is in the readmes below. |
| `examples/mosquitto_broker.md` | The Mosquitto broker add-on running sensor used as that blueprint's service sensor. |
| `examples/ha_midi_restart.md` | The `shell_command` that restarts the ha-midi bridge, and the SSH and systemd requirements. |
| `blueprints/room_occupancy.yaml` | Restores a room's lighting on entry and saves it, then turns the lights off, when the room is clear. |
| `blueprints/zha_aurora_dimmer_lights.yaml` | Controls up to two light groups from a ZHA Aurora dimmer or smart knob. Handles step events and absolute level events, with adjustable sensitivity. |
| `blueprints/ledfx_playback.yaml` | Starts and stops a room's LedFX player from the playing state of its Music Assistant players. |
| `blueprints/music_assistant_room_transfer.yaml` | Voice commands for Music Assistant rooms. Plays an artist, album, track, playlist or radio station in a room ("play Money by Pink Floyd in the study"). Queues an item to play after the current track, with the queue kept ("queue Money by Pink Floyd in the study", "enqueue …"). Pauses a room ("pause the music in the study", "stop the music in the study"). Moves the playing queue from one room to another ("move the kitchen music to the bathroom"). Moves it to a room's LedFX group ("disco in the kitchen"). A room whose LedFX group is playing receives play and move requests on that group. Rooms and their default players are blueprint inputs. |
| `blueprints/voice_reminders_and_tasks.yaml` | Voice commands for reminders and tasks, using the spoken forms of the non-LLM Google Assistant. Timed reminders are stored on a dedicated calendar. Untimed reminders go to the task list. Calendar event start fires the announcement. |
| `blueprints/voice_reminder_answers.yaml` | "Never mind" and cancel for a reminder waiting for a title. The automation starts off. The reminders automation turns it on only while a reminder is waiting. |
| `blueprints/voice_reminder_controls.yaml` | Snooze and dismiss sentences. The automation starts off. The reminders automation turns it on only while a reminder has fired. |
| `blueprints/voice_shopping_list.yaml` | Shopping-list sentences. Create this automation only when those sentences should be handled here. While it is off, the built-in shopping-list intents keep the phrases. |
| `blueprints/wled-matrix-album-art.yaml` | Shows a media player's album art on a WLED matrix and clears the matrix when playback stops. |
| `blueprints/panda_esl_weather.yaml` | Draws current weather and a three day forecast on a PANDA / ETAG Bluetooth e-paper label through the PANDA ESL integration. Icon style is Material Design Icons or OpenMoji pictures. |
| `blueprints/panda_esl_todo.yaml` | Draws the open items of a to-do entity, with due dates, on a PANDA ESL label. |
| `blueprints/panda_esl_calendar.yaml` | Draws the coming events of one or more calendar entities, including Google Calendar, on a PANDA ESL label. |
| `blueprints/panda_esl_agenda.yaml` | Draws the coming events of calendars and the open items of to-do lists together on a PANDA ESL label, with a divider between the two lists. |
| `blueprints/panda_esl_alerts.yaml` | Lists watched entities that are in a problem state, such as open doors and low batteries, on a PANDA ESL label. |
| `blueprints/panda_esl_*.yaml` emoji | Icon style emoji draws OpenMoji PNGs through the `dlimg` element. The panel shows black, white, and red, so red parts stay red, outlines turn black, and yellow is drawn as red. The brown circle and square are drawn as a red and black checkerboard. `tools/panda_dither_png.py` generates those images. The default image URL points at jsDelivr; set the emoji image URL to a local folder to avoid the download. OpenMoji is licensed CC BY-SA 4.0. |
| `examples/panda_esl.md` | Prerequisites, import URLs, layout, colours, and emoji handling for the PANDA ESL blueprints. |
| `examples/voice_reminders_and_tasks.md` | Lists, pipeline setting, and spoken forms for the voice reminders and tasks blueprint. |
| `examples/occupancy_scene_store.yaml` | Template sensor that keeps the saved snapshots across restarts. |
| `examples/occupancy_manual_controls.yaml` | Optional buttons and dropdown for a one-time or lasting occupancy override. |
| `tests/` | pytest suite that runs the blueprint in a real Home Assistant core. |

## Pause automations on service restart

`blueprints/pause_automations_on_service_restart.md` is the blueprint. `examples/mosquitto_broker.md` is the broker sensor this installation watches. `examples/ha_midi_restart.md` is the SSH command that restarts the bridge. The blueprint needs an `input_text` with maximum length 255 before the automation runs.

## Install the PANDA ESL blueprints

1. Install the PANDA ESL integration (`https://github.com/moryoav/ha-panda`) and add the label as a device.
2. In Home Assistant, open Settings > Automations & scenes > Blueprints > Import blueprint. Enter `https://github.com/howels/home-assistant-blueprints/blob/main/blueprints/panda_esl_agenda.yaml`. Use another `panda_esl_*.yaml` file name for the weather, to-do, calendar, or alerts display.
3. Create one automation per label. `examples/panda_esl.md` describes the layout, the colours, and the emoji images.
4. Optional: create an input_text helper with a maximum length of at least 32 and select it as Last sent helper. The blueprint then skips writes of an image that matches the previous write. Force push options override the skip.

## Install LedFX playback

1. In Home Assistant, open Settings > Automations & scenes > Blueprints > Import blueprint. Enter `https://github.com/howels/home-assistant-blueprints/blob/main/blueprints/ledfx_playback.yaml`.
2. Create one automation per room. Set Room name to the same name as that room's occupancy automation. The entities saved are the occupancy automation's list, published in the store.
3. If another automation already plays or pauses the same LedFX player, disable it first. Both would pause LedFX and restore the room.
4. Create an `input_boolean` per room and select it as the session helper. The helper stops a second snapshot if playback returns while LedFX is settling.

## Install Music Assistant play, queue, pause, move and disco

1. In Home Assistant, open Settings > Automations & scenes > Blueprints > Import blueprint. Enter `https://github.com/howels/home-assistant-blueprints/blob/main/blueprints/music_assistant_room_transfer.yaml`.
2. Create one automation from the blueprint. Add one entry to Rooms for each room: spoken names separated by commas, and the default player for that room. Set Fallback player for play requests that name no room. Set Music Assistant integration to the Music Assistant config entry. Every play and queue request then searches Music Assistant first, with the spoken artist and number words as digits, and plays the matching item by its URI. When nothing matches, the reply names the item type and what was said. Leave it empty to play the spoken name without a search. Music Assistant then fails silently when it has no match, and Assist replies "Done".
3. Remove any other Music Assistant voice automation that matches "play artist ...". Two automations matching the same request both run.
4. Use the pipeline setting Prefer handling commands locally, or select the Home Assistant conversation agent. Automation conversation triggers run only in the built-in agent.
5. Say "play underworld in the study", "pause the music in the study", "play Money by Pink Floyd in the kitchen", "queue Money by Pink Floyd in the kitchen", "move the kitchen music to the bathroom", "transfer the music to the bathroom" or "disco in the kitchen". The blueprint description lists the sentences, the item types, and the rules for choosing the source, the output player and the LedFX group.

The blueprint replaces `blueprints/music_assistant_play_in_rooms.yaml`, which is removed. Existing automations that use the old file name stop working. Create the automation again from the combined blueprint.

## Install voice reminders and tasks

1. Create a dedicated reminder calendar that supports `calendar.create_event` (Google Calendar or Local Calendar). Create a task list for tasks and untimed reminders (Google Tasks is suitable). Create a shopping list only if the shopping automation should answer shopping sentences.
2. Create three `input_text` helpers: `reminders_fired` (initial value `[]`), `reminders_cancelled` (empty), and `reminders_pending` (empty). Set each helper's maximum length to 255.
3. Import `https://github.com/howels/home-assistant-blueprints/blob/main/blueprints/voice_reminder_answers.yaml` and create one automation from it. Select `reminders_pending`. Leave that automation off.
4. Import `https://github.com/howels/home-assistant-blueprints/blob/main/blueprints/voice_reminder_controls.yaml` and create one automation from it. Select the reminder calendar and `reminders_fired`. Leave that automation off.
5. Import `https://github.com/howels/home-assistant-blueprints/blob/main/blueprints/voice_reminders_and_tasks.yaml` and create one automation from it. Select the reminder calendar, the task list, the three helpers, the answers automation and the controls automation.
6. Optional: import `https://github.com/howels/home-assistant-blueprints/blob/main/blueprints/voice_shopping_list.yaml` and create one automation from it. Select the shopping list. Those sentences match before the built-in shopping-list intents. Leave that automation off, or do not create it, when the built-in intents should keep the phrases.
7. Use the pipeline setting Prefer handling commands locally, or select the Home Assistant conversation agent. Automation conversation triggers run only in the built-in agent.
8. Optional: add notify actions and Assist satellites that should speak a reminder when it fires.
9. Say "remind me to call Mom at noon tomorrow". `examples/voice_reminders_and_tasks.md` lists the other spoken forms. Untimed reminders such as "remind me to call Mom" go to the task list without asking for a time.

## Install room_occupancy

1. In Home Assistant, open Settings > Automations & scenes > Blueprints > Import blueprint. Enter `https://github.com/howels/home-assistant-blueprints/blob/main/blueprints/room_occupancy.yaml`.
2. Add the item in `examples/occupancy_scene_store.yaml` to the `template:` list in `configuration.yaml`. Check the configuration, then reload template entities.
3. Create one automation per room from the blueprint. The blueprint description explains each input and the sequence it runs.
4. Optional. For each room, create two `input_button` helpers and one `input_select` whose options are Automatic, Occupied and Vacant. Select them under Manual control. `examples/occupancy_manual_controls.yaml` shows the helpers. Put the helpers on that room's dashboard. The buttons apply occupancy once. The select holds until it is set back to Automatic.

Without the store sensor the blueprint still works, but it forgets the saved lighting at restart and every entry restores the lights. An existing store must keep `manual_at` on each room. Reload template entities after that change, or the next write forgets a one-time mark-occupied press and the 10-minute check can vacate the room early.

## Tests

The suite needs Python 3.14 and the Home Assistant core package. From the repository root:

```
uv venv /tmp/hav --python 3.14
uv pip install --python /tmp/hav/bin/python homeassistant pytest-homeassistant-custom-component
cd tests && PYTHONDONTWRITEBYTECODE=1 /tmp/hav/bin/python -m pytest -q -p no:cacheprovider
```

`tests/harness.py` copies the blueprint and the store sensor into a test instance, with fake lights and frozen time.
