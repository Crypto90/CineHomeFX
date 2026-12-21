<h1 align="center"><img src="docs/banner.svg" alt="CineHomeFX: 4D home cinema. Wind, light, heat, water and mist, synced to your film." width="100%"></h1>

Film in, effect file out. The file describes **what should be felt, and when** (wind from the front, a flash, mist,
a splash of water), not which device switches. A room profile translates that to the devices you have, from one smart
plug to a fully equipped room.

```
film.mp4 ──► measure ──► AI direction ──► film.fx.json ──► room profile ──► switching plan per device
             picture,     optional         same for          one per          with lead time
             sound                         everyone          home
```

> The preview interface and the terminal messages are still in German. This README and the file format are in English.

## Getting started

Needs Python 3.10+, numpy and ffmpeg.

```bash
git clone https://github.com/Crypto90/CineHomeFX.git && cd CineHomeFX
python3 -m cinehomefx preview demo/demo.mp4    # preview of the test scene: http://localhost:8765
python3 -m cinehomefx analyze demo/demo.mp4    # measure the effect file again
```

The test scene (90 s) is included. `python3 demo/make_demo.py` builds it again.

### With AI direction

Measuring finds bangs, flashes, movement and things rushing past. What a scene *means* (rain, cold, the smell of smoke,
film music instead of thunder) is decided by an AI that looks at six stills per scene.

- **Through the API:** `python3 -m cinehomefx analyze film.mkv --ai`. Needs `pip install anthropic` and a Claude Console
  account (separate from claude.ai, billed per use). Sign in with `ant auth login` from Anthropic's CLI or set
  `ANTHROPIC_API_KEY`. A rough estimate is 3 to 6 $ for a two-hour film; this has not been measured. The stills are sent
  to Anthropic. If you use Claude Code and it warns that its own sign-in is about to expire, run `/login` there first,
  otherwise it may switch to the Console account and bill through that.
- **Without the API:** `python3 -m cinehomefx scenes film.mkv` puts the stills and questions into `film.scenes/`. Put the
  answer next to them as `answer.json`, then run `python3 -m cinehomefx analyze film.mkv --answer`.

## Rooms and devices

Room profiles live in `rooms/`, one file per room. Two examples are included: `einstieg` (a starter room) and
`vollausbau` (everything installed). Your own rooms stay on your computer; Git leaves them out. Without `--room`,
`follow` uses the room `mein-kino`.

The editor in the preview covers the essentials:

- Room size, name and seats: add seats, remove them, drag them with the mouse.
- Add devices, move them, switch them off. The connection is picked from a list and the target field makes
  suggestions: the fitting entities from Home Assistant, or the Govee devices found on the home network.
- Strength per effect, from off to 150 %. Effects that are switched off do not count as a gap and are not replaced.
- "Als neuen Raum speichern" (save as new room) makes a copy and never overwrites an existing room.

Only in the file: properties of a single device (`spin_up`, `max_on` ...), limits (`limits`) and conditions (`leave_when`).

New hardware is one entry in `cinehomefx/catalog.json`:

```json
"fan_plug": {"label": "Ventilator an Smart Plug", "control": "onoff", "spin_up": 2.0, "spin_down": 3.0, "provides": {"wind": 0.8}}
```

| Rule | What it does |
|---|---|
| Direction | Wind from the left is blown by the fan on the left. Things rushing past travel through the room. |
| Inertia | Devices start early so the effect arrives on time. Devices that are too slow skip short effects. |
| On/off | Smart plugs stay off for a gentle breeze instead of running at full power. |
| Stand-ins | If a device is missing, the next best one steps in (heat becomes orange light). |

## Following along: switching effects for a running film

For films from streaming apps or your own server, all you need is the finished effect file. The program asks the player
what is running and where it is, and switches the devices: play, pause, skipping, and picking up in the middle.
It is not tied to any one system. Player and devices are named in one file, `setup.json`:

```json
{
  "player": {"type": "android", "host": "192.168.1.50"},
  "connections": {
    "hyperion": {"type": "hyperion", "url": "http://192.168.1.60:8090"},
    "ha": {"type": "homeassistant", "url": "http://homeassistant.local:8123", "secret_env": "HA_TOKEN"}
  }
}
```

Each device in the room profile says how it is reached: `"via": "shelly", "target": "192.168.1.40"` directly, or
`"via": "ha", "target": "light.sofa"` through a named connection. Passwords and keys never sit in these files, only the
name of an environment variable (`secret_env`) or of a protected file (`secret_file`).
Git leaves your own `setup.json` out; the template is `setup.example.json`.

```bash
python3 -m cinehomefx drivers                    # all players, connections and device types
python3 -m cinehomefx probe                      # what does the player report right now?
cp film.fx.json library/                         # the database is a folder
python3 -m cinehomefx follow --title "Sintel"    # dry run, only shows what it would do
python3 -m cinehomefx follow --title "Sintel" --live
```

### Players

| Player | Position | Title | Tested with |
|---|---|---|---|
| `android`: Android TV, Fire TV, Nvidia Shield (Netflix, YouTube, Disney+ ...) | exact | depends on the app | **a real Nvidia Shield 2017**, see below |
| `kodi` | exact | yes | a stand-in |
| `mpv` | exact | file name | a stand-in |
| `vlc` | about ±0.4 s | file name | **a real VLC 3.0.20** |
| `jellyfin`, `plex` | coarse, about ±1.5 s | yes | a stand-in |

Measured on an Nvidia Shield 2017 (Android 11), directly over ADB:

| App | Title | Position | Pause and skipping |
|---|---|---|---|
| SmartTube (YouTube) | video title and channel | exact, even minutes after the app's last report | not checked |
| Netflix | none, give it with `--title` | exact, every report consistent | both detected, the position follows |
| Plex | episode and series separately | every third report is 0.8 s off; smoothed to 0.15 s after about 20 s | both detected |

Disney+, Prime Video and other apps have not been checked on real devices yet.

With a coarse position, flashes and impacts are left out, because a flash at the wrong moment is worse than none. Wind,
mist and heat still run.

**Android directly:** enable the developer options on the device, switch on network debugging there, and install `adb`
on the computer (Android Platform Tools). On first access the television asks once for permission.
**Android through Home Assistant:** `"player": {"type": "android", "via": "ha", "device": "media_player.shield"}`. This
needs the "Android Debug Bridge" integration there.

### Devices

Home Assistant, Shelly (all generations, switches and dimmers), Tasmota (HTTP and MQTT), Zigbee2MQTT, plain MQTT, WLED,
Hyperion, Philips Hue, Govee (local), ESPHome, openHAB, and free-form addresses for ioBroker, Node-RED or your own
scripts. All of them are listed in `cinehomefx/drivers.json`. A new connection is one entry there:

```json
"shelly": {"transport": "http", "on": ["GET", "http://{host}/rpc/Switch.Set?id={channel}&on=true"], "off": ["GET", "http://{host}/rpc/Switch.Set?id={channel}&on=false"]}
```

The commands follow the official interface descriptions and are tested against stand-in devices, **not yet against a
single real device**. For Hyperion (the path `/json-rpc`), Hue (the header `hue-application-key`, from the community
specification) and Jellyfin (the form of the key), one detail each comes from memory instead of from the source.

**Lights that follow the TV picture:** an Ambilight shows every flash and every fire anyway, because both are in the
picture. The app never switches such lights. For lamps that only follow the picture some of the time, the condition
goes into the room profile: `"leave_when": {"via": "ha", "entity": "switch.lampen_tv_sync", "is": "on"}`. It is checked
when the film starts and after every pause. Light effects then only go to lamps outside the sync. For now this state is
only read from Home Assistant.

**Careful with Hyperion through Home Assistant:** sending a brightness to a Hyperion light there changes Hyperion's
permanent brightness. That is why an Ambilight gets no commands from the app.

**Govee:** `python3 -m cinehomefx find` lists every Govee device that answers locally, with a ready-made line for the
room profile. Locally you get on/off, brightness and colour. A light that was on before the film gets its setting back
afterwards. On the H1310 ceiling fan only the light is reachable this way; the motor needs Home Assistant (Matter) or
Govee's cloud. On a real home network only the search and the status query have been checked; nothing has been switched.

- Similar titles ("Sintel Trailer") never start by themselves, they are only suggested.
- A different cut or speed: `timing` in the effect file, see [FORMAT.md](docs/FORMAT.md).
- If the player does not answer for 7 s, everything goes off.
- Hue through the bridge only takes a few commands per second. For fast flashes, Hyperion or WLED is the better choice.

## Safety

- At most 3 flashes per second (epilepsy); flashes can be switched off entirely in the room profile (`"flash": false`).
- Mist time per film is limited (`mist_seconds`). Heaters run for 45 s at a stretch at most.
- Heaters, infrared lamps, fog machines and water spray nozzles are only switched by `follow` through connections with
  an off-timer **inside the device** (Shelly). The device then switches itself off even if the program crashes or the
  Wi-Fi drops. Through every other connection they stay off.
- Never leave heaters unattended, and only use sockets rated for them.

## Status

Done: analysis, file format, room planning, preview with room editor, following along with six players and 17 connections.
Run for real so far: VLC and an Nvidia Shield with SmartTube, Netflix and Plex as players. Not a single device has been
switched yet. The start-up times in the catalogue are estimates and need to be measured. The API route is only tested
against a stand-in client.

First real film: "Sintel" (Blender Foundation, CC BY, 14:48 min, 5.1 sound). The thresholds were tuned on it:

- Without AI, bass only counts if it is also on the effects channel (LFE). Otherwise film music turns into rumble.
- Fire is recognised by sudden growth and flicker, not by colour alone (sunsets).
- Calm camera moves, and movement in a quiet scene, need the AI's confirmation.

Whether these values suit other films is open. Stereo sound has no effects channel, so rumble is less certain there.

Tests: `python3 -m unittest discover tests`. Format: [docs/FORMAT.md](docs/FORMAT.md)

## Credits

The included effect file `library/sintel.fx.json` describes the film "Sintel",
© Blender Foundation, [durian.blender.org](https://durian.blender.org), licensed CC BY 3.0. The film itself is not included.
