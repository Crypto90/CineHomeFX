# Effect file `.fx.json`, version cinehomefx/0.1

Sits next to the film like a subtitle file. One effect per line, editable by hand. Contains no film material.

```json
{"id": "e0029", "t": 82.13, "dur": 1.4, "effect": "wind", "level": 0.69, "from": "left", "to": "right", "why": "Something rushes past"}
```

| Field | Meaning |
|---|---|
| `t`, `dur` | Start and duration in seconds, as it should be **felt**. The lead time of devices does not belong here. |
| `effect` | see below |
| `level` | 0 to 1. Background 0.2 to 0.5; 0.8 and above only for climaxes. |
| `from`, `to` | Direction as seen by the audience: `front`, `left`, `right`, `back`, `above`, or degrees (0 = screen, 90 = right). Missing = from everywhere. `to` makes the effect travel. |
| `color` | `#rrggbb` for `flash` and `glow` |
| `why`, `src`, `conf` | Reason, origin (`signal`, `ai`, `director`, `hand`), confidence. Irrelevant for playback. |
| `id` | Any name that occurs only once in the file: letters, digits, `-` and `_`, at most 20. Missing ones are filled in. |

**Effects:** `wind`, `hit` (impact), `rumble`, `flash`, `glow` (light mood), `dark`, `mist`, `spray` (splash of water),
`warmth`, `cool`, `scent`, `tilt`. `clear` (clearing the air) is added by the room planning itself.

## Titles and versions (optional, in the head of the file)

```json
"title": "Geheimnisse", "series": "Dark", "aka": ["Secrets"],
"timing": {"com.netflix.ninja": [[0, 4.2]], "com.disney.disneyplus": [[0, 0], [5400, 5184]]}
```

- `aka`: further names, including exact YouTube titles. With `series`, only series plus episode counts as a match.
- `timing`: per app, pairs of a second in this file and the matching second in the app. One pair shifts (here a 4.2 s
  intro), several pairs even out different cuts or speeds.

Also in the head: `duration` in seconds, `scenes` with `t`, `end` and `setting` (one short description per scene, from the
AI direction), and `edited: true` as soon as somebody has changed effects by hand.

## Shared files

`shared/` in this project holds one file per film and cut, named with small letters, digits and hyphens, for example
`night-harbour.fx.json`. Files from others are not copied but rebuilt: unknown fields are dropped, texts are shortened,
and a file with a broken effect, or one after the end of the film, is refused. `python3 -m cinehomefx.collection shared
--check` runs the same test. `index.json` is the list the program downloads:

```json
{"file": "sintel.fx.json", "title": "Sintel", "aka": ["Sintel - Open Movie by Blender Foundation"], "duration": 888.03, "effects": 95, "directed": true, "edited": false}
```

**Still open:** a soundtrack fingerprint, so that one file fits different cuts and sources, and kinds of scent.
