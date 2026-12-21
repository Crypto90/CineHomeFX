# Effect file `.fx.json`, version cinehomefx/0.1

Sits next to the film like a subtitle file. One effect per line, editable by hand. Contains no film material.

```json
{"id": "e0029", "t": 82.13, "dur": 1.4, "effect": "wind", "level": 0.69, "from": "left", "to": "right", "why": "Etwas rast vorbei"}
```

| Field | Meaning |
|---|---|
| `t`, `dur` | Start and duration in seconds, as it should be **felt**. The lead time of devices does not belong here. |
| `effect` | see below |
| `level` | 0 to 1. Background 0.2 to 0.5; 0.8 and above only for climaxes. |
| `from`, `to` | Direction as seen by the audience: `front`, `left`, `right`, `back`, `above`, or degrees (0 = screen, 90 = right). Missing = from everywhere. `to` makes the effect travel. |
| `color` | `#rrggbb` for `flash` and `glow` |
| `why`, `src`, `conf` | Reason, origin (`signal`, `ai`, `director`), confidence. Irrelevant for playback. The reasons are written in German for now. |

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

**Still open:** a soundtrack fingerprint, so that one file fits different cuts and sources, and kinds of scent.
