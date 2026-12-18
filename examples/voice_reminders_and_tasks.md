# Voice reminders and tasks

`blueprints/voice_reminders_and_tasks.yaml` takes reminders and tasks from the Home Assistant conversation agent. The sentences follow the non-LLM Google Assistant. No language model is used.

Follow-up time sentences live in `blueprints/voice_reminder_answers.yaml`. Snooze and dismiss live in `blueprints/voice_reminder_controls.yaml`. Shopping sentences live in `blueprints/voice_shopping_list.yaml`.

## Prerequisites

1. Create the lists before the automations. Local to-do can store a due date and time, and a description. A reminder needs both. Google Tasks stores a due date only, so a timed reminder is refused on a Google Tasks list.
2. One Local to-do list can be both the reminder list and the task list.
3. Create the answers automation and leave it off. The reminders automation turns it on while a reminder is waiting for a time or a title. While it is off, "tomorrow" and "5 pm" are not matched by these automations.
4. Create the controls automation and leave it off. The reminders automation turns it on while a reminder has fired. While it is off, "snooze" and "dismiss" are not matched by these automations.
5. Create the shopping automation only when those sentences should write the selected shopping list. The sentences match before the built-in shopping-list intents. Leave the automation off, or do not create it, when the built-in intents should keep the phrases.
6. Use the pipeline setting Prefer handling commands locally, or select the Home Assistant conversation agent. Automation conversation triggers run only in the built-in agent.

## Lists

| Role | Stores | Used by |
|----|----|----|
| Reminder list | Item, due time, and description | Create, query, cancel, follow-up time, fire, snooze, dismiss |
| Task list | Item, and a due time when the list supports one | Create, query, complete, delete |
| Shopping list | Item | Add, query, remove |

The description field on the reminder list holds the waiting, fired and repeat markers. Local to-do supports that field.

## Spoken forms

- "remind me to call Mom at noon tomorrow"
- "remind me in 20 minutes to check the oven"
- "set a reminder for Friday at 9 to call Mom"
- "remind me to take the bins out every Wednesday at 8 pm"
- "what are my reminders"
- "delete my reminder to empty the dishwasher"
- "add a task to buy milk"
- "mark buy milk as done"
- "add eggs and bread to my shopping list"

"Remind me to call Mom" with no time asks for the time. The next utterance, such as "tomorrow at noon" or "5 pm", sets it. "Set a reminder for Friday at 9" keeps that time. The next sentence must be "remind me to", then the title. Those time sentences match only while a reminder is waiting. "At home" does not match. A waiting reminder is removed after five minutes. "Never mind" cancels a waiting reminder.

On an Assist satellite that can ask a question, the same run listens for the missing title or time. On a phone, Assist stops after the question. Speak the time as a new command.

A place reminder, such as "when I get home", is refused. "Remind me to work at home tomorrow" is a timed reminder.

## Firing

Once a minute, and when Home Assistant starts, a due reminder creates a persistent notification. Optional notify actions run, and selected Assist satellites speak the reminder. A one-shot reminder stays on the list until "dismiss" or "that's done". "Snooze" moves a fired reminder ten minutes ahead. A repeating reminder stays marked fired until "dismiss" or "snooze". Dismiss then moves it to the next due time. Snooze and dismiss match only while a reminder has fired.
