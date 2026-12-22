<h1 align="center"><img src="docs/banner.svg" alt="CineHomeFX: 4D home cinema. Wind, light, heat, water and mist, synced to your film." width="100%"></h1>

Film in, effect file out. The file describes **what should be felt, and when** (wind from the front, a flash, mist,
a splash of water), not which device switches. A room profile translates that to the devices you have, from one smart
plug to a fully equipped room.

```
film.mp4 ──► measure ──► AI direction ──► film.fx.json ──► room profile ──► switching plan per device
             picture,     optional         same for          one per          with lead time
             sound                         everyone          home
```

<p align="center"><img src="docs/program.jpg" alt="The program: film, timeline with a chosen effect and the room from above during an explosion" width="100%"></p>

## Getting started

Everything happens in one program. No terminal is needed to use it, only once to set it up:

1. Install [Python](https://www.python.org/downloads/) 3.10 or newer, the Python package `numpy`, and
   [ffmpeg](https://ffmpeg.org/download.html). To follow an Android TV, Fire TV or Nvidia Shield, also `adb`
   ([Android Platform Tools](https://developer.android.com/tools/releases/platform-tools)).
2. Download this project ("Code", then "Download ZIP") and unpack it.
3. Double-click to open it:
   - **Windows and Linux:** `CineHomeFX.pyw` (if Linux opens it in an editor instead: `python3 CineHomeFX.pyw`)
   - **Mac:** `CineHomeFX.app`. It has to be built once with `python3 app/build_macos.py` (needs Apple's command line
     tools, takes a few minutes the first time).

Ready-made downloads that bring Python and ffmpeg along do not exist yet.

| Area | What it is for |
|---|---|
| **Watch** | Shows what the player is running and starts the effects. *Rehearsal* only shows what would happen, *Live* switches the devices. Effects can be moved earlier or later while the film runs. |
| **Films** | Add a film and get its effect file: a shared one if somebody has analysed the film already, otherwise a new one, with or without AI direction. |
| **Room** | Room, seats and devices from above, next to the film and its timeline. Effects and devices can be moved and changed here. Changes are saved by themselves and can be undone. |
| **Setup** | Finds players, hubs and lights on the home network. Player, hubs and the AI service are chosen and tested here. |

The program runs on your computer and answers only to it. In a copy of the project your data stays in that folder;
if the Mac app is moved elsewhere, it goes to `~/Library/Application Support/CineHomeFX`.

## AI direction

Measuring finds bangs, flashes, movement and things rushing past. What a scene *means* (rain, cold, the smell of smoke,
film music instead of thunder) is decided by an AI that looks at six stills per scene. This step is optional, and any
model that can look at pictures will do. Choose one in the setup; "Test with one scene" shows whether it works.

| Service | Runs | Needs |
|---|---|---|
| Claude (Anthropic) | online | API key, or a sign-in with `ant auth login`; Anthropic's library, installed with one click |
| OpenAI, Google Gemini, Mistral, OpenRouter | online | API key |
| Ollama, LM Studio | on your computer | a downloaded model with vision |
| Any other OpenAI-compatible server (llama.cpp, vLLM, LocalAI ...) | wherever its address points | its address, sometimes a key |

- Online services are billed by the service, and the stills of the film are sent there. A rough estimate for Claude is
  3 to 6 $ for a two-hour film; this has not been measured. Local models cost nothing and no picture leaves the computer.
- Local models can take hours for a whole film. Stopping is fine: the next start goes on where it stopped.
- How good the direction gets depends on the model. If one judges badly, "Measure again without AI" brings the measured effects back.
- If you use Claude Code and sign in with `ant auth login`: should Claude Code warn that its own sign-in is about to
  expire, run `/login` there first, otherwise it may switch to the Console account and bill through that.
- **With any other AI, or by hand:** "Pictures for another AI" (under "More" in the films) puts pictures and questions into
  a folder. Put the answer next to them as `answer.json`, then choose "Use answer.json".

A new service that speaks the OpenAI dialect is one entry in `cinehomefx/ai_providers.json`.

## Changing effects by hand

In the timeline of the room area, view "Effects":

- **Move:** drag the bar. Drag one of its ends to make it longer or shorter. A shorter time span makes this more precise.
- **Stronger or weaker, another direction, colour or kind:** click the bar; the fields appear under the timeline.
- **New:** "Add an effect" puts one at the current position of the film. "Duplicate" repeats the chosen one.
- **Delete:** the button or the Delete key.
- **Keys:** the arrow keys move the chosen effect by 0.1 s, with Shift by 1 s; + and − change its strength.

Everything can be undone. The included example stays as it is; changing it makes a copy. A new analysis replaces the effects,
but the version before is kept: "More" at the film, then "Go back to the version before". The limits under
[Safety](#safety) apply to effects made by hand as well.

## Sharing effect files

A film only has to be analysed once. Finished effect files are collected in [`shared/`](shared/), and the program
looks there first when a film is added. If there is something for it, nothing is measured and no AI is asked.

- **Using them:** add a film as usual, or look through the collection under "Films". If the length of your film differs, the
  program says so, because it is probably another cut.
- **Adding yours:** "Share" at a film shows what becomes public, copies the file and opens the right page on GitHub, where you
  propose it with your own account. The program itself sends nothing. For friends, the file alone is enough.
- **Privacy:** the program downloads the whole list and searches it on your computer. GitHub only sees which file is then
  fetched. Looking there first can be switched off.
- **Safety:** files from others are rebuilt from the known parts, everything else is dropped, and the limits for flashes, heat
  and mist are applied on your computer, whatever the file says.

Proposals are checked automatically. After they are accepted, GitHub updates the list by itself. The files are free for
noncommercial use, see [License](#license).

## Rooms and devices

Room profiles live in `rooms/`, one file per room. Two examples are included: `starter` (one smart plug, one lamp) and
`full-setup` (everything installed). They stay as they are; changing one makes your own copy. Your own rooms stay on your
computer; Git leaves them out.

- Room size, name and seats: add seats, remove them, drag them with the mouse.
- Add devices, move them, switch them off. The connection is picked from a list and the target field makes
  suggestions: the fitting entities from Home Assistant, the lamps of a Hue bridge, or devices found on the home network.
- "Switch on for a moment" shows whether it is the right device.
- Strength per effect, from off to 150 %. Effects that are switched off do not count as a gap and are not replaced.

Only in the file: properties of a single device (`spin_up`, `max_on` ...), limits (`limits`) and conditions (`leave_when`).

New hardware is one entry in `cinehomefx/catalog.json`:

```json
"fan_plug": {"label": "Fan on a smart plug", "control": "onoff", "spin_up": 2.0, "spin_down": 3.0, "provides": {"wind": 0.8}}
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
It is not tied to any one system: players and devices are reached directly or through a hub, whichever you have.

If the title is recognised, the effects start by themselves. If an app does not reveal it (Netflix), choose the film by
hand. If a player uses a different title, one click remembers that it always means this film.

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
| Netflix | none, choose the film by hand | exact, every report consistent | both detected, the position follows |
| Plex | episode and series separately | every third report is 0.8 s off; smoothed to 0.15 s after about 20 s | both detected |

Disney+, Prime Video and other apps have not been checked on real devices yet.

With a coarse position, flashes and impacts are left out, because a flash at the wrong moment is worse than none. Wind,
mist and heat still run.

**Android directly:** enable the developer options on the device and switch on network debugging there. On first access
the television asks once for permission.
**Android through Home Assistant:** needs the "Android Debug Bridge" integration there.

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
goes into the room profile: `"leave_when": {"via": "ha", "entity": "switch.lamps_tv_sync", "is": "on"}`. It is checked
when the film starts and after every pause. Light effects then only go to lamps outside the sync. For now this state is
only read from Home Assistant.

**Careful with Hyperion through Home Assistant:** sending a brightness to a Hyperion light there changes Hyperion's
permanent brightness. That is why an Ambilight gets no commands from the app.

**Govee:** the search in the setup lists every Govee light that answers locally. Locally you get on/off, brightness and colour. A light that was on before the film gets its setting back
afterwards. On the H1310 ceiling fan only the light is reachable this way; the motor needs Home Assistant (Matter) or
Govee's cloud. On a real home network only the search and the status query have been checked; nothing has been switched.

**Home Assistant:** lights, fans and switches that were on before the film get their setting back afterwards.

- Similar titles ("Sintel Trailer") never start by themselves, they are only suggested.
- A different cut or speed: `timing` in the effect file, see [FORMAT.md](docs/FORMAT.md).
- If the player does not answer for 7 s, everything goes off.
- Hue through the bridge only takes a few commands per second. For fast flashes, Hyperion or WLED is the better choice.

## Safety

- The program starts as a rehearsal. *Live* asks first and lists the devices it will switch.
- When the window is closed, or crashes, everything is switched off or set back.
- At most 3 flashes per second (epilepsy); flashes can be switched off entirely in the room profile (`"flash": false`).
- Mist time per film is limited (`mist_seconds`). Heaters run for 45 s at a stretch at most.
- Heaters, infrared lamps, fog machines and water spray nozzles are only switched through connections with
  an off-timer **inside the device** (Shelly). The device then switches itself off even if the program crashes or the
  Wi-Fi drops. Through every other connection they stay off.
- Passwords and keys are kept in files of their own that only you can read, never in the settings or in Git.
- Never leave heaters unattended, and only use sockets rated for them.

## Without the window

The terminal is optional; it does the same things.

```bash
python3 -m cinehomefx                            # open the program
python3 -m cinehomefx analyze film.mkv --ai      # measure a film, with the AI chosen in the setup (or --ai ollama ...)
python3 -m cinehomefx preview film.mkv           # look at it
python3 -m cinehomefx drivers                    # all players, connections, AI services and device types
python3 -m cinehomefx find                       # what is on the home network?
python3 -m cinehomefx probe                      # what does the player report right now?
python3 -m cinehomefx follow --title "Sintel"    # rehearsal, only shows what it would do; effects from library/
python3 -m cinehomefx follow --title "Sintel" --library shared --live     # effects from shared/, really switches
python3 -m cinehomefx.collection shared          # check the shared effect files and write their list
```

The settings are in `setup.json`. `setup.example.json` shows what goes in there.

## Status

Done: the program, analysis, file format, room planning, changing effects by hand, the shared collection, AI direction with
eight kinds of service, following along with six players and 17 connections.
Run for real so far: the Mac app, and as players VLC and an Nvidia Shield with SmartTube, Netflix and Plex.
**Not yet:** no real device has been switched, no AI service has been asked through the program (all are tested against
stand-ins), nobody has proposed an effect file from another GitHub account, and the program has not been opened on Windows or Linux. The start-up times in the catalogue are estimates
and need to be measured.

First real film: "Sintel" (Blender Foundation, CC BY, 14:48 min, 5.1 sound). The thresholds were tuned on it:

- Without AI, bass only counts if it is also on the effects channel (LFE). Otherwise film music turns into rumble.
- Fire is recognised by sudden growth and flicker, not by colour alone (sunsets).
- Calm camera moves, and movement in a quiet scene, need the AI's confirmation.

Whether these values suit other films is open. Stereo sound has no effects channel, so rumble is less certain there.

Tests: `python3 -m unittest discover tests`. Format: [docs/FORMAT.md](docs/FORMAT.md)

## License

CineHomeFX is free for private use, but it is not free for companies.

| | Private use, hobby, schools, charities, public institutions | Companies and other commercial use |
|---|---|---|
| **Program** | free, also to change and pass on, under the [PolyForm Noncommercial License 1.0.0](LICENSE.md) | needs a commercial licence |
| **Effect files in `shared/`** | free, also to change and pass on, under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) | needs a commercial licence |

Commercial use is, for example, selling devices or installations with CineHomeFX, or using it in a cinema that charges
admission. For a commercial licence, contact [Crypto90](https://github.com/Crypto90) on GitHub.

Whoever passes the program on includes [LICENSE.md](LICENSE.md) and [NOTICE](NOTICE). The table is only a summary; the
licence texts apply. Because commercial use is restricted, this is "source-available" and not "open source" in the strict
sense. Contributions are welcome under the terms in [CONTRIBUTING.md](CONTRIBUTING.md).

## Credits

The effect file `shared/sintel.fx.json` describes the film "Sintel",
© Blender Foundation, [durian.blender.org](https://durian.blender.org), licensed CC BY 3.0. The film itself is not included.
