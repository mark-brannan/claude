# Time use: the axes and labels a day is sorted into

This is the one place the time-use labels are defined. `lib/time_use.py` holds
the same lists for the loader, and `lib/time_use.test.py` fails when the two
differ. The lists run ahead of the sources: a label stands here before anything
measures it, and a stretch no source covers is `unknown`.

The shape is the time-use survey's (the American Time Use Survey, the UN's
ICATUS): each stretch of a day is described on several axes at once, never by
one label.

## Axes

| Axis | Answers | Overlap within the axis |
| -- | -- | -- |
| `place` | where | none: one place at a time |
| `body` | what the body is doing | none: one state at a time |
| `screen` | which device is in use | one span per device; two devices may overlap |
| `activity` | what the time is spent on | one `primary` at a time; any number of `secondary` on top |
| `company` | with whom | none |

`place` and `body` have one answer at every moment, so the loader writes an
`unknown` span for each gap between the first and the last thing it knows on
that axis. A day's minutes on either then add up to the day.

## A span

One row of `time_use`:

| axis | label | detail | rank | known | start | end | source |
| -- | -- | -- | -- | -- | -- | -- | -- |
| place | home | kitchen |  | measured | 18:00 | 18:40 | place |
| body | standing |  |  | inferred | 18:00 | 18:40 |  |
| activity | cooking |  | primary | told | 18:00 | 18:40 |  |
| activity | listening | audiobook | secondary | inferred | 18:00 | 18:40 |  |
| screen | phone | audiobook |  | measured | 18:00 | 18:40 | screen |

- **detail** narrows the label: the room of a place, the content on a screen,
  the kind of an activity. Empty when there is nothing narrower.
- **rank** is set only on an activity: `primary` or `secondary`. Primary spans
  do not overlap. Eating in front of the television is eating, primary, and
  watching, secondary.
- **known** says how: `measured` by a sensor, `inferred` from other spans or a
  sensor's guess, `told` by the user. Empty on `unknown`.
- **start**, **end** are UTC epoch seconds in the table.

## Labels

An axis takes only these labels, except `place`, which also takes the name of
any Home Assistant zone.

| Axis | Labels |
| -- | -- |
| `place` | home, away, unknown |
| `body` | asleep, lying, sitting, standing, walking, running, cycling, in a vehicle, unknown |
| `screen` | phone, tablet, television, console, computer |
| `activity` | work, claude, eating, cooking, cleaning, laundry, organizing, errands, personal care, caring for others, socializing, reading, listening, watching, gaming, learning, making, sailing, exercise, rest, travel |
| `company` | alone, with others |

- `in a vehicle` covers driving, riding as a passenger and a bus: the phone
  cannot tell them apart.
- `claude` is its own activity, not a kind of work or of leisure.
- `listening` is apart from `reading`: an audiobook is heard while driving,
  cleaning or making.

## Details

| Axis | Details |
| -- | -- |
| `place` (a room of home) | bed, couch, desk, kitchen |
| `screen` (content) | claude, github, browser, chat, email, social, video, audio, audiobook, reading, games, news, shopping, maps, notes, health, system, other |
| `activity` | free: a workout's type, what was listened to |

## Place classes

Each place has one class, so that "time in social places" is a sum and adding a
place is one line.

| Class | Is |
| -- | -- |
| home | where the user lives |
| work | the office |
| social | a place gone to for the company of others |
| errand | shops and services |
| outdoors | parks, trails, the water |
| unknown | `away`, and any zone not yet given a class |

`home` is classed `home`. Every other zone gets its class from a line in
`~/.config/time-use-places`, which is on the machine and in no repo:

```
office = work
boat = outdoors
```

## Derived, never labelled

| Name | Definition |
| -- | -- |
| Sedentary | Awake and sitting, lying or in a vehicle: `body` in those three labels. Sleep is not sedentary. |
| Awake in bed | `place` home with room `bed`, while `body` is not `asleep`. |
| At the office | `place` of class `work`. Working is the activity and also happens at home. |
| Social time | `place` of class `social`, or `company` with others. |

## What each source fills today

| Source | Axis | Label | Detail | Known |
| -- | -- | -- | -- | -- |
| Phone's place | place | home, away or the zone |  | measured |
| Desk radar | place | home | desk | measured |
| Phone's movement | body | walking, running, cycling, in a vehicle |  | measured |
| Sleep, from a tracker | body | asleep |  | measured |
| Sleep, the phone's guess | body | asleep |  | inferred |
| Phone screen on | screen | phone | app category, by quarter hour | measured |
| Computer in use | screen | computer | window category | measured |
| Workouts | activity | exercise, primary | the workout's type | measured |

Nothing yet fills `lying`, `sitting` or `standing`, a room other than the desk,
the tablet, television or console, any activity but exercise, or `company`.
