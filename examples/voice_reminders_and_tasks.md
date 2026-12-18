# Voice reminders and tasks

`blueprints/voice_reminders_and_tasks.yaml` takes reminders and tasks from the Home Assistant conversation agent. The sentences follow the non-LLM Google Assistant. No language model is used.

Follow-up title cancel sentences live in `blueprints/voice_reminder_answers.yaml`. Snooze and dismiss live in `blueprints/voice_reminder_controls.yaml`. Shopping sentences live in `blueprints/voice_shopping_list.yaml`.

## Prerequisites

1. Create a dedicated reminder calendar before the automations. A Google Calendar or Local Calendar that supports `calendar.create_event` is suitable. Prefer a calendar used only for these reminders.
2. Create a task list for tasks and for untimed reminders. Google Tasks is suitable. Untimed reminders are marked `kind=reminder` in the description when the list supports descriptions.
3. Create three `input_text` helpers: `reminders_fired` (initial `[]`), `reminders_cancelled` (empty), and `reminders_pending` (empty). Set each helper's maximum length to 255 (Home Assistant's state ceiling).
4. Create the answers automation and leave it off. The reminders automation turns it on while a reminder is waiting for a title. While it is off, "never mind" is not matched by these automations.
5. Create the controls automation and leave it off. The reminders automation turns it on while a reminder has fired. While it is off, "snooze" and "dismiss" are not matched by these automations.
6. Create the shopping automation only when those sentences should write the selected shopping list. The sentences match before the built-in shopping-list intents. Leave the automation off, or do not create it, when the built-in intents should keep the phrases.
7. Use the pipeline setting Prefer handling commands locally, or select the Home Assistant conversation agent. Automation conversation triggers run only in the built-in agent.

## Storage

| Role | Stores | Used by |
|----|----|----|
| Reminder calendar | Timed reminder events | Create, query, cancel, fire, snooze, dismiss |
| Task list | Tasks, and untimed reminders marked `kind=reminder` | Create, query, complete, delete, untimed reminders |
| `reminders_fired` | JSON list of reminders that have fired | Fire, snooze, dismiss |
| `reminders_cancelled` | Soft-cancelled `summary|||start` fingerprints joined with `;;` | Cancel, snooze, dismiss, fire filter |
| `reminders_pending` | `pending=title\|when\|asked\|repeat` while waiting for a title | Create without a title, answers cancel |

Home Assistant has no `calendar.delete_event` action. Cancel and snooze soft-cancel the old start in the cancelled helper and, for snooze or repeating dismiss, create a new calendar event. Soft-cancelled events may remain visible on the calendar.

## Spoken forms

- "remind me to call Mom at noon tomorrow"
- "remind me in 20 minutes to check the oven"
- "set a reminder for eleven fifty three to do a little dance"
- "set a reminder for Friday at 9 to call Mom"
- "remind me to take the bins out every Wednesday at 8 pm"
- "what are my reminders"
- "delete my reminder to empty the dishwasher"
- "add a task to buy milk"
- "mark buy milk as done"
- "add eggs and bread to my shopping list"

"Remind me to call Mom" with no date or time is stored on the task list. The automation does not ask for a time. "Set a reminder for Friday at 9" keeps that time. The next sentence must be "remind me to", then the title. "Never mind" cancels a waiting title. Those cancel sentences match only while a reminder is waiting. "At home" does not match. A waiting title is removed after five minutes.

A place reminder, such as "when I get home", is refused. "Remind me to work at home tomorrow" is a timed reminder.

A clock time with no am or pm is read as 24-hour time, so 11:32 is 11:32 and 17:05 is 17:05. Spoken clocks such as eleven fifty three are accepted.

## Firing

When a calendar event on the reminder calendar starts, the reminder is announced. A once-a-minute scan also announces due events the calendar start listener has not queued yet, so short delays still fire. The announcement is a persistent notification, optional notify actions, and speech on the selected Assist satellites. "Snooze" creates a new calendar event ten minutes ahead. "Dismiss" clears the fired state. A repeating reminder creates the next calendar event on dismiss. Snooze and dismiss match only while a reminder has fired.
