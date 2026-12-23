# Cuevivo

**Designed by Diego Fantoma**

Show-control cue system for Linux (Ubuntu 22.04 and later), Windows 10/11 and macOS 12+, along the lines of
QLab / Show Cue System. Written in Python with Qt 6 (PySide6); audio uses its own mixer on PortAudio
(PipeWire/ALSA/JACK on Linux, WASAPI/ASIO on Windows, Core Audio on macOS), video uses the FFmpeg backend of
Qt Multimedia.

> ⚠ **Experimental software.** Cuevivo is still under development: do not use it in production (live shows,
> events, installations). It may contain bugs and behave unexpectedly. You use it at your own risk, without any
> warranty. At every start Cuevivo shows this notice (in Italian, English and Slovenian) and waits for you to
> accept it.

> **Formerly CueStage.** The project was renamed *Cuevivo* (GitHub: `fantoma/cuevivo`; the old address redirects
> here). Updating keeps everything: shows (`.cueshow`), settings, user data, plugins and profiles are taken over
> automatically from CueStage, the old `cuestage` command still starts the program, `CUESTAGE_…` environment
> variables still work and OSC programs may keep using `/cuestage/…`. See [Renamed from CueStage](#renamed-from-cuestage).

## Installation

```bash
unzip cuevivo.zip && cd cuevivo
./install.sh          # apt packages + isolated Python environment + menu entry
cuevivo               # or from the applications menu
```

To try it without installing: `sudo apt install ffmpeg libportaudio2 python3-venv`, then
`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && ./run.sh`.

### AppImage (a single file, nothing to install)

`Cuevivo-<version>-x86_64.AppImage` contains everything: Python 3.12, Qt 6, numpy, PortAudio, mido/rtmidi,
ffmpeg/ffprobe and amixer. It works on any x86_64 distribution with glibc 2.34 or later
(Ubuntu/Xubuntu/Kubuntu 22.04+, Linux Mint 21+, Debian 12+, Fedora 35+…) without extra packages.

```bash
chmod +x Cuevivo-1.0.0-x86_64.AppImage
./Cuevivo-1.0.0-x86_64.AppImage [show.cueshow]
./Cuevivo-1.0.0-x86_64.AppImage --self-test     # checks audio, video, MIDI, ffmpeg, interface
```

- Settings, user plugins (`~/.local/share/cuevivo/…`) and shows are the same as the installed version's:
  you can switch from one to the other.
- If the system has no FUSE the AppImage does not mount: start it with `--appimage-extract-and-run`.
- For a menu entry: copy the file to `~/Applications` and use *Gear Lever* or *AppImageLauncher*,
  or let `install.sh` create the entry for the installed version.
- The system's JACK libraries and `amixer`, if present, take precedence over the bundled ones
  (so PipeWire-JACK works as expected).

To rebuild it (on an Ubuntu/Debian x86_64 PC with an Internet connection, no root needed):

```bash
packaging/build_appimage.sh        # -> dist/Cuevivo-<version>-x86_64.AppImage
```

The script downloads into `build/cache` a portable Python (python-build-standalone), the Python libraries
from PyPI, ffmpeg (BtbN, LGPL licence), PortAudio/JACK/amixer/xcb-cursor from the Ubuntu 22.04 packages and
appimagetool; it strips the unused parts of Qt (`packaging/prune_qt.py`: from ~750 to ~210 MB), runs
`--self-test` and creates the AppImage (~160 MB). Versions are changed with the variables `PY_URL`,
`FFMPEG_URL` and `APPIMAGETOOL_URL`.

### Windows and macOS

The packages are downloaded from the *Releases* page of the GitHub repository (see `GITHUB.md` for how to
get them): GitHub Actions builds them and also tests the program on each system.

- **Windows 10/11 (64 bit)**: `Cuevivo-<version>-windows-setup.exe` (installer: Start menu, icon,
  opening of `.cueshow` files, firewall rule for the network) or `…-windows-portable.zip`
  (unzip it and start `Cuevivo.exe`, even from a USB stick). On the first start Windows SmartScreen may say
  “Windows protected your PC”: *More info › Run anyway* (the program is not signed with a commercial
  certificate).
- **macOS 12 or later** (12.3 or later on Apple Silicon): `Cuevivo-<version>-macos-arm64.dmg` for Apple Silicon Macs (M1, M2…),
  `…-macos-x86_64.dmg` for Intel Macs. Open the .dmg and drag Cuevivo to Applications. If it is not
  notarised, on the first start: right-click (or ctrl-click) on Cuevivo › *Open* › *Open*; or
  System Settings › Privacy & Security › *Open Anyway*. When asked for access to the **local network**
  answer *Allow*: without it, mixers, projectors, OSC and secondary instances do not work.

Differences between the systems:

| | Linux | Windows | macOS |
|---|---|---|---|
| Audio | PipeWire / ALSA / JACK | WASAPI (and ASIO if the driver offers it) | Core Audio |
| User data (plugins, profiles, autosaves) | `~/.local/share/cuevivo` | `%APPDATA%\Cuevivo` | `~/Library/Application Support/Cuevivo` |
| Sound card panel (Scarlett, ALSA) | yes | no (use Focusrite Control) | no (use Focusrite Control) |
| Mixers, projectors, OSC, MIDI, web, master/slave | yes | yes | yes |

Shows open on any system: file paths are also saved relative to the show, so copying the show folder is
enough. Master and slave can be on different systems too. Cues that use a Linux ALSA card show up without a
mixer (in red) on Windows/macOS.

Building the packages by hand (on the target system):

```text
Windows:  powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
macOS:    packaging/build_macos.sh
```

The macOS build installs the libraries compiled for **macOS 12** (not for the Mac that builds it: pip would
otherwise pick numpy/scipy for macOS 14 and Qt 6.10+, which needs macOS 13, and the app would close right after
opening on older systems). For the same reason PySide6 stays at 6.9 on macOS (`packaging/macos/constraints.txt`).
After PyInstaller, `packaging/check_macos_min.py` checks every library inside Cuevivo.app and stops the build if one
needs a newer macOS. On Apple Silicon the minimum is **12.3**, because SciPy for arm64 is compiled for macOS 12.3
(its package says 12.0, its libraries require 12.3); on Intel it is 12.0. `MACOS_MIN=13.0 packaging/build_macos.sh`
raises the minimum.

## Interface language

**Languages** menu: Italiano, English, slovenščina. The choice belongs to the computer (not the show)
and applies when Cuevivo is **restarted**. On the first start Cuevivo uses the system language if it is
available, otherwise English. For a quick test: `CUEVIVO_LANG=en ./run.sh`.

The texts are in `cuevivo/lang/<code>.json` (`it`, `en`, `sl`): every Italian text of the program with its
translation. Translations must keep the placeholders `{0}`, `{1}`… (with their format, e.g. `{0:.1f}`), in any
order; an empty text stays in Italian. Languages can be corrected or added without touching the program, by
putting the file in the `lang` folder of the user data (`~/.local/share/cuevivo/lang/` on Linux): it completes
and corrects the program's file.

For developers:
- interface texts are written in Italian inside `tr("…")` (`from .i18n import tr`); variable parts go in
  `tr("Scheda «{0}» con {1} canali", name, n)` instead of f-strings;
- `python3 tools/lang_update.py` adds the new texts (empty, to be translated) to the language files and removes
  the ones that no longer exist; `--check` reports missing texts and mismatched placeholders; `--new de "Deutsch"`
  creates a new language;
- the regression tests check that English and Slovenian are complete and have the same placeholders.

The web interface for phones and tablets and the start-up self-test messages are still in Italian.

## Cue types

| Type | What it does |
|---|---|
| **Audio** | WAV, MP3, FLAC, OGG, AIFF, M4A… IN/OUT, loop (region and number of repetitions, 0 = infinite), volume, automatic fade in/out, volume curve drawn on the waveform |
| **Video** | MP4, MOV, MKV, WebM… same options as audio + layer, opacity, fit, **crop**, **position** and **size** |
| **Image** | PNG, JPG, … duration (0 = until stopped), fade in/out, layer, opacity, crop, position and size; photos taken with the phone upright are shown upright (EXIF orientation), and so are phone videos with a rotation in their metadata |
| **PDF** | Pages of a PDF file on the video output, like a sequence group: the first GO shows the first page, every following GO shows the next one (crossfade between pages, adjustable); after the last page GO goes on to the next cue and the last page stays (until stopped or for the cue's duration), or — with **“Stop the PDF when GO moves on to the next cue”** — the PDF fades out with its fade out as GO starts the next cue. Alt+→ / Alt+← next / previous page, ESC leaves the PDF. In the **Pages** tab every thumbnail has its own **checkbox** with the page number (ticking adds the page, unticking removes it; a hand-written order is kept and a new page goes at the end) or the pages are written as “1-3, 5, 8-” (any order, also repeated; none = all), and a double-click on a thumbnail jumps to that page while the cue is on output. The thumbnails are drawn in a background thread (visible pages first, also after scrolling) and kept in memory, so the tab opens at once even with long PDFs. Crop, size, position, perspective, opacity, fades and presets apply to the whole file, as for an image |
| **Video input** | Live video from a capture card or webcam (UVC) or a network stream (RTSP from IP cameras and encoders, SRT, RTMP…) on every system, with its audio: no timeline, shown until stopped (or for the duration), with crop, position, perspective, masks, groups, presets and lip-sync delay of the audio (see “Live video inputs”) |
| **Clock** | A clock on the video output, in its own area (position and size), with colours for digits / hands and background (also none) and its own font: **digital** or **analogue** clock with the computer's time (pause does not stop them), **countdown** or **stopwatch (timer)** (see “Clock cue”). Like subtitles it can be kept off this instance's screen and shown only on the connected slaves |
| **Change preset** | Takes a running cue to one of its presets (audio: volume, matrix, output volumes, rack and sends; video: crop, offset, size, perspective, opacity) over the chosen transition time. It only applies to that run: the saved cue does not change. The target list also contains the **effect buses** (“Bus: name”) with their presets: numeric values (level, trims, effect parameters) fade, the rest changes at once |
| **Bus control** | Changes an effect bus live: return level, mute, physical input on/off and its trim, and for each effect of the bus on/off and its parameters (only the items marked “change”). Numeric values fade over the transition time with the chosen shape. Each cue drives only the items it changes: two Bus control cues on the same bus that change different items work together, while if a newer cue changes an item that another one is still fading, the newer cue takes it over (also when its target value is the current one). An effect level at −60 dB switches the effect output off. The values stay until another cue changes them, the show is reloaded or “Restore” is pressed in the buses window; the saved bus does not change |
| **Fade** | Takes the volume and/or opacity of another cue to a value, with duration and shape (S, linear, dB). Presets “Fade OUT + stop” and “Fade IN” (starts the target from silence) |
| **Command** | Play (for an audio or video target also **from a marker**: “From marker”), Stop (with fade), Pause, Resume, **Exit loop** (the target finishes the lap in progress and goes on to OUT), Stop all, Move playhead. With a **group** as target (not “All together”), Stop, Pause, Resume and Exit loop can apply to the **whole group** (the group with all its cues, also in a Sequence) or to **only the current cue** of the group, the one playing at that moment (in a Loop or a Playlist the group then moves on) |
| **OSC** | Sends an OSC message (host, port, address, automatically typed arguments) |
| **Video switcher** | Commands to a video switcher (Roland V-8HD, V-1HD via USB-MIDI), run in order: input on program/preset, CUT/AUTO, PinP, DSK, memories, effects, audio |
| **Projector** | Command to a network video projector: power, shutter, input, freeze, lens, lens memory, specific commands (PJLink driver or plugin) |
| **Full screen** | **Open**: the video output window opens full screen on the screen chosen in the Video output menu (with a single screen it stays windowed, so the control window is not covered). **Open and bring to front**: the same, and the output window also goes in front of the windows of other programs open on that screen (presentations, browsers…) without taking the keyboard from the control window (Windows and macOS: in front of every program; Linux: as far as the window manager allows). **Close**: it leaves full screen and **hides** the output window, so no window is left on the projector (with “Leave the output window open (windowed)” it stays open as a window on the same screen); if the output is not visible nothing happens — Close never opens it. The “Full screen” setting does not change; old “Close full screen” cues are converted automatically |
| **Wait** | Timed pause, useful in chains |
| **Memo** | Note for the operator: only for show; GO skips it (the playhead never stops on a Memo) |
| **Link** | Repeats another cue (the *original*) at another point of the cue list or in a PANEL/GRID, exactly as it is: type, file, times, trigger, pre-wait, volumes, matrix, presets, effects… all come from the original, so changing the original changes all its links. The only setting is the original (Link tab, with “Go to the original”): it cannot be a group or another link. A link has its own playback, so it can play even together with the original; MIDI, OSC, hotkey and event triggers stay with the original only. Create it with **Cue › Create link to the selected cue** (Ctrl+L), the list's right-click menu or “New cue › Link” (it points at the selected cue), then move it where needed. Deleting an original that has links asks whether to delete the links too or to point them at another cue. The original's Base tab shows how many links it has |

### Find and edit (batch changes, enable / disable)

**Cue › Find and edit…** (Ctrl+Shift+F) searches the whole show (all PANELs and GRIDs of the active version) by
text (number, name, notes, file name, text), **type**, **list** and **state** (enabled / disabled). The found cues
are listed ticked (double-click shows one in its list); untick the ones to leave out. To the ticked cues you can
apply: **level ±dB** (audio and video), **fade in / fade out** (audio, video, images, PDF; for a video with linked
fades also the picture fades), **delay (pre-wait)**, **layer** (visual cues), **Enable** and **Disable**. Links
keep the values of their original (only Enable/Disable applies to them). Every “Apply” is a single step of
Undo.

**IN / OUT** (audio and video cues): **Apply IN/OUT** makes the ticked cues start at IN and stop at OUT, in seconds
of the file (e.g. all from 3 s to 12 s; OUT “end of file” = to the end), and with **with fades** ticked also sets
their fade in and fade out (untick it to keep each cue's fades). A cue whose file is shorter than IN stays as it
was, an OUT past the end of the file counts as end of file, and an OUT before IN changes nothing. **Remove IN/OUT**
takes the points away: the cues play the whole file again (fades stay).

Enable/Disable turns it into a quick way to manage **variants of the same show**: write a tag in the notes of the
cues that belong to a variant (e.g. “AD” for the audio-described performance, “MAT” for the school matinée),
search it and disable or enable them all together.

### Disabling cues, groups and PANELs

A cue, a group or a PANEL can be **disabled**: it stays in the show (and can be edited) but nothing starts it —
neither GO nor MIDI, OSC, hotkeys, Command cues, GRID clicks or events. In the list, the GRID and the PANEL tabs it
is shown **grey and struck through**. GO skips it, and the cues after it that start “with previous” or “after
previous” start as if it weren't there. A disabled group disables all its cues; a disabled PANEL all the cues of
the PANEL (the MAIN cannot be disabled). In a Stinger group the PRE and POST of a disabled cue are disabled with it.
Links to a disabled original still play (a PANEL of “templates” can be disabled), while a disabled link does not.
Cues already playing keep playing (STOP stops them).

How: **Cue › Enable / disable the selected cues** (Ctrl+Shift+D) or the list's right-click menu; the
“Disabled” box at the top of the Base tab (for a group: “Group disabled”); for a PANEL, right-click on its tab ›
**Disable PANEL / Enable PANEL**.

## Cue lists: MAIN and PANEL

Above the table are the list tabs: **MAIN** (the main list) and the **PANELs**, additional lists (e.g.
walk-in music, effects on call, emergency cues).
- **+ PANEL** (or Cue › New PANEL, Ctrl+Shift+N) creates a PANEL; double-click the tab to rename it;
  right-click the tab: rename, move left/right, delete. Ctrl+PgDown / Ctrl+PgUp switch from one list to
  another.
- Each list has its own **playhead** (cue in standby): clicking a cue in a PANEL does not move the MAIN.
  “With previous” and “After previous” apply within the same list.
- **Moving cues** between lists: select the cues, then right-click › Move to (or Cue › Move the selected
  to), also into a new PANEL. A selected group takes all its cues with it.
  You can also **drag** the selected rows onto the **tab** of another list or GRID (they go to the end, or to the
  first free tiles); hold them on the tab for a moment and that list opens, so you can drop them on a precise
  row, tile or group. Ctrl + drag copies. While dragging the pointer is a hand (with a “+” when copying).
- Fade, Change preset and Command cues can target cues in any list (in the target menus PANEL cues are
  marked [PANEL name]). New numbers are unique across the whole show; “Renumber” in a PANEL uses P1.1,
  P1.2… so it does not overlap the MAIN.
- The tab with **⏵GO** is the list GO acts on; ▶ marks a list with cues playing.
- Each list has a colour (the small square on the tab). In the **Active cues** panel every playing or waiting
  cue carries a label with the name of its list, in the same colour; clicking the label opens that list with
  the cue selected (the playhead does not move).
- STOP ALL, Pause and Resume act on all cues of all lists.
- **Edit › Cue list colours…** sets the row colours of all lists of the show: **active cues** (running),
  the **cue ready to start** (playhead, next GO) and **waiting cues** (pre-wait), each with “Default”.

**GO on** (next to the GO button):
- **MAIN**: GO always starts the standby cue of the MAIN, whatever tab you are looking at — you can prepare or
  check a PANEL without risking starting the wrong cue;
- **PANEL**: GO follows the selected tab (MAIN or PANEL).

With “GO on: MAIN”, when looking at a PANEL the **local GO** bar appears under the tabs: the “GO <PANEL name>”
button starts the waiting cue of that PANEL (its name is shown next to it) and advances it, while the main GO
and the space bar stay on the MAIN. Next to it, **“STOP <PANEL name>”** stops only the cues of that PANEL
(including those in pre-wait, with the stop time from the settings); the MAIN and the other PANELs keep going.
It is active only while something is running in the PANEL. With “GO on: PANEL” the bar is not needed and does
not appear.

The “Standby” label also shows the list (e.g. “Music › 4 Applause”). The choice is saved in the show. With OSC:
`/list/<name>` shows a list, `/list/<name>/go` does GO on that list, `/list/<name>/stop` stops only that list;
`/next` and `/previous` (and the matching MIDI) act on the GO list.

## PANEL GRID (tiles)

A PANEL can show its cues as **tiles** to click, like a sampler: **+ GRID** next to + PANEL, or right-click a
PANEL › “Show as grid” (and “Show as list” to go back: the cues stay the same).

- **Size** in tiles (rows × columns, up to 16 × 16) and **several pages**: press **⚙ Options** to see
  “+ Page”, rows, columns and the click behaviour. Double-click a page to rename it; right-click to delete it
  (only if it is empty). If you shrink the grid, the cues that no longer fit move to the first free tiles (on a
  new page if needed): none is lost.
- **Click** on a tile: *start / stop* (default), *restart from the beginning* or *start (does nothing if already
  active)*. The active tile has a green border, the progress bar and the remaining time; in pre-wait the border
  is amber.
- **Button** of each tile (right-click › Button, or the Trigger tab of the inspector): *same as the PANEL*,
  **Toggle** (press = start, press again = stop) or **Pushbutton**: the cue starts when the tile (or its keyboard
  shortcut) is pressed and stays active while it is held; on release it stops with its fade out (or the GRID fade)
  and, if set, **another cue starts on release** (“On release start”). The tile shows a PUSH / TOGGLE label.
  With “Wait for the active cues to end” (under “On release start”) the release cue starts only when the
  released cue — or all the active cues of the group — have finished their fade out; pressing the button again
  before then cancels it.
  A **group** set as Pushbutton stops on release with **each cue's own fade out** (cues without one use the
  group's fade out, or the GRID fade).
  A Pushbutton cue with a **MIDI trigger** works the same way from a controller: the *Note On* starts it and the
  *Note Off* of the same note (or Note On with velocity 0) releases it — no extra configuration; with a CC trigger,
  value 0 is the release.
- With **⚙ Options** open: click = select (inspector) · drag = move (onto an occupied tile the two cues swap) ·
  double-click an empty tile = new cue · drag audio/video files from the file manager onto a tile = new cues
  starting from there.
- **Moving tiles to other lists and groups**: right-click › **Move to** › a group of this PANEL, another PANEL or
  the MAIN, or a group of another list. With ⚙ Options open (or inside an opened group) you can also drag a tile
  onto the **tab** of another list (it goes to the first free tile, or to the end of a list); hold it on the tab
  of a GRID for a moment and that GRID opens, so you can drop it on a precise tile or onto a group. Dragging a
  tile of an opened group onto the group bar takes it out of the group. A **group always moves with all its
  cues** (and cannot enter another group).
- Tiles can be dragged **also outside ⚙ Options**: in normal use a tile starts when the click is released (so a
  drag moves it instead of starting it); **Pushbutton** tiles still start on press and are dragged with
  **Shift + drag** (the tooltip says so).
- **Ctrl + drag duplicates** instead of moving, both in a GRID (onto a tile, a group, the group bar or the tab of
  another list) and in the lists (MAIN and list PANELs): the copy gets new numbers, the original stays where it
  was; a copied group comes with copies of all its cues.
- **Colour** of each tile: right-click › Colour (12 ready-made colours or “Other colour…”), or from the
  inspector's “Base” tab (“Colour” button). The colour also tints the cue's row in the lists.
- **Keyboard shortcuts**: right-click › “Learn keyboard shortcut…” (or “Learn…” in the Trigger tab) and press the
  key or combination (F5, 1, Q, Ctrl+1…). It works for any cue, also in the MAIN or in a list PANEL, while the
  Cuevivo window is active but not while typing in a text field. Keys already used by Cuevivo (Space, Esc,
  menu commands…) cannot be assigned; if the key already belongs to another cue, it moves to the new one. The
  key appears in the top right corner of the tile.
- **Local GO**: the GRID also has the PANEL's GO / STOP; GO advances tile by tile (page, row, column) and the
  next tile has a dashed yellow border.
- **SOLO** (always visible in the bar, next to BLIND; orange when active): when an audio, video, image or text
  cue or a group starts, the other active cues of the GRID stop. Control cues (OSC, MIDI, mixer, fade…) do not
  stop anything. It is saved in the show.
- **Fade out** (in ⚙ Options): the fade used by all GRID stops: click on an active tile, Solo mode, the PANEL's
  STOP.
- **BLIND** (always visible in the bar): blind test. The GRID cues work in every respect (times, bars, cue
  meters, GO, Solo, groups) but **send no audio or video to the outputs**; control cues (OSC, MIDI, mixer…) still
  act. Tiles in BLIND have the red “BLIND” label. It is not saved in the show (always off when opening) and in
  redundancy it also applies to the secondaries.
- **Groups**: a group takes one tile (click = start the group). To see and edit its cues: right-click › “Open
  the group”, or double-click the tile with Options open. In the open group every cue is a tile in playing
  order: double-click an empty tile (or right-click) = new cue in the group, drag to change the order, drag files
  to add them, right-click › “Remove from group”; “◀ Back to the grid” to leave. To put an existing cue into a
  group, drag its tile onto the group's tile (with Options open).

## Adding cues and groups in the lists

- **Double-click the empty space** under the cues (MAIN or list PANEL): menu to add a cue at the end.
  Right-click always has “New cue” (after the selection, or at the end when clicking the empty space).
- **Several cues into a group**: select them (Ctrl/Shift + click) and drag them **onto the group's row**: they go
  to the end of the group. Dropped between two cues of the group, they go to that point.

## “Stop panel” cue

Stops the running cues (and pre-waits) of the chosen lists, with an optional **fade**; the other lists keep
going. In the inspector tab you choose the **MAIN** and one or more PANELs (GRIDs too), or **“All PANELs”**,
which also covers PANELs created later (the MAIN is added separately). The cue does not stop itself: it can be
in any list, also in a GRID as a “stop everything” tile.

## “Text” cue (subtitles, surtitles, captions)

The text is drawn on the video output, above (or below, with the **layer**) the other cues, and follows the
4-corner correction of the output.
- **Sequence of lines** (subtitles): in the text box each line is separated by an **empty line** (a line can
  span several rows); “_” alone = empty screen. GO on the cue shows the first line; **each following GO moves to
  the next line** (the “Standby” label shows the next one). After the last line the following GO exits: the text
  fades and GO moves to the next cue. **Alt+←/Alt+→** previous/next line, **ESC** leaves the text, OSC
  `/text/next`, `/text/prev`, `/text/goto <n>`. **Import .txt / .srt** loads the lines from a file (only the
  texts are kept from an .srt).
  - **Record the times at every GO**: while the cue runs (in rehearsal or in the show) every line records when
    it appears and when it disappears, in seconds of the file of the chosen **audio/video cue** (which must
    already be playing when the text cue starts — e.g. the video right before it, the text “with previous”);
    with no cue chosen, the times count from the start of the text cue. A line shown again replaces its old
    times; “_” lines only end the previous line. **Times and SRT…** opens a table of start, end and text to
    correct them by hand, shift them all, clear them, **export them as .srt**, or **turn the cue into a timed
    subtitle cue** (SRT, below) attached to the audio/video cue, with a language of choice: the cue then starts
    by itself with that cue (trigger only); the sequence text stays in the cue, so switching back to “Sequence
    of lines” brings it back. **Markers on the attached cue**: one marker at the start of every line with a time
    (**For all times**) or only for the **selected rows**, named after the line; existing identical markers are
    not duplicated.
- **Free text**: all the text together, until STOP or for the given **duration**.
- **Timed subtitles (SRT)** attached to an **audio/video cue**: the subtitles follow the *file position* of that
  cue, so IN point, loops, pause, “Restart from here” and jumps are all respected; when the attached cue ends (or
  is stopped) the subtitles end too. With **“Starts by itself when the attached cue starts”** (default) the SRT
  cue needs no GO of its own (it is created as *trigger only*, outside groups, so it also works in GRID panels,
  Stinger and playlist groups). **Delay** shifts all times (positive = later).
  - **One track per language** (.srt or WebVTT .vtt): the language is guessed from the file name
    (`film.it.srt`, `film_eng.srt`…) and can be edited in the table. Each cue can use a fixed language or the
    **show language**, which can be changed live in the inspector or with OSC `/text/lang <code>` (no argument =
    first track); a cue without that language uses its first track. **Video output › Subtitle language of this
    instance** (or OSC `/text/lang/local <code>`, no argument = back to the show language) overrides the show
    language on this computer only and is remembered there: each **slave** can show the subtitles in its own
    language (a language fixed in the cue still wins). The subtitle texts are stored in the show,
    which therefore stays self-contained (bundles, clusters); **Export .srt…** writes a track back to a file.
  - **Timing check** for every track: blocks without valid times, subtitles ending before they start, out of
    order, overlapping (shown together), shorter than 0.3 s, empty, non-progressive numbering, non-UTF-8
    encoding (read as Windows-1252); against the attached file: subtitles starting after the end of the file or
    ending after it, before the IN point or after the OUT point, all times stretched by a typical frame-rate
    ratio (23.976 ↔ 25 fps…), last subtitle well before the middle of the file.
  - **Cue › SRT subtitles for the selected cue…** (also in the list context menu) attaches .srt files to an
    audio/video cue; dropping .srt/.vtt files on the list attaches them to the video with the same name dropped
    together, or to the selected cue.
  - **Subtitles inside video files**: when a video is added, its subtitle tracks are detected (ffprobe); if
    there are any, Cuevivo asks which ones to use and whether to **import them into an SRT cue** attached to the
    video, **export them to .srt files** next to the video (`video.it.srt`…), or both. Text subtitles (SubRip,
    mov_text, ASS/SSA, WebVTT…) are converted with ffmpeg in a single read of the file; image-based ones (DVD,
    Blu-ray PGS, DVB) are listed but cannot be converted. **From the video…** in the inspector does the same
    later.
  - **Markers…** creates markers on the attached cue at the start of the subtitles of the language in use (delay
    included): for all subtitles or only for the one shown in the preview.
- **Area** in % of the output (x, y, width, height) with quick positions (subtitle at the bottom, surtitle at the
  top, centre, full screen); horizontal and vertical **alignment**; font, size (px referred to an output 1080
  high), bold/italic, colour, **outline**, **background** (behind the text or the whole area, with opacity),
  padding, line spacing, **fade** between lines.
- **Fitting** the text to the area: *wrap* (fixed size; with “maximum lines” the extra lines are cut with “…”),
  *wrap and shrink if it does not fit*, *shrink / enlarge to fill the area*, *one line, shrink to fit*.
  **Maximum lines**: 0 = no limit.
- Preview in the inspector and “Show on the output from this line”; style changes also apply immediately to the
  text on the output.
- **Do not send to the master screen** (sequence and timed subtitles): the text is not drawn on this instance's
  output screen, only in the **preview window**. A redundancy slave behaves exactly like the master (it does not
  show it either); a connected **non-redundancy slave** shows it on its own screen — e.g. a slave that only
  drives the surtitle projector: while the cue runs on the master, the slave shows the same line (following the
  master's GO) or, for timed subtitles, follows the position of the master's audio/video file (pause and jumps
  included), without playing the media itself.

## “Clock” cue

The **Clock** tab chooses the type and the look:
- **Area** (x, y, width, height in % of the output, with quick positions; or in the tab's preview: drag the clock
  to move it and its handles to resize it, Shift keeps the proportions, the output follows live): the clock fills it; **colour** of
  the digits (and, for the analogue clock, of the hands and of the second hand), **background** (dial for the
  analogue clock) with its opacity — right-click: no background —, font and bold, fade in/out, layer.
- **Digital clock** and **analogue clock** show the computer's time (seconds optional) and are not affected by
  pause (neither the cue's nor Pause all).
- **Countdown**: starts from the chosen time (hours, minutes, seconds). From the **warning** time before zero it
  can change colour and/or blink, with a beep at every blink. **At zero** it stays on 00:00 blinking, the cue
  ends, or it keeps counting (negative). Pause stops it.
- **Stopwatch (timer)**: counts up from 0 to the **maximum time** (none = until stopped, never stopping by
  itself); from the **split time** it can change colour and/or blink like the countdown; at the maximum time it
  stays still, the cue ends or it keeps counting. Pause stops it.
- **Events** (countdown and stopwatch): at the start, at the warning / split time and at zero / maximum time a
  **beep** and/or a **cue to start**. The beeps go to the sound card chosen in the tab (default: the project's)
  at their own volume (“Test” plays one).
- **Presets** (bar next to the tabs, as for the other cues): a preset stores **all** the clock's settings —
  type, area, colours, background, font, times, warning, end, events, beeps, layer. A **Change preset** cue
  takes a running clock to one of them over its duration: area, colours, background opacity and times fade;
  the clock type, font and options cross-fade from the previous clock to the new one (e.g. a digital clock that
  turns into a countdown moving to a corner). Only that run changes; the saved cue does not.
- **Do not send to the master screen**: as for subtitles, the clock appears only in the preview here and on the
  screen of the connected (non-redundancy) slaves, with the master's time; beeps and cues are done by the master.
- **Web interface**: the **◷ Clocks** tab (or the address with `?orologi`, e.g. `http://192.168.1.10:8080/?orologi`
  for a tablet that only shows clocks) switches to a full-screen view with just the running clocks of this
  instance — what is on the output, warning colour and blinking included, paused counters marked — sized to fit
  the screen; “✕ Back to commands” leaves it, and the choice is remembered on that device. The page does not just show
  what it last received: every answer carries the time of the computer running the show, the page estimates
  the difference with its own clock from the fastest round trips (half of the round trip, as NTP does) and
  counts the clocks by itself at every screen frame with the same rules as the output (warning, blinking, end),
  so polling and network delays do not show — on a local network the page changes second within a few
  milliseconds of the output.

## “MIDI out” cue

Sends arbitrary MIDI messages, one per line, on the MIDI output chosen in the cue or on the default one
(Audio › Audio, OSC and MIDI › MIDI › MIDI output). The syntax check is immediate and points to the wrong line.

    note 1 C4 100        Note On (channel, note or number, velocity)   · off 1 C4   Note Off
    cc 1 7 127           Control Change          · pc 1 5         Program Change
    pb 1 0               Pitch Bend (−8192…8191) · at 1 64        Channel aftertouch
    nrpn 1 300 8000      NRPN (14-bit parameter and value)
    msc all go 12.5      MIDI Show Control (go, stop, resume, load, fire, reset, all_off…; cue and list)
    mmc all play         MIDI Machine Control (stop, play, deferred_play, ffwd, rewind, record, record_exit,
                         pause, locate hh mm ss ff: mmc all locate 0 1 30 0)
    start · continue · stop   MIDI clock transport · spp 16   Song Position Pointer (16ths)
    sysex 43 10 3E …     System Exclusive        · hex 90 3C 64   raw bytes
    wait 0.5             wait before the next message                 · # comment

**Ready-made commands**: below the messages, choose a **MIDI profile** and a command, set its values and press
**＋ Add to messages**: the lines are appended as text (with a `#` comment naming the command), so they can still be
edited by hand. Built-in profile: **Akai MPC** (MPC X, Live, One, Key standalone) — **Play**, **Play Start** (from the
beginning), **Stop**, **Rec**, **go to time** and **go to time and Play** via MMC (on the MPC: Preferences › MIDI/Sync ›
“Receive MMC”), **Start / Continue / Stop** of the MIDI clock (MPC set to receive MIDI sync) and **play a pad** (Note
On, length, Note Off with the note assigned to the pad). Force and MPC Sample are not verified. The MPC does not
accept control of its mixer or parameters over MIDI CC, and its network MIDI driver exists only for Windows and
macOS, so the connection is MIDI DIN or USB. Other devices: a JSON file in `~/.local/share/cuevivo/midi_profiles/`
(`id`, `name`, `notes`, `commands` with `label`, `lines` in the syntax above with `{param}` placeholders and
`params`), as in `cuevivo/midi_profiles/akai_mpc.json`.

## Cue groups

In any list (MAIN or PANEL) cues can be gathered into **groups**: select the cues and
**Cue › Group the selected** (Ctrl+Shift+G, also from the right-click menu), or create a “Group” cue and insert
cues with the group selected, or drag them in. The group's cues appear indented (↳); a **click on the “Type”
column** of the group (or Ctrl+E) **collapses** or **expands** it. “Remove from group” and “Ungroup” do the
opposite; moving, duplicating and deleting a group acts on all its cues (when deleting you can choose to keep
them).

The kind is chosen in the inspector's **Group** tab:
- **Sequence** — GO on the group starts the first cue; the following GOs the others, in sequence (“With previous”
  and “After previous” apply). After the last one, the following GO leaves the group. With **“GO crossfades”**
  each cue started by a GO stops the cues of the group still running, fading them out over its own fade-in time
  (for a video the longer of audio and image fade-in; for a text cue its dissolve): a cue with a 2 s fade-in
  replaces the previous one in a 2 s crossfade, one with no fade-in cuts. Cues “With previous” start together
  and stop nothing; the pre-wait is respected (the crossfade starts when the cue actually starts).
- **Random** — GO starts a random cue (never the same twice in a row). The following GO leaves.
- **Loop** — the cues follow each other on their own forever: **hold** on each cue (0 = its duration) and
  **crossfade** to the next (audio at constant power, images and video with a dissolve). The following GO
  leaves the group.
- **Random loop** — like Loop, in random order. **Advance**: *on time* (the following GO leaves) or *with GO*:
  each GO moves to another random cue with the crossfade; you leave with **ESC** (a second ESC is STOP ALL) or
  with the **“Exit group”** cue, created automatically at the end of the group, which can be called from another
  PANEL (Command cue › Start), with its MIDI/OSC trigger or with `/cue/<number>/start`.
- **All** — GO starts all the cues together; each one's pre-wait is respected. The following GO leaves.
- **Playlist** — GO starts the first cue; the others start on their own, each as soon as the previous one ends,
  in list order. The pre-wait and “with/after previous” of the group's cues do not count. Each cue plays once
  and after the last one the group ends. An optional **crossfade** between one cue and the next. The following
  GO leaves the group; STOP stops it.
- **Random playlist** — like Playlist, but in random order: each cue plays once, in a different order at every
  start (the same on the master and on redundant instances).
- **Stinger** — like Sequence, but every cue of the group is preceded by a **PRE** and followed by a **POST**: two
  cues chosen in the Group tab (e.g. a jingle in and a jingle out kept in a PANEL), played through **Link** cues that
  Cuevivo inserts and keeps by itself around every cue (also around cues added later, dragged in or grouped),
  marked “PRE” and “POST” in the list. Options: **the cue after the PRE** starts *together with the PRE*, *when the
  PRE ends* or *with a GO*; **the POST** starts *together with the cue*, *when the cue ends* or *with a GO*;
  **don't play the PRE of the first cue** and **don't play the POST of the last cue**; **GO crossfades** (the PRE of
  a new block fades out the previous blocks — PRE, cue and POST — with its own fade-in). The starts of the cues
  and of the PRE/POST rows are decided by the group (the Trigger field of the cues is locked; it comes back when a
  cue leaves the group). GO on the group starts the first PRE (or the first cue if that PRE is excluded); the
  playhead stops only on the rows that wait for a GO. With “when the PRE ends” the PRE plays once even if its cue
  loops (the Group tab warns about it). Changing the PRE or POST cue re-links all the rows; choosing “none”, or
  changing the group to another type, removes them. Deleting the PRE/POST original asks, as for any link, whether to
  delete the rows or link them to another cue.

In playlists the **loop of single cues is ignored** (each plays once per round; in the inspector the cue's
“Loop” box appears disabled). With **Loop** on for the group, after the last cue the playlist starts again; the
Random playlist reshuffles every round without repeating the same cue twice in a row. The crossfade, if any,
never exceeds half the cue's duration.

### Tap Tempo

For **Sequence**, **Loop** and **Random loop** (Group tab › “Tap Tempo”) the cues follow each other in time, as
if GO were pressed on every beat: **one cue every 1/16, 1/8, 1/4, 1/2, 1, 2, 4, 8 or 16 beats** at the tempo in
**BPM** (20–300). The tempo is tapped, also while the group is not playing:
- with the inspector's **TAP** button;
- with a **key** (“Learn…”: also a pedal or a USB button box that present themselves as a keyboard; holding it
  down does not tap);
- with a **MIDI note/CC** (“Learn”: pedal, pad, controller);
- via **OSC**: `/cue/<number>/tap` (always) or a chosen address (e.g. `/tap`).

The BPM is the average of the last 8 taps (at least 2; after a 2.5 s pause counting starts again); each tap
also puts the beat back **in phase**. The value can also be typed by hand. In the list the group shows
“♩ 128 BPM · one cue every 1/2 beat”, in the GRID the tempo appears in the tile. In redundancy each tap also
reaches the secondaries, which keep the same tempo.

How it behaves (and where it makes no sense):
- **Sequence** — on every beat the group advances as with a GO; after the last cue the beat stops (it does not
  advance beyond the group). Cues with a pre-wait start later than the beat; those “with previous” start with
  theirs; a GO given by hand advances one more and the beat continues from there.
- **Loop / Random loop** — the beat replaces the “hold” (and, in Random loop *with GO*, the GO: GO goes back to
  leaving the group). A cue longer than the interval is **cut** (with the crossfade, which never exceeds half the
  interval); a shorter one leaves **silence** until the beat.
- **Random, All, Playlist, Random playlist** — the option is disabled: Random starts a single cue and All all of
  them together (there is no sequence to pace); playlists follow the natural duration of the cues (in time they
  would become a Loop: use Loop or Random loop).

### Image correction of a group

A group has its own **Video / Image** tab: a correction applied to **every cue of the group** (video, images,
texts, PDF) **after each cue's own correction**, as if the group were a screen that is moved, scaled, rotated,
distorted and cropped. Useful to give the same transformation to many cues at once (e.g. all the images of a
Loop on a projection surface with its own position and perspective).

- **Size** (and **width / height** separately), **position** (output px), **rotation** around the centre of the
  screen, **perspective** of the 4 corners (output px at 100% size), **opacity** (multiplied by the cues' one),
  **crop** (output px from the edges of the group frame: it is a mask that moves with the group).
- The preview on the right shows the output with the cue playing and the **group frame** (cyan; the crop is
  dashed): drag inside = move, drag a corner = perspective, **Ctrl+drag on the edge = crop** (near a corner:
  two sides together), wheel = size, Shift+wheel = rotation.
- **Groups inside groups**: the innermost correction first, then the outer one. Then the output's 4-corner
  correction.
- **Presets**: the “Presets” bar next to the tabs saves the correction of the group; a **Change preset** cue
  with the group as target brings it there (also with a transition) while the group is running. As for cues,
  the values change only for that run: the group stays as saved. (A *Sequence* group ends as soon as it has
  started its first cue, so its presets cannot be recalled; its saved correction always applies.)
- The “Output · rendering” preview of a cue inside the group also shows the group correction, and its handles
  stay on the image.
- Below 100 ms between one cue and the next (e.g. 1/16 at high tempos) the inspector warns you; the absolute
  minimum is 50 ms. Video and images cannot keep up at those speeds.
- A TAP key that matches a Cuevivo command is not accepted; if it is already used by another cue it moves to
  the new one. If the same MIDI note is also the general GO, GO wins.

**When leaving** a Loop/Random loop/Playlist: the current cue fades with the crossfade time, or it is left to
finish. A running group appears among the “Active cues”: its ■ (or STOP ALL) stops it.

## Inspector

Under the list, the inspector of the selected cue has these tabs (each cue type adds its own after them):

- **Base**: **Number** and **Name** on one row, with **▶ Test this cue** and **■ Stop**; for audio, video and image
  cues the **File** with its full path (it can be edited by hand, e.g. after moving the files: IN, OUT and loop are
  kept), **Browse…** and **Open folder**; **Start**, **Delay** and **Colour** on one row; **Notes**.
- **Trigger**: MIDI trigger, MIDI volume and transparency faders, OSC trigger, keyboard shortcut, and **events**
  that start the cue: **Ducking above threshold (active)** / **Ducking below threshold (inactive)** — when the
  ducking input (Audio › Ducking) starts or stops receiving signal (after the hold; the input stays open while a
  cue uses these events) — and **Slave behaviour: Lost master** / **Promoted to master** — on a secondary instance,
  when the master stops answering or when the instance becomes independent (see “Secondary instances”).
- **Times and loop** (audio, video): waveform with IN/OUT, loop, volume, fades and curve, keyframe timeline;
  **Times** for images (duration, fade in/out).
- **Audio** (audio, video): sound card, ducking, audio of the video, channel matrix.
- **Effects** (audio, video): the cue's rack (gate, EQ, compressor) and its sends to the effect buses (see
  “Effects: cue racks and effect buses”).
- **Video / Image** (video, image): size, layer, opacity, fit, crop, position, perspective and the visual editor.
- **Copy from another cue…** at the top of the **Audio**, **Video / Image** and **Mask** tabs: pick a cue from the
  list and its values for that tab are copied into this one — Audio: level, sound card, channel matrix, output
  levels and trims, ducking (and “Audio of the video” between two videos); Video / Image: size, layer, opacity, fit,
  crop, rotation, position, warp and the mask; Mask: only the mask (shapes, space, invert). Fades, times, effects
  and presets are not touched; Edit › Undo takes it back.

On the right of the tab row there is the cue's **preset** bar (see “Presets”). The inspector remembers the **last tab
chosen**, also after a restart: moving to a cue that does not have it shows that cue's first own tab, and the next cue
that has it opens on it again.

## How each cue starts

- **Manual (GO)** – starts with GO (Space).
- **With previous** – starts when the cue above starts, after the *delay*.
- **After previous** – starts when the cue above ends naturally, after the *delay*.
- **Trigger only** – GO never starts it: the playhead skips it, and if it is in standby GO starts the next manual
  cue. It starts with its MIDI/OSC trigger, its keyboard shortcut, a Command cue, `/cue/<n>/start` or a click on
  its GRID tile. In the list its first column shows a yellow **T**.

All the columns of the list (#, Type, Name, Target, …) can be **resized** by dragging the edge of their header
(double-click the edge: fit to the content); the last column fills the remaining space and the widths are kept
from one start to the next.

After a GO the playhead jumps to the next manual cue; if the list has only one cue it stays on it, so GO restarts
it. The **selection — and therefore the inspector — stays on the cue you chose**: you can keep working on the cue
that is playing (markers, “Restart from here”) while the standby moves on (it is shown in the list and in “In
standby”). A click on a row always puts it in standby. The state of each cue (waiting, progress,
elapsed/remaining time) is visible in the *Status* column and in the *Active cues* panel, where cues can be
paused or stopped one by one. Next to the bar of each cue with audio there is a small **meter** (one bar for mono
cues, two for stereo and multichannel; scale −60…0 dBFS, green / yellow above −9 dB / red above −1 dB): it
measures the cue's audio with level, fades, live trim and master volume.

**Moving through a cue**: in the Active cues panel (also in its separate window) drag the cursor of an audio,
video, image or PDF cue along its bar: while you drag the cue is suspended and the bar shows the chosen time;
when you release it the cue goes on from there (if it was paused, it stays paused at the new point).

**Active cues panel options**: the **⚙** button sets the **row size** (compact, normal, large, very large — for
a console screen seen from far away) and the filters **Hide groups** (their cues are still shown) and **Only
audio, video, images, PDF and texts**. **⧉** detaches the panel into a **separate window** (e.g. on the second
monitor); closing that window, or the “dock” link left in its place, puts it back. Size, filters, window position
and detached state are remembered on this computer.

**Start at / Stop at** (at the top of the Active cues, in the panel and in the detached window): a start and an
end point for **all audio and video cues**, each with its own on/off box, as a **time** (shown as on the timeline,
`mm:ss.d`, `h:mm:ss.d` beyond one hour; seconds can be typed too) or a **percentage** of the IN–OUT stretch. They
are relative to IN and OUT: a positive value counts from IN, a **negative** one from OUT (−30 = 30 s before OUT,
−10 % = at 90 %). When on they override the other options: every audio/video cue that starts (GO, triggers,
groups…) starts from the Start point, and every playing cue stops at the Stop point — also inside a loop (the loop
stays, the cue stops there). “Restart from here” and playing from a marker still go where they ask. The row turns
yellow while one of them is on, so it is not forgotten during the show; the values are saved with the show.

Programs connected via OSC — such as **Script Follower** — can show the active cues in their own interface and
stop or pause them: they subscribe with `/cuestage/client/active/subscribe` and receive the state as JSON
(protocol in [OSC_CLIENTS.md](OSC_CLIENTS.md)).

## Waveform editor

Audio and video cues have the same editor in the “Times and loop” tab (its height is about 60% of the old one):

- the audio is a **white upper half-wave** along the bottom (up to half the height); for **video** cues it is drawn in
  transparency over a strip of **thumbnails** of the video. The thumbnails are made in the background the first time
  (first a quick version from the key frames, then the exact one, decoding the whole video: up to 600
  thumbnails, so they match the time even when zoomed in) and kept in a disk cache (`cache/thumbs` in
  the user data folder, at most 400 videos): they are made again only if the file changes;
- **audio**: the **pink line** is the volume you hear — the cue volume plus the volume curve points, with the fade in
  and fade out drawn on it; its squares set **fade in** and **fade out**. There is no orange line: the cue volume is
  set with the **Volume** field below the graph, which moves the whole pink line (points included);
- **video**: the **orange envelope** sets fade in, fade out and the **opacity**; the pink volume line is drawn too;
- **IN/OUT** markers have their labels at the top, **loop** markers (L⟨ ⟩L) at the bottom of the graph, so they can be
  grabbed separately even when the loop starts at IN or ends at OUT (on the shared line the loop marker wins; OUT is
  then taken from its label at the top). Moving the loop markers, OUT or the loop fields **while the cue plays** takes
  effect at once (if the position is already past the new loop end, the loop restarts from its beginning);
- **markers**: right-click › “Add marker here” or the **M** key (at the cursor) adds a named marker (cyan). Drag it to
  move it, double-click its label to rename it, right-click it to set IN, OUT or the loop there, or to delete it.
  “Go to marker” in the right-click menu moves the cursor. Markers are saved with the show;
- under the graph, **IN, OUT, volume, fades** (and opacity for video) and the **loop** settings are on a single row;
  the loop fields show the loop **relative to IN and OUT**: “from IN +” seconds after IN (IN = the loop starts at IN)
  and “to OUT −” seconds before OUT (OUT = it ends at OUT). Audio cues also have a **loop crossfade**: the last
  moments of each lap fade out while the beginning of the loop fades in (equal power): the loop start begins when
  the cursor reaches loop end − crossfade time, and after the crossfade it goes on from loop start + crossfade time
  (each lap is that much shorter). For **video** cues the audio fades and loop crossfade are the ones of the row above; the
  **Picture** row has the picture's own **fade in / fade out** and **loop crossfade**, by default the same as the
  audio (“fades same as audio”, “loop crossfade same as audio”): untick to set them separately — the orange squares
  of the graph set the picture fades, the small **pink squares** on the pink line the audio fades. The picture crossfade dissolves the beginning of the loop in over the
  tail (it needs **Preload**, which keeps the second player ready at the loop start). When the graph is zoomed in
  (wheel) a **scrollbar** appears under it. **Stop at end**: when the repetitions are over the cue stops at the loop end
  instead of going on to OUT (a Command cue “Exit loop” still sends it on to OUT);
  the **Volume** field always shows the pink line **at the cursor** (during **play**, at the playing position, so it
  follows the curve as the cue plays) — the volume you hear there, curve points and fades included (with “@ time” next to it when there are points or the cursor is in a fade); clicking a stretch of
  the pink line or dragging a point moves the cursor there. Changing the field moves the point at the cursor or
  creates one there (in a fade the fade is taken into account); without points it sets the cue volume. With opacity
  points the **Opacity** field works the same way;
- below it the **marker table**: for each marker its **name**, **time** (seconds in the file, editable; ⌖ moves the
  cursor there; **▶** plays the cue from the marker; **⌨** sets a **keyboard shortcut**, a **MIDI** trigger and an
  **OSC** address that play the cue from the marker on — yellow when set; `/cue/<number>/marker/<name or position>`
  always works too, 1 = the first marker; if the cue is playing it jumps there, if paused it jumps and resumes, if
  stopped it starts there), a short **notes** field and the **action** performed when playback reaches the marker:
  **None**, **Recall Preset** (the cue goes to one of its presets, audio and video, with a **fade** of the given time and
  shape: S curve, linear, linear in dB) or
  **Call Cue** (starts another cue of any list) or **Stop Cue** (stops this cue, or a chosen one, with the given
  fade time). For Recall Preset and Stop Cue the **fade** can be **after the marker** (starts at the marker, for
  the given seconds), **before the marker** (ends at the marker), **from the previous marker** (or from IN) or **to the
  next marker** (or to OUT); a cyan band on the graph shows where the fade is. The output preview at the cursor shows
  the effect of the Recall Preset markers already passed (or fading). Actions also work in loops, every time the marker is passed, and on
  redundant instances each one runs them by itself;
- **keyframes**: right-click › “Add audio keyframe here” (video also “image keyframe”) with the preset to use; drag the
  ◆ to move it, right-click it to change preset or delete it;
- a **click** or a **drag** moves the cursor: for video cues the video output and its preview show the frame at the
  cursor (unless the cue is playing or BLIND is on); it also sets the time shown by the Audio tab matrix (and the
  frame of the Video / Image tab);
- **opacity points** (video): **double-click** (or Ctrl+click) on the graph adds an opacity point, also on the orange
  opacity line; **Shift+double-click** adds a volume point instead. The **◐ Opacity** / **∿ Volume** buttons on the
  marker row choose which kind double-click adds (video cues start with Opacity). An opacity point (yellow squares, dashed line), dragged like the volume
  points and deleted with a right-click. The curve gives the opacity of the picture at each moment, in place of the
  cue's opacity; fades and keyframes still apply. With opacity points the orange line follows the curve (with the
  fades): it is the opacity that goes to the output, and the output preview at the cursor shows it. The buttons **✕ volume curve** and **✕ opacity curve** on the marker row (and the right-click menu)
  clear them;
- **Snap** (button on the marker row, on by default): a dragged point, marker or keyframe snaps to nearby points of the
  other curves, markers, IN/OUT and keyframes (a dotted white line shows it); hold **Alt** not to snap;
- double-click or Ctrl+click adds a volume curve point; **dragging a straight stretch of the pink line** moves the two
  points that define it up or down together, by the same amount (before the first point or after the last one:
  only that point; with no points: the cue volume); the same works on the **orange line** of a video with opacity
  points (its stretches move their two opacity points together); wheel = zoom, Shift+wheel or middle-button drag = scroll.
- **input gain** (clip gain): **Shift+drag** on the waveform selects a stretch (blue); right-click on it (or Enter)
  › **Input gain on the selection…** sets a gain of −24…+24 dB with fade in/out (ms) and fade shape (S-curve, linear
  gain, linear in dB), heard and drawn while you change it (Cancel restores). It acts on the sound read from the file,
  first of all — before the cue's effects rack (gate, EQ, compressor), pre sends, volume, volume curve, fades, ducking
  and OUT TRIM — and the waveform is drawn already corrected. Each zone stays as a coloured band (green raised, orange
  lowered) with its “IN ±x dB” label: double-click the label to edit it, right-click to delete it; **drag its start
  or end edge** to move it (the selection edges too, before applying; Snap works, Alt not to snap). Overlapping zones
  add up; zones follow the file, so they stay on the same audio when IN/OUT or the loop change; Esc clears the
  selection. Shift+click without dragging works as a plain click.
- changes made **while the cue is playing** take effect at once: volume and opacity curve points, the cue volume
  (**Volume** field, with a short ramp so there are no clicks) and the matrix (also with its fader) — also on the
  secondary instances. A Fade cue running on that cue is not
  overridden by a change to the curve only.

The keyframe timeline with lanes is no longer shown (neither here nor in the “Video / Image” tab): keyframes, markers
and points are managed on the graph, and its cursor also sets the frame shown in the “Video / Image” tab. Keyframes
of image cues made with earlier versions keep working but can no longer be edited.

## Crop, position and perspective

“Video / Image” tab (video and images). Two views side by side:
- **Source · crop**: the still frame drawn at the cue's size (the dashed box is 100%), with the handles on the
  visible area.
  - **Drag a handle** = **size**: the opposite side stays still, also on the output. With **Keep proportions**
    (check box above the views, on by default) width and height change together; with it off the picture is
    **distorted**: a side handle changes only the width or the height, a corner both.
  - **Alt + drag** = **proportions**: the picture is distorted (a side handle changes only the width or the
    height), whatever the check box says. **⟲ Proportions** restores the original proportions. On Linux desktops
    where Alt+drag moves windows, turn off **Keep proportions** instead.
  - **Ctrl + drag** = **crop** (Ctrl + drag inside the rectangle moves the crop area).
  - **Shift** while dragging = **symmetric**: the size changes around the centre, the crop changes on both
    opposite sides.
  - **Wheel** = size; double-click = remove the crop.
- **Output · rendering**: the frame as it reaches the projector (crop, position, size, perspective and 4-corner
  correction, together with the other active cues). Drag a **corner** for the **perspective distortion**, the
  inside to move, wheel to change the size, double-click a corner to reset it.

While the tab is open, **the video output shows the still frame with the current settings** (if the cue is not
already playing), so you can adjust while looking at the projector. The **Blind** box turns this off (it stays
saved in the show).

In the fields column: **Size** (slider, value in %, − / + and 100%) to enlarge or shrink the picture, crop in
source pixels, **rotation** in degrees around the centre of the picture (positive = clockwise; ↺ 90° / ↻ 90° / 0°
buttons; it works during playback and is part of the presets and keyframes), X/Y offset in output pixels (0,0 = centred),
perspective as the offset of the 4 corners in output pixels at 100% size: it grows and shrinks with the size, so
zooming (wheel, handles, keyframes) keeps the same shape. Shows saved by earlier versions (where the offsets were
fixed pixels) are converted when opened and look the same. The cue's perspective adds to the 4-corner correction of
the whole output.

## Masks

“Mask” tab (video, images and PDF): a **grayscale vector mask** made of simple shapes — **rectangle**, **rounded
rectangle**, **ellipse**, **polygon**, **linear gradient**, **radial gradient** and a **PNG image** (read as
grayscale). White = visible, black = hidden, the grays in between are partly transparent, so the cues below show
through.

- **Reference**: **Follows the image** (the mask moves, scales and rotates with the cue; coordinates of the cropped
  picture) or **Fixed on screen** (the mask stays still on the output frame and the picture moves under it; it is
  applied before the group correction and the 4-corner correction). Chosen per cue.
- Each shape has a **gray** level (gradients have two), **Feather edges** in pixels of the reference (image pixels
  or output pixels), position, size and rotation in % of the reference, and an **operation** with what was drawn
  before: **Add**, **Subtract** (makes a hole), **Intersect**, **Exclude**, **Lighter**, **Darker**. The list is
  drawn top to bottom; ↑ / ↓ change the order, ⧉ duplicates. **Invert the mask** swaps visible and hidden.
- The preview on the right shows the cropped picture (or the output frame when the mask is fixed on screen) with
  the shapes: click = select, drag = move, squares = size (Shift = from the centre), red dot = rotate (Shift = 15°
  steps). Polygon: drag the points, Ctrl+click on a side = new point, double-click a point = remove it. Every change
  reaches the video output immediately, also while the cue plays; with the tab open the output shows the still
  frame as for the crop (unless **Blind**).
- The mask is **part of the visual presets** (Change preset cue, keyframes, markers): it does not morph, it switches
  at the start of the transition while position, size and the rest morph as usual.
- Cost: the mask is computed only when it changes (a few tens of ms at 1080p, cached); during playback it is applied
  as an alpha channel — with QPainter on the classic output, with a Qt Quick MultiEffect on the GPU output (same
  result). A masked cue never counts as covering the cue below in a crossfade.
- PNG masks are saved with a relative path too, and travel in bundles and to secondary instances like the media
  files.

**Group masks.** Groups have the same “Mask” tab, with the same drawing tools: the mask applies to **all the cues
of the group**, after their own masks (the two multiply).

- **Follows the group**: the mask lives in the group's frame, so the group correction (position, size, rotation,
  perspective) moves it too; the preview shows the output with the group frame dashed.
- **Fixed on screen**: the mask stays still after the group correction, and the group moves under it.
- Groups inside groups: the inner group's mask first, then the outer group's.
- Group masks are part of the group presets (Change preset cue), like the rest of the group correction.
- Each cue of the group is masked on its own: with semi-transparent grays, where two cues of the group overlap, the
  one below shows through a little more than if the group were masked as a single picture.

## Presets

Presets belong **to the single cue**: each cue has its own. A preset saves **all the audio and video settings
together**: audio (volume, fade in, fade out, matrix and output volumes) and video (crop, offset, size,
distortion, perspective, opacity, fit, mask). The preset bar is on the inspector's tab row, on the right, for audio, video and image
cues: **Preset** list, **Apply**, **Save as…**, **Update** and **⋯** (Rename…, Delete). Renaming a preset also
renames it in the cue's keyframes and in the Change preset cues that use it. Duplicating a cue duplicates its
presets too.

A **Change preset** cue chooses the target cue and then one of *its* presets (the list updates when the target
changes). Shows saved with the previous version (global presets) are converted when opened: each preset goes to
the cue that used it.

### Preset keyframes

The **keyframes** (added, moved and changed on the graph of the “Times and loop” tab, see above) are of two kinds:
- **Image** (orange): the video part of the presets — crop, offset, size, distortion, perspective, opacity and, for videos, the **opacity curve** (its points);
- **Audio** (light blue): audio presets — volume, fades, **matrix**, **output volumes** and the **volume curve** (its points: clearing the curve from the cue does not remove it from the presets; recalling the preset brings it back; keyframes interpolate volume, matrix and output volumes, not the curve). When a preset is recalled on a playing cue (Recall Preset marker, Change preset cue) its volume curve and opacity curve replace the cue's ones — fading point by point over the transition time, with its shape — until the lane returns to the cue's values. Meanwhile the inspector shows the values in use: the Effects rack lists the preset's effects and the Audio tab shows the volume, the matrix and the matrix fader of the preset (display only, in light blue); the graph of the Times and loop tab draws the volume line, the volume curve and the opacity curve in use, moving during the transition (“▶ in use: preset …”, points not editable meanwhile); the cue's saved values do not change and are editable again when the cue stops.

Each keyframe uses a preset of the cue or the cue's **base values**. Between two consecutive keyframes of the
same lane the values fade from one to the other: the keyframe positions are the start and end of the fades (two
keyframes with the same preset = hold). Before the first and after the last keyframe the value stays still;
adding the first keyframe at a time > 0 creates a “base” one at 0, so the cue starts from its own values. The
timeline is in **cue time** (0 = start, i.e. the IN point; end = OUT) with the loop **unrolled** into its
repetitions, like the progress bars: a keyframe in the second repetition of the loop is placed in the second
repetition. With an infinite loop two extra rounds are shown. On the left you can read the cue time and the
matching file position (used for the still frame and for the cursor on the waveform). Matrix fades are at
constant power: moving a sound from one output to another keeps the volume constant, with no dip half way.

- **Add**: double-click the lane, or “+◆ Image” / “+◆ Audio” at the cursor time;
- **Edit**: click the ◆ (the cursor jumps to it) and choose the preset and the time in the row below; drag it to
  move it; right-click to change preset or delete it;
- **Delete**: “Delete” or the Del key.
- **Navigate**: the **◀ / ▶** arrows (or Ctrl+← / Ctrl+→ on the timeline) jump to the previous or next marker:
  IN, OUT, start/end of each loop repetition, end of fade in, start of fade out, curve points and keyframes.
  A click on a marker in the “Markers” lane also takes the cursor there.
- **Preset in use**: under the timeline a row shows the marker you are on and, for each lane, the preset in use
  at that point (or the fade in progress, e.g. “base” → “soft” 40%); the preset bar shows “▸ in use: …” and
  selects that preset, ready for “Update”.

Moving the cursor, the views, the video output and the matrix show the cue **as it is at that time**; where a
preset (or a fade) applies, direct editing is suspended and a notice explains it: edit the base values where
“base” applies, or update the preset with the preset bar.

A **Change preset** cue on the same cue takes control of the lane it changes (which from then on stops following
the keyframes), starting from the value it has at that moment.

## Bundle: moving a project to another computer

**File › Export bundle…** writes a single **ZIP** with the show and every file it uses (all lists and all
versions): files inside the show folder keep their folder structure, the ones outside it go in `_esterni/`; the
paths in the show become relative, so the ZIP works on any computer and system. A progress window shows the
copy (it can be cancelled); at the end the folder containing the ZIP opens. Missing files are listed and left out.

**File › Import bundle…** asks for the ZIP and the folder where to extract it (a subfolder with the bundle's name is
created; if it already exists Cuevivo asks before overwriting), extracts it (never outside that folder) and opens
the show. Hardware settings (sound cards, MIDI ports, mixers…) travel with the show: check them on the new
computer.

**Missing files.** When a show is opened and some cue files are not at their saved path (show copied without a
bundle, external drive with another letter or mount point, renamed folder), the **Find missing files** window opens
(also **File › Find missing files…**). It lists each missing file with its cues; **Search in a folder…** looks for
them by name (case-insensitive) in a folder and its subfolders, in the background, and when several files have the
same name it picks the one whose path is most similar to the original; **Search everywhere** looks in the show folder
and its parent, the home folder and the external drives. **Locate file…** (or a double-click on the row) lets you
point to one file by hand, and the same folder move is then tried on all the other missing files. **Relink found
files** updates the cues (all versions); undo works as for any other change.

**New versions.** At start-up, after the initial notice, Cuevivo checks in the background (it never blocks or
slows the start) the version published at `https://www.fantoma.it/cuevivo/version.php` (plain text such as
`1.0.32`, or JSON `{"version": "1.0.32"}`). If it is newer than the running one, a red **“See the new version”**
appears next to the **Help** menu and opens `https://www.fantoma.it/cuevivo` (with the system menu bar of macOS
it is an extra menu after Help). Without network nothing happens; `CUEVIVO_NO_UPDATE_CHECK=1` disables the
check. For the usage statistics the request also carries the installed version, the operating system with its
version, the processor architecture and an anonymous installation code (random, created once in the program's
data folder as `.install-id`): no personal data. The same start-up check, at most once a day, looks for updates
of the installed profiles and plugins (see “Profiles and plugins from the website”).

**Messages from the author.** Right after the version check, in the same background thread and with the same
anonymous code, Cuevivo reads from `https://www.fantoma.it/cuevivo/inbox.php` the messages written by the author
that this installation has not read yet (the version request carries `inbox=1`, so the site knows this version
reads them by itself). The program never creates messages: it reads them and lets you reply. A window opens by
itself without taking the keyboard from the main window; **while a cue is running it never opens**: a
**“✉ Message (N)”** appears next to Help and the window opens on a click or when the show stops. The window lists
the messages (title, date, “from”), shows the text with working links and, when the author allows it, a reply box
with optional name and email (remembered); sending happens in the background and shows “✔ Reply sent” or the
site's error. Without network the reply stays in a queue (`site_messages_outbox.json` in the data folder) and is
sent at the next check. **Mark as read / Close** (or closing the window) tells the site that the shown messages
have been read. Messages and your replies are kept in `site_messages.json`: **Help › Messages from the author…**
reopens them grouped by conversation. If the program stays open the site can ask to check again later (at least
one hour). `CUEVIVO_NO_UPDATE_CHECK=1` disables this too. It has nothing to do with “Instances and messages”
(Ctrl+M), which is for messages between Cuevivo instances.

**Shows from a newer version.** The show file records the Cuevivo version that saved it. Opening a show saved
by a newer Cuevivo (or containing data this version doesn't know) shows a warning: cues of an unknown type are
shown as **Memo** (they don't start), and every unknown field — of the show, its settings, the cues, the PANELs and
the versions — is **kept when saving**, so the show can go back to the newer Cuevivo without losing anything.

## Master volume, last project and autosave

- The **master volume** (at the top, before “Pause”) acts on audio and video; double-click = 0 dB.
- On start Cuevivo reopens **the last project** used (or the one given on the command line).
- Every 5 seconds, if there are unsaved changes, a **hidden autosave** is written:
  `.name.cueshow.autosave` next to the show, or
  `~/.local/share/cuevivo/.senza-titolo.cueshow.autosave` for a show never saved.
  After a crash, on reopening Cuevivo offers to recover it. The autosave is deleted when you save or close
  normally.

### Earlier copies of the show

At every save Cuevivo keeps a dated copy of the version being overwritten (the last 30; a save without changes
does not make a copy) in the hidden folder `.name.cueshow.snapshots` next to the show (or in the program's data
folder if that one is not writable). **File › Earlier copies of the show…** lists them with date, number of cues
and size: **Restore this copy** brings the show back to it (the show stays to be saved, and the current file
becomes an earlier copy in its turn); **Open the folder** shows the files.

### Cue sheet

**File › Export cue sheet (PDF / CSV)…** first asks for the **paper size** of the PDF (A4 or Letter, landscape,
1.5 cm margins, page numbers at the bottom right), the **PANELs to include** and whether to list **only the cues
started by GO** (leaving out those that start with or after the previous one, or only with a trigger); the choices
of paper and GO are remembered. Each PANEL shows its **total duration**: the sum of the IN–OUT stretches of its
enabled audio and video cues (loops not counted), under its name in the PDF and as a last row in the CSV. It writes
the chosen lists of the active version with the same columns as the
cue list (number, type, name, file/target, delay, duration, start) plus, for GRID PANELs, the **button** of each
cue (Normal, Toggle, or Pushbutton with the cue started on release; without a button of its own it follows the
PANEL's click), notes, markers and disabled cues: a **PDF** (A4 landscape, a table per list, disabled cues in grey,
without the markers so the notes get the room) to print for stage management, or a **CSV** with “;” separator
(opens directly in Excel/LibreOffice with Italian settings; markers included).

## Undo, redo and history

- **Edit › Undo** (Ctrl+Z) and **Redo** (Ctrl+Shift+Z or Ctrl+Y): the menu says what is undone
  (“Undo: Cue 5 «Rain»: level, fade out”). It covers everything that changes the show: cues, lists, PANELs and
  GRIDs, groups, settings, versions.
- Inside a text field Ctrl+Z undoes the typing in the field; outside, it undoes the last change to the show.
- A change becomes a step after half a second of pause: typing a name or dragging a slider is a single step.
- **Edit › History…** (Ctrl+H): the list of steps since the show was opened, with the time. Double-click (or
  “Go back to this point”) brings the show back to that step; the later steps stay grey and can be taken back
  with Redo, until you make a new change. **★ Mark point…** gives a step a name (“before the rehearsal”);
  **Make a version from this point…** creates a new version with the show as it was at that step, without
  touching the current one.
- Undoing does not stop running cues and does not touch the live controls: master volume, Duck, DIM, preview
  volume, BLIND, open or collapsed groups.
- Going back to the saved step makes the show “unmodified” again.
- The history lasts while the show is open (up to 500 steps): to keep a point, make a version of it.

## Show versions

**File › Show versions…** (Ctrl+Alt+V): several versions of the same show in the same file, for example
“Main theatre”, “Tour”, “School matinée”.

- Each version has its own cues, MAIN, PANELs and GRIDs, and its own **notes**: free text for what changes, for
  which theatre, things to try (“Insert date and time” adds a dated line).
- The **settings** (sound cards, matrix, mixers, projectors, OSC, MIDI, ducking, preview) are shared by all
  versions.
- You work and go on stage with the **active version** (●). “＋ New version from this one…” makes a copy;
  “● Make active” (or double-click) switches to another one. Running cues keep playing.
- For each version the window shows dates, number of cues and the differences from the active version
  (more cues, fewer, different).
- With more than one version, the name of the active one appears in the window title and in the status bar
  (click it to open the versions).
- Switching, creating or deleting a version or editing its notes can be undone with Ctrl+Z.
- Secondary instances receive all the versions, with their media files.
- A Cuevivo older than 1.0.6 opens the active version and ignores the others; if it saves, the other versions
  are lost.

## Sound cards and matrix

All the audio handling of an audio or video cue is in the inspector's **Audio** tab:
- **Sound card**: “Project default” (by default the one chosen in the Ubuntu audio settings) or any connected
  card. Several cues can play at the same time through different cards; the cards used by the cues are opened
  when the show is opened.
- **Matrix fader** (left of the matrix, as tall as it): raises or lowers **all the active crosspoints of the matrix
  in proportion** — the same dB change for each, so the balance between them stays; the fader shows the highest
  crosspoint. Going down to −∞ and back up keeps the proportions (as long as the matrix is not edited in between).
  It works during playback too; it is disabled while a keyframe with an audio preset is in charge of the matrix.
  Beside it a **level meter** of the cue (one bar per channel of the file, on the fader's scale, with the 0 dB mark):
  the level going out, after the matrix and the master volume.
- **OUT TRIM** (knob right of the matrix, −24…+24 dB): extra gain of the cue after volume,
  curve and fades, applied to everything the cue sends out (outputs, effect-bus sends, meters). It is where
  **Normalize** puts its correction, so the cue's own Volume stays as you set it. Wheel ±0.5 dB (Shift ±0.1),
  drag to turn, double-click = 0 dB; it can be changed during playback too (with a short ramp, no clicks).
- **Matrix**: rows = channels of the file (L/R, or L R C LFE Ls Rs for a 5.1…), columns = card outputs. Click a
  crosspoint = on (0 dB) / off; drag vertically or use the wheel for the volume (Ctrl+wheel: tenths);
  double-click = exact value; right-click = quick values or “only this output”. The last row (“Vol. out”) sets
  the volume of each output. It can be changed during playback too. “Output volumes to 0 dB” resets the cue volume, the
  active crosspoints and the output volumes to 0 dB, keeping the routing (off crosspoints stay off). “Default routing”: mono → Out 1-2,
  stereo → Out 1/2, multichannel channel by channel, 5.1/7.1 to stereo as a downmix.
- **Video**: by default the video's audio goes through the Cuevivo engine (card and matrix) and the picture
  locks to the audio (realigned if it drifts by more than 150 ms, loops included). Alternatively “System player”:
  default card, stereo, no matrix.

In **Audio › Audio, OSC and MIDI › Audio** you choose the project's default card and the **channels used for each card**: “auto” = all the
channels for hardware cards (`hw:`), 2 for virtual devices (`default`, `pipewire`, `pulse`…), which always
declare many channels even when they are stereo. “Rescan connected cards” is for a USB card plugged in after
start-up. If a chosen card is not connected, the cue plays through the default one and a warning says so.

**Test signal** (next to the default card): white, pink or brown noise, a sine at 50, 100, 500 Hz, 1, 5, 10 or
15 kHz, or a Dirac delta (one impulse per second), with its level (−60…0 dBFS: RMS for the noises, peak for sine and
delta) and an on/off button. It plays on all the channels of the card chosen in that menu (even before saving), at the
chosen level whatever the Master is; the noises repeat every 10 s without clicks. Changing signal or card while it
plays restarts it there; closing the window stops it.

**Keep awake** (next to each card's channels): instead of digital silence Cuevivo sends an inaudible noise
(-80 dBFS). Bluetooth headphones — also those with their own USB dongle, such as Jabra Link — and some HDMI TVs
switch the link off when they receive silence and need a second or two to wake up, so the start of every cue
is lost. It is on automatically for wireless-headphone names (Bluetooth, AirPods, Jabra…); tick it by hand for
other devices (e.g. HDMI). Diagnostics shows “kept awake” next to the card.

**With PipeWire (Ubuntu default)**: an `hw:` device used by PipeWire may be busy. In that case PortAudio sees it
without outputs: Cuevivo still shows it in the list, in grey, as “‹card› — busy with ‹program›” (usually
`pipewire` or `wireplumber`). To use it directly (all channels, lowest latency) set the card's profile to “Off”
in pavucontrol › Configuration, then “Rescan connected cards”; to see who keeps it open:
`fuser -v /dev/snd/pcmC1D0p`. Two ways: choose the card's **Pro Audio** profile in Ubuntu's Settings › Sound and
use the `pipewire` device setting its channels (e.g. 8); or close the other audio applications.

### Sound card control panel (Focusrite Scarlett and others)

The functions that on Windows/macOS are set with the manufacturer's program (e.g. **Focusrite Control**) are ALSA
mixer controls on Linux, exposed by the kernel driver. In **Devices › Mixers and sound cards…** the search finds
the connected cards:
- **Focusrite Scarlett / Clarett** (“scarlett2” driver, kernel 6.7 or later; Gen 2/3 with kernels between 5.14
  and 6.6: `echo "options snd_usb_audio device_setup=1" | sudo tee /etc/modprobe.d/scarlett.conf` and reboot):
  inputs (Line/Inst, Pad, Air, 48V phantom, gain on Gen 4), direct monitor, output volume and mute (**Outputs**
  section: works with mute and fader cues, also with fades and “Read from the mixer”), speaker switching,
  talkback, internal mix matrix and routing;
- **any other card** with ALSA controls (“Sound card (ALSA controls)” driver).

On the bigger Scarletts (e.g. 18i20) the outputs may have their volume **on the card's knob (HW)**: in that case
volume and mute of those outputs are read-only and the cues say so. In the mixer panel the **“Output volume and
mute from Cuevivo (SW)…”** button switches them all to SW (or change the single “Line Out NN Volume Control”);
the Monitor knob no longer acts on them until they go back to HW. The internal matrix is split by mix (Mix A,
Mix B, …) and each row shows the source of the mixer input (e.g. “Mix A ← in 03: PCM 5”); big groups are built
when you open them. In the mixer panel (F10) the card shows its controls grouped (Inputs, Outputs and monitors,
Mix, Routing, Other): switches, menus and sliders act immediately; 48V phantom asks for confirmation. A Mixer cue
with the action **“Set a card control”** takes a control to a value (e.g. input 1 to Inst, speaker switching to
Alt, direct monitor off). It needs `amixer` (package **alsa-utils**). Control names depend on the model and on the
kernel version: Cuevivo reads them from the card.

### Ducking (microphone that lowers the music)

An audio input (e.g. the announcer's microphone) automatically lowers the cues while someone is speaking.

- **Audio › Ducking…** (also with a right-click on the “Duck” button or with “Settings…” in the inspector):
  - **input card** and **channel**;
  - input **meter** with the threshold (white line), the gate LED and how much reduction is applied;
  - **gate**: only the **threshold** (dBFS); above the threshold the ducking acts;
  - **attack** (0–1000 ms): the time to reach full reduction;
  - **hold** (0–5000 ms, default 1000): how long the reduction stays full after the signal has dropped below the
    threshold, so the volume does not come back up between words;
  - **release** (0–5000 ms): the time to return to full volume, after the hold;
  - **Master ducking**: reduction of the master output (default 0 dB = none);
  - **“Send the input, after the gate, to the preview”**: in the headphones you hear the microphone only when it is
    above the threshold (and during the hold), with the preview's card, channels and volume; useful to set the
    threshold. The delay is a few tens of milliseconds.

  Changes apply immediately (you see and hear the effect); “Cancel” restores the previous values. With the
  window open the input is listening even if ducking is off, so you can set the threshold.
- **Cue ducking**: in the inspector of audio and video cues (“Audio output” section), the dB by which the cue is
  lowered when the ducking acts (“none” = 0). On a **group** it applies to all its cues that have no ducking of
  their own. It only works with “Enable cue ducking” on.
- **“Duck” button** next to the master volume: turns on the Master ducking (lowers the whole output, audio and
  video audio, by the set reduction). Grey = off, green = on and listening, red = acting, amber = on but with no
  effect (0 dB reduction or input not available).
- **“DIM” button** under “Duck”: immediately lowers the master output by the Master ducking reduction and keeps
  it there until you turn it off (no microphone needed). Orange = on, amber = on but with 0 dB reduction. With
  Duck and DIM on together the reductions do not add up. It can also be controlled from **MIDI** (Audio › Audio, OSC and MIDI ›
  MIDI › “DIM on / off” and “Duck on / off”) and from **OSC**: `/dim` toggles, `/dim 1` turns on, `/dim 0` turns
  off; the same for `/duck`. Right-click on Duck or DIM: ducking settings.
- **Microphone icon** in the progress bar (list, active cues, GRID tiles) of cues with ducking: **green** = ready,
  **red** = lowering the cue, grey = ducking off in the settings.
- Cue and master add up: a cue with 10 dB of ducking and the Master ducking at 6 dB goes down by 16 dB.
- **Mixer faders hooked to the ducking**: Mixer cue, action “Ducking: hook the faders to the ducking curve”
  (digital mixers and sound cards with faders). You choose section and channels, the **normal level** and the
  **reduction** in dB: while the cue is active the faders stay at the normal level and go down by the reduction
  when the ducking acts, following attack, hold and release (at most 25 updates per second). STOP unhooks the
  faders and brings them back to the normal level. The ducking input just has to be configured: “Enable cue
  ducking” is not needed.
- In redundancy each instance listens to its own input.

### Preview (headphones)

- **Audio › Audio, OSC and MIDI › Preview**: “Enable preview”, the **card** and the **2 channels** (left and
  right) of the operator's headphones. It can be another card or two free channels of the same one (“Project
  default card” = the one chosen at the top as default card).
- **PFL button**: the list has the **PFL** column (it appears only with the preview on) and in the GRID a **PFL**
  button inside the tile, at the top right. A click sends the audio or video cue or the **group** (with all its
  cues) to the headphones instead of the show outputs; another click brings it back to the outputs. Clicking the
  button does not start the cue and does not move the playhead. It can also be used while the cue is playing.
  Solid blue button = on; blue border = the cue is in preview because its group is; grey = off. The audio goes
  in stereo (mono on both sides; more channels alternating left/right).
- Next to the master volume appears the **preview volume** (double-click = 0 dB): the master volume and the
  Master ducking do not touch the preview.
- In the active cues panel the cues in preview carry the blue **PFL** label.
- Video with the “System player” cannot go to the headphones: in preview its audio is silent.

### Audio buffer and “underruns”

An *underrun* is a small gap in the audio: the card asked for the next block before the computer had it ready
(it happens mostly with video on the output or with a busy computer). In **Audio › Audio, OSC and MIDI › Audio › Audio buffer** you
choose the size: *Minimum latency* 128 samples (~12 ms), *Very low latency* 256 (~25 ms), *Low latency* 512 (~50 ms),
*Normal* 1024 (~120 ms, default), *Safe* 2048 (~250 ms), *Maximum safety* 4096 (~500 ms). The first number is the
block that Cuevivo computes each time, the second the queue in front of the card (the card's latency shown in
Diagnostics): the queue absorbs momentary slowdowns of the computer and is also the delay between GO and sound.
128 and 256 are for fast, idle computers, preferably with the card used directly or through PipeWire;
**Help › Diagnostics › Performance** tells which one this computer can handle. A bigger buffer removes the gaps; in exchange a cue is heard a few tenths of a
second after GO. If there were gaps in the last 10 seconds, the status bar shows it in yellow with their number.
The “ALSA lib … underrun occurred” messages are no longer written to the terminal (Cuevivo counts them); to see
them again: `CUEVIVO_ALSA_MESSAGES=1 cuevivo`. With PipeWire it is better to use the “pipewire” or “default”
card instead of direct access (hw:), which is more sensitive to delays.

### Diagnostics

**Help › Diagnostics…** opens a window updated twice a second: **CPU** load of Cuevivo and of the system (load
average and peak memory where available); for every **sound card** the audio buffer (block size in samples and
milliseconds, latency reported by the card), the **time needed to compute each block** (average and maximum, also as a
percentage of the block's duration: near 100 % the audio starts to drop out) and the **underruns**; the active voices
and effect buses; the **video output** (size, frames per second, average and maximum drawing time, visible layers,
preloaded videos); and the **log** of errors and messages of the audio and video engines. **Reset XRUNs** sets the
underrun counters of all cards back to zero (and clears the warning in the status bar), e.g. after changing buffer or
card. The **State** tab also shows the loaded audio files (how many,
megabytes in memory and read from the disk cache) and the **video engine** in use (with its graphics API). The **GPU** row says whether the
graphics card is used and which model it is: *in use* (GPU engine: video and frame conversion; classic OpenGL engine:
only to display the image), *not used* (raster engine, with the model of the card that is present), or *no real GPU*
when OpenGL is emulated by the processor (e.g. Mesa llvmpipe in a virtual machine or without drivers), shown in red. “Reset maxima” and
“Copy to clipboard” (useful to send a report). The State tab also shows the **installation ID** (the anonymous
code sent with the version check). **Send to the author…** sends the summary to the author through the website
(`inbox.php`, in a background thread): you describe the problem, optionally give name and email (remembered), and
the text that will be sent is shown and can be edited before sending (remove file names or anything else you do
not want to share); the site replies with the number of the message, or with its error.

The State tab also analyses the **files** — never their names or paths, only the cue number and the technical
data:
- **System**: processor model and **power** (mains or battery, Windows power plan).
- **Files playing**, for every running audio, video, image or PDF cue: container, duration, size and bitrate;
  the **disk** it is read from (internal SSD, internal hard disk, USB stick or disk, SD card, network, with the
  file system); for videos resolution, frame rate, codec and profile, pixel format, bitrate, HDR, interlacing,
  rotation; the audio format; **decoding** (frames on the graphics card = hardware decoding, or in normal
  memory), warnings for formats that are heavy or rarely decoded in hardware (ProRes, 4:2:2, 10-bit, AV1, more
  than Full HD or 30 fps…), the **frames received** per second against those of the file, and the **video /
  audio sync** (offset, jumps, playback speed).
- **Files in memory**: decoded audio (how many files, from which disk, MB in memory and from the disk cache),
  preloaded videos (ready, hardware decoding) and video thumbnails (ready, in progress with percentage).
- **Frame conversions in the GUI** (previews, classic engine) per second with their cost, and the latest
  messages of the video decoder from Qt (hardware decoder found or not).

Video sync: with the audio in Cuevivo's engine the audio is the clock. Small offsets are recovered by playing the
picture up to 8 % faster or slower (not noticeable) instead of jumping; only offsets over a second make the
picture jump, and if repeated jumps do not help (decoding slower than the video) Cuevivo stops jumping for a while
and says so, instead of making it worse. Previews convert a video at most 12 times a second (the output is not
affected), and video thumbnails are made at the lowest priority with one thread: the circle after “File
duration” in the Times and loop tab shows their progress (quick thumbnails in yellow, then exact ones in blue).

**Real-time audio.** The thread that computes the audio blocks raises its own priority at the first block, and the
**Audio thread** row of each card says what it got: on Linux *real time (SCHED_FIFO)* if the user may use it,
otherwise *high priority (nice)* or *normal*; on Windows MMCSS “Pro Audio”; on macOS the CoreAudio thread is already
real time. To allow real time on Linux, add the user to the `audio` group and give the group the right, e.g. a file
`/etc/security/limits.d/audio.conf` with `@audio - rtprio 95` and `@audio - memlock unlimited`, then log out and in
again. After a show is opened, Python's **garbage collector** frees the previous show and *freezes* the objects of the
new one, so the collections during the show don't examine them again and stay short; the **Garbage collector** row
shows how many objects are frozen, how many collections happened and the longest pause (red when it gets close to the
card's latency, the audio already queued). The interpreter also hands over to the audio thread more often (every
2 ms instead of 5).

The **Performance** tab runs a short built-in benchmark on this computer (about 5 seconds; better with the show open
and no cue playing): **timing accuracy** of the system (a thread woken every 2 ms: median, 99th percentile, worst
case), the **cost of the audio mixer** (one voice, one voice with gate + EQ + compressor, one bus with reverb, measured
with the real engine), the **video** cost with the classic engine (conversion of a Full HD frame and QPainter
drawing: on the GPU these steps don't use the processor) and the **disk read speed** of the audio cache. At the end
it suggests the **audio buffer** (the smallest one that leaves at least twice the needed time, and whose queue holds the
highest real peak of the mixer seen so far with a 50 % margin; the matching Settings entry is named) and estimates how many
voices with an effect rack can play together. The last result is kept and included in “Copy to clipboard”.

### Effects: cue racks and effect buses

Cuevivo has its own built-in audio effects (written in numpy + scipy, identical on Linux, Windows and macOS; no
external plugins): **gate**, **parametric EQ** (5 bands — bell, low shelf, high shelf — plus Butterworth high-pass
and low-pass at 12 or 24 dB/octave, with the response curve), **compressor** (threshold, ratio, soft knee, attack,
release, make-up gain), **delay** (time, feedback with high-/low-pass filters, ping-pong, **pitch**, dry/wet) and
**reverb** (feedback-delay network: decay time T60, pre-delay, size, high damping, stereo width, dry/wet).

**Delay with pitch.** *Pitch per repeat* (±12 semitones, 0.1 steps) puts a pitch shifter inside the delay's
feedback: every repeat is shifted again, so with +2 the echoes go up a tone each time (+2, +4, +6…), with a negative
value they go down; the high-/low-pass filters in the feedback keep the repeats from getting harsh. With **“Pitch on
the output only”** the shift is applied to the delay's output instead (all repeats shifted by the same amount, no
accumulation). *Pitch window* (20–120 ms) is the grain of the shifter: short = more precise attacks, long = smoother
on sustained sounds. The repeat time does not change (the shifter's latency is compensated). The pitch is a numeric
parameter, so a **Bus control** cue can fade it (e.g. from 0 to +12 in 20 s for an echo that keeps rising) and it is
saved in the bus presets. Example: physical input (microphone) → bus with delay, pitch per repeat +1, feedback 70 %;
send only the effect to the PA.

- **Cue rack** (inspector › **Effects** tab, audio and video cues): gate, EQ and compressor in the order you choose
  (drag to reorder, tick to switch on/off, “+ Effect”, “Remove”). They work **before** the cue's volume, curve and
  fades. Every effect is adjusted in its own **floating window** (double-click, or “Adjust…”) that stays above
  Cuevivo; changes apply at once, also while the cue is playing. In the **EQ** window the band points on the
  response curve can be **dragged with the mouse** (frequency and gain; Shift = gain only) and the **wheel** over a
  point widens or narrows the band (Q); behind the curve an **RTA** shows the spectrum of the EQ's input (1/6
  octave). **Gate** and **compressor** show their **transfer curve** (input → output level, with threshold, knee
  and the current working point) and the **input, gain-reduction and output meters**.
- **Effect buses** (Audio › **Effect buses (reverb, delay…)…**, or “Effect buses…” in the Effects tab): each bus
  has a name, a sound card, a return level and mute, its own **rack** (gate, EQ, compressor, **delay** and
  **reverb**) and an **output matrix** like the cues' (stereo bus L/R × card outputs).
- **Sends**: in the Effects tab each cue sends part of its sound to the buses with a **horizontal fader** per bus
  (fader travel: 0 dB at three quarters, finer resolution near the top, all the way left = *spenta/off*; the value
  can also be typed in the box next to it; double-click on the fader = 0 dB) (level, *spenta/off* = no send;
  **pre** = independent of the cue's volume and fades, otherwise it follows them). One reverb serves many cues and
  its **tail keeps ringing naturally** after a cue ends. **STOP with nothing playing** (a second Esc) also silences
  the bus tails. A bus that receives nothing and has finished its tail does not use the CPU.
- **Bus sources**: the buses window lists the **cues that send to the bus**, each with a **trim** (dB) applied by
  the bus on top of the cue's send level, and the bus can also take a **physical input** (microphone or line of a
  sound card: device, channel L and R — R = 0 for mono — and its **trim**). Every source has a **meter** (L/R bars,
  −60…0 dBFS, peak value on the side): for a cue it shows what reaches the bus after send level and trim (“—” when
  the cue is not playing), for the physical input the level of the input. Mind the latency of
  a live input through the computer (tens of milliseconds, more with PipeWire or a large buffer): use it for the
  effect only (e.g. a microphone into the reverb) and leave the dry signal to the mixing desk.
- **Presets**: the cue's audio presets also save its **rack and sends** (and “Change preset” cues apply them: the
  numeric parameters of the effects — gains, frequencies, thresholds… — and the sends fade over the transition
  time; on/off switches and effects added or removed by the preset change at once);
  each bus has its own **presets** (rack, matrix, level, mute, trims, physical input) in its window, and “Change
  preset” and **Bus control** cues change buses during the show (see “Cue types”). When a cue has changed a bus
  live, the buses window says so and shows the **values in use** (also in the effect windows, which follow a fade
  while it runs); a change made there applies at once and is saved in the show, while the other values set by the
  cue stay as they are. “Restore” goes back to the saved values. In the buses window and in the effect windows the
  **Space bar is GO** (and Esc, F7, F8 work as in the main window), even when a checkbox or button has the focus.
  Likewise the send faders in a cue's Effects tab show the sends in use while a “Change preset” or audio keyframes
  change them, and moving a fader then changes the playing cue too. Every Bus control cue writes in **Help › Diagnostics** what it changed
  (e.g. “Bus control '2 BC' → bus “Delay” in 3 s: Delay: feedback 35 → 85”); if the cue refers to effects that the
  bus no longer has (removed or re-created after preparing the cue) the log and the cue's inspector say so. “Apply” on a cue preset also updates the rack and
  sends shown in the Effects tab.
- Buses are part of the show settings: they are saved with the show, follow undo/redo and go to secondary instances
  that copy the settings. A bus plays on the card chosen for it; cues send to it only from the same card.
- Requires the `scipy` library (included in the AppImage and in the installers; `pip install scipy` otherwise):
  without it the effects are shown with a warning and the sound passes through unchanged.

## Normalize (LUFS)

The **Normalize** menu helps all the cues play at the same perceived loudness.

- **Normalize cue volume (LUFS)…** lists every cue with audio (audio and video cues, all lists). Tick the ones to
  analyse and press **Analyze selected**: the integrated loudness (ITU-R BS.1770-4 / EBU R128: K-weighting, 400 ms
  blocks, absolute and relative gates — same result as ffmpeg's `ebur128`) of the stretch between IN and OUT is
  measured in the background, together with the sample peak. Mono files are measured as dual mono (they normally go
  to left and right). With the **target** (e.g. −14 LUFS for music streaming, −16 podcasts, −23 broadcast) each cue
  shows its **correction** (e.g. cue 1 −2.0 dB, cue 2 +3.0 dB), its current **OUT TRIM** and the **new OUT TRIM**.
  The correction goes into the cue's **OUT TRIM** (the knob in the Audio tab, next to the matrix), not into its
  Volume: a cue deliberately set 3 dB lower stays 3 dB below the others, and presets, keyframes and “Change preset”
  cues are not touched. Before applying, the **new OUT TRIM** of each cue can be fine-tuned with the **mouse
  wheel** over its cell (±0.5 dB, Shift ±0.1; double-click = back to the computed value). After the analysis the
  selection can be changed: **Apply OUT TRIM to selected** sets the new OUT TRIM of the ticked cues. Applying twice
  does nothing more; changing the target afterwards applies only the difference. A ⚠ marks a cue that would exceed
  +24 dB or whose expected peak (with Volume and OUT TRIM) goes above −1 dBFS. Undo works as for any other change.
  The measure includes the cue's **input gain**. A normalized cue remembers what was measured: if its file, IN/OUT or
  input gain change afterwards, the Audio tab shows **⚠ Renormalize** under the OUT TRIM knob (and the status bar says
  so once); the button opens Normalize with that cue ticked.
- **Real-time LUFS meter…** measures a cue while it plays, in the style of Youlean Loudness Meter: momentary
  (400 ms), short term (3 s), integrated, loudness range (LRA), peak and the difference from the target, with a
  history graph (short term as coloured area — green on target, blue below, yellow/red above — and momentary as a
  line) and M/S bars. A selector chooses the cue; with **Follow the playing cue** (on by default) the meter moves by
  itself to the cue that is playing when the chosen one is stopped, or it can follow the cue selected in the list.
  It measures the cue's sound after its volume, curve, fades and OUT TRIM, before the matrix and the master. “Reset at every start” clears
  the integrated value when the cue starts again.

## Markers

All the markers of a cue are visible everywhere, with the same colours: IN (green), OUT (red), loop (yellow, with
the repetitions), fade in/out (ramps and dashed lines), volume curve points (pink), opacity points (yellow squares), user markers (cyan), image keyframes (orange ◆)
and audio keyframes (light blue ◆; hollow = “base”).

- **Waveform** (“Times and loop” tab): IN/OUT, loop, fades, curve and also the keyframes, placed at the
  file position (a keyframe that falls in a loop repetition is marked as such).
- **While the cue plays** markers can be added (**M** with the waveform selected: at the point being played) and
  dragged. Right-click on a marker (or anywhere on the waveform) › **▶ Restart from here**: the cue plays from that
  point — it jumps there if it is playing, jumps and resumes if it is paused, starts from there if it is stopped;
  the other cues keep playing. **Jumps don't fire the markers they skip** (forwards or backwards: a “Call cue” or
  “Stop cue” marker between the old and the new point does nothing), while a marker exactly at the arrival point
  does. The state of the **Recall Preset** markers is rebuilt as if the cue had played up to there: the last
  preset marker already passed applies at once (with what is left of its fade), and jumping back before every
  preset marker returns to the cue's own values. The same holds when an instance aligns to the master
  (redundancy).
- **Marker actions** (column “Action” of the marker list): **Recall Preset**, **Call Cue**, **Stop Cue**,
  **Pause Cue** (the cue stops at the marker) and **Pause Cue and go to marker** (the cue moves to the chosen
  marker of the same cue and stops there; the destination marker's own action — Recall Preset, Call Cue, Stop
  Cue — runs once, when the cue resumes) and **Go to marker** (the same jump without stopping: the cue goes on
  playing from the chosen marker, whose own action — Recall Preset, Call Cue, Stop Cue or Pause Cue — runs at
  once; a “Go to marker” on the destination does not fire, so two markers pointing at each other cannot bounce
  forever). Marker times are shown as minutes:seconds (seconds can be typed
  too). A
  paused cue resumes either with its **▶ in the Active cues** panel, or — with “resumes with the main GO” — with
  the **main GO**: while the cue is held, GO resumes it instead of sending the next cue (the standby shows
  “⏸ cue: GO = resume”); while the cue plays, GO sends the next cue as usual. The ▶ in the Active cues panel
  resumes it in both cases.
- **Moving the playback**: the white play line of the waveform can be dragged while the cue plays, like the cursor
  of the Active cues bars: the cue is suspended while dragging and resumes from the new point on release (the
  Active cues bar also shows the absolute file time, “⇥ 01:23.4 · file 01:33.40”).
- **Progress bars** during playback (“Status” column and “Active cues” panel): real cue time with the loop
  unrolled into its repetitions, fade ramps, curve, keyframes and the user markers (light-blue dots on the top
  edge); with an infinite loop the cursor runs inside
  the loop region. Hovering a marker shows its description.

## Network video projectors

**Devices › Projectors…**: list of projectors with name, driver, IP, port and credentials; “Test connection”
reads the state (power, shutter, input). **🔍 Search for projectors on the network** finds the PJLink projectors
of the local networks (PJLink class 2 search, plus the projectors with port 4352 open), with their name when
no password is needed: tick the ones to add (driver PJLink; then set name and password). **Projector** cues choose a projector and an action; commands run in one
thread per projector (in order, without blocking the show) and the result appears in the status bar. “Send now”
tries them from the inspector.

### “Projectors” panel (direct control)

If at least one projector is configured, the **📽 Projectors ▾** button appears at the top, next to the master
volume: it opens (and closes) a drop-down panel with a box for each projector, with **all the commands its
driver/plugin provides**:
- power on / off (power off asks for confirmation), close / open shutter, freeze, input;
- lens: zoom, focus, horizontal and vertical shift with speed and steps; **holding** a button keeps the movement
  going (repetitions do not pile up if the projector is slow to answer);
- lens memory, model-specific actions (e.g. “Lens: home position” on Panasonic), free command, **Read status**;
- with several projectors, the **All** row: close / open all shutters, read all states.

Under each box appears the result of the last command (green = done, red = error). Even with the panel in front,
Space = GO, Esc = STOP ALL, F7 and F8 stay active; it closes with ✕ or by pressing the button again. The panel also
opens and closes with **F9** or from **Devices › Projector panel** (with no projectors configured it opens their
configuration).

### 4-corner geometric correction

For projectors whose plugin supports it, the “Projectors” panel shows the **▸ 4-corner correction** section: for
each corner (top left, top right, bottom left, bottom right) an X and Y offset in projector units. Each change
(arrows, wheel, typing) is sent **immediately**, in real time: holding an arrow the projector follows the value; if
it is still busy with the previous command it directly receives the latest value (no queue, no growing delay). The
first send turns on the projector's “corner correction” mode; **Read** loads the current values, **Reset** brings
everything back to 0, **Send all** sends the 8 values again, **Disable** turns the correction off. “Values for
cue” contains the 8 numbers to paste into a Projector cue with the action **4-corner correction: set**, which
recalls them during the show (e.g. to switch from one set to another).

- **Panasonic PT-MZ880/MZ882**: `VXX:GMMI0=+00010` (geometry = CORNER CORRECTION), `VXX:GMFI1…4` vertical and
  `GMFI6…9` horizontal; pixels, 0…480 horizontally and 0…300 vertically towards the inside (values for the WUXGA
  models). Read with `QVX:GMFIn`.
- **Optoma ZU506T**: horizontal and vertical keystone (`~XX65` / `~XX66`, −40…40) as model actions; 4 corners with
  `~XX58` + index 1…8, 0…120 / 0…80 towards the inside. ⚠ The 4-corner syntax is not documented for the 506
  series (it comes from the documents of other Optoma ZU series): if the projector answers “F” the
  `CORNER_FORMAT` line of the plugin must be corrected.

Common actions: power on / off, shutter close / open, input, freeze, zoom, focus, horizontal and vertical shift
(direction, steps, speed), lens memory, free command, plus the specific actions of each driver. Each driver shows
only the actions the projector supports.

| Driver | Protocol | Supports |
|---|---|---|
| **PJLink** (built in, any brand) | TCP 4352, MD5 password | power, input (PJLink codes 11…59), shutter = AV mute, free command |
| **Panasonic PT-MZ880 / MZ882** (plugin) | TCP 1024, NTCONTROL with MD5 hash user:password | power, shutter (OSH), HDMI 1/2, DIGITAL LINK, COMPUTER inputs, freeze, zoom/focus/shift at 3 speeds, lens home position. No lens memory on these models |
| **Optoma ZU506T / ZH506 / ZW506** (plugin) | telnet TCP 23, `~ID…` commands | power, shutter = AV mute, inputs, freeze. **Manual** lens: zoom, focus and shift cannot be controlled |

**Plugins**: a `.py` file with a class derived from `ProjectorDriver` in `~/.local/share/cuevivo/plugins/` adds a
driver (guide and example in `cuevivo/plugins/LEGGIMI_PLUGIN.md`); “Reload plugins” loads it without
restarting. Faulty plugins are reported and ignored.

**To be checked on real projectors**: the drivers are written from the protocol documentation and tested with
simulators. Some codes are marked “to be checked” (Optoma inputs beyond HDMI 1/2 and VGA 1; mapping of the
Panasonic lens axes LNSI2…5): if the projector answers with an error, correct the table in the plugin file. To
control the projector while it is off, network standby must be enabled in its menu.

## Video output and 4-corner correction

Diagnostics shows, for the output window, also the nominal frame rate (the screen refresh rate).

**Video output** menu: choice of screen (by default the last one, i.e. the projector), full screen,
**4-corner geometry** (Ctrl+G): drag the corners in the editor or directly on the output window, with a test grid,
numeric values and keyboard nudge (1–4 = corner, arrows, Shift ×10). The correction is a perspective
transformation applied to all layers, saved in the show.

**The chosen screen is recognised by what it is, not by its place in the list**: the show saves its manufacturer,
model and serial number (read from the EDID), the port (HDMI-1, DP-2…) and its size, so the output finds the same
projector even if the screens come up in a different order or the cable goes into another port. With two identical
projectors without a serial number the port decides. If the chosen screen is not connected, the output goes to the
last screen (windowed if only the control screen is left), the menu shows which one is missing and the Diagnostics
log says so once. **Screens connected or unplugged while Cuevivo is open** are written in the log and the visible
output moves at once: back onto the projector when it comes back, off it when it goes away. Shows saved before this
version keep using the position until a screen is chosen again.

### Video engine (GPU or classic)

**Video output › Video engine** chooses how the output is drawn:

- **Automatic (GPU, raster fallback)** — default. Uses the **GPU engine (Qt Quick)** when a graphics card is
  available: decoded frames go straight to the GPU (no conversion to RGB on the processor, no QPainter), and crop,
  position, scale, rotation, perspective and 4-corner correction become one matrix per layer. Images and text are
  uploaded once as textures. The result is the same as the classic engine.
- **Classic with OpenGL (QPainter)** — the previous engine: every frame is converted and drawn by the processor,
  then shown through OpenGL.
- **Raster (CPU only)** — everything on the processor, for computers without working graphics drivers.

If the GPU is not available (no OpenGL, a virtual or remote screen, Qt Quick on the software renderer) Cuevivo
**falls back automatically** to the classic engine and writes a line in the diagnostics log; the show is not
interrupted. `CUEVIVO_VIDEO_ENGINE=quick|gl|raster` forces an engine from the command line. The engine in use and
its graphics API (OpenGL, Vulkan, Metal, Direct3D) are shown in **Help › Diagnostics**.

**Previews on slow computers.** The previews in the control window (output preview, inspector) need each video
frame converted to an image on the processor: a video is converted at most 12 times a second, and less on a
computer where a conversion is expensive (at most 4 % of the time of the control window). The **Moving video**
button above the output preview (also **Video output › Moving video in previews**) turns that off: the previews show
one frame every 2 seconds and the output video does not change. The choice is remembered.

With the GPU engine, transformations (crop, position, scale, rotation, perspective, 4 corners) cost practically
nothing: they are part of the same drawing on the graphics card. A **mask** adds one extra pass on the graphics card
per masked layer; its shape is computed by the processor only when it changes. With the classic engines everything
is done by the processor on every frame (a rotation or a mask costs a few milliseconds per Full HD frame).

### Preloaded videos (immediate start and loops without waiting)

Opening a big video (and jumping to the IN point) can take from a few tenths of a second to a few seconds. With
**“Preload”** (video cue inspector, next to the loop; on by default) Cuevivo keeps the video **ready in
advance**: file open and paused on the first frame to show. On GO it starts immediately.

- The videos kept ready are those **near the playhead** of each list (the standby cue and the next 3), then
  those of the **visible GRID page**, then the others, up to **8** videos together. They are opened one at a
  time, so as not to slow down the cues that are playing.
- In **loops** a second player waits, paused at the loop start: at the repetition it switches from one to the
  other without seeking in the file, then the first one repositions itself for the next repetition. It applies to
  loops of at least 1 second.
- Each ready video takes a decoder and some memory: with many 4K videos turn “Preload” off for those that do not
  need it, or turn it all off from **Video output › Preload videos**.
- The video's audio (Cuevivo engine) is already decoded when the show is opened (in the audio disk cache, see the
  technical notes).

## Live video inputs

**Devices › Video inputs** has **Video inputs…** (the window below), one submenu per input of the show to switch
its device on the fly (the format keeps the closest resolution) and **New input** with every connected device.
**Video input** cues choose one of the inputs.

- **Device**: any UVC capture card or webcam, through the system's own video capture (V4L2 on Linux, Media
  Foundation on Windows, AVFoundation on macOS — there the camera permission is asked the first time), recognised
  by its identity and then by its name (same card on another USB port). **Test bars (no capture card)** is an
  internal source (colour bars, moving bar and clock) to program without hardware. ↻ reads the connected devices
  again; a card unplugged and plugged back is picked up again by itself, also while the cue plays.
- **Network stream (RTSP, SRT, RTMP…)**: instead of a card, the **address** of a stream —
  `rtsp://user:password@192.168.1.64:554/stream1` from an IP camera, a PTZ camera, an encoder, OBS (RTSP server
  plugin) or a phone app; also `srt://`, `rtmp://`, `udp://`, `http(s)://`. It is read by ffmpeg (included in the
  packages) in a separate process with minimal buffering: the latency is the camera's and the network's (tens of
  milliseconds on a local network; Qt's own player added almost a second). **Transport** (RTSP only): TCP
  (default, no corrupted pictures), UDP (slightly lower latency on a clean network) or automatic. **Stream audio**
  is offered as the input's audio device and goes into the mixer like the audio of a card. If the stream stops or
  cannot be reached, the error is shown (without the password) and Cuevivo retries every few seconds by itself;
  the password never appears in Diagnostics, menus or messages. A **video file** chosen with **…** loops at real
  speed like a camera: handy to program and test without one.
- **Format**: resolution, frame rate and pixel type as declared by the card. MJPEG is compressed (USB 2: needed
  above 720p) and costs CPU and a little latency for decoding; YUYV / NV12 are uncompressed (USB 3 for high
  resolutions) and cost almost nothing.
- **Input audio**: the audio device of the card (or any other input) with its channels: it goes into the mixer like
  an audio cue (device and matrix in the cue's Audio tab, effects, sends, ducking, fades, MIDI fader).
- **Lip sync**: the video almost always arrives after the audio, so the audio is delayed by **Audio delay**, plus
  **Display delay** (the projector's own processing, that a measurement cannot see).
- **Measure latency…** (loop calibration): connect the video output (or the video mixer output, as in the show) to
  the card input and the audio output to the audio input; Cuevivo sends six white flashes with a beep and measures
  when they come back. The result — video latency, audio latency plus the live-input queue, their difference and
  the spread — sets the audio delay automatically (it can still be changed by hand). If the audio turns out to
  arrive after the video, the window says so: delaying the audio cannot fix that.
- The preview shows the input with the **real frame rate**, the frames lost and the **internal latency** (from the
  arrival of a frame to its drawing on the output, measured continuously on both the classic and the GPU output),
  also shown in the cue's **Input** tab.
- Changes apply at once (preview, running cues); Cancel puts back the inputs as they were.
- **Each card in its own thread**: the camera is created in a thread of its own with its own event loop, so even
  the backends that read the card from the thread where it was created (Qt's V4L2 on Linux reads it with a socket
  notifier: before, that was the interface thread) do it there, and a busy interface no longer makes the card lose
  frames. If nothing arrives within four seconds the card is reopened in the interface thread (fallback, shown in
  Diagnostics); `CUEVIVO_CAMERA_GUI_THREAD=1` always uses the interface thread.
- **The output keeps its pace**: frames arrive in Qt Multimedia's thread and only the latest one is kept; MJPEG
  decoding (and the conversion to an image for the classic output and for previews) happens in a thread of the
  input, again keeping only the latest. If the input is faster than the output or the decoding, input frames are
  **dropped** (counted as “dropped”), never output frames or the interface. The harmless libjpeg warnings of many
  cheap USB cards (“Corrupt JPEG data: N extraneous bytes before marker 0xd9”: padding after every frame) are
  silenced.
- **MJPEG and the audio**: Qt's JPEG decoder keeps Python's interpreter lock for the whole decoding (tens of ms
  per 1080p frame), so the audio thread would wait and need a larger buffer. Cuevivo decodes MJPEG with
  **Pillow**, which releases it: the audio buffer does not need to change when a camera is opened. Without Pillow
  Qt is used and Diagnostics says so. The classic output draws every frame with the processor from Python, which
  also makes the audio wait: with live inputs prefer the GPU output.
- Previews (output preview of the main window, Video / Image and Mask tabs, Video inputs window) use a small copy
  of the frame prepared in the input thread at most ten times a second, never the full frame.
- **Help › Diagnostics** has a **Video inputs** section: real fps (counted over 2 s as they arrive from the card)
  against the nominal ones, lost frames (gaps longer than 1.8 times the typical interval: e.g. webcams halving
  their frame rate in low light) and dropped ones, who is using the input (cues, Video / Image tab, Video inputs
  window, latency measurement), whether frames arrive in the card's own thread or in the interface thread (then a busy
  interface makes the card lose frames) or in a Qt Multimedia thread, conversion/decoding time per frame and
  decoder, internal latency and the input audio buffer (queue, device latency,
  lip-sync delay).

**Video input cue**: Input tab (which input, “also play the input's audio”, fade in/out, duration — “until
stopped” by default — and the live state), Audio, Effects, Video / Image and Mask tabs as for video cues. Pause
freezes the picture on the last frame and silences the audio. A card is opened once even if several cues use it
(each cue gets all the audio), and stays open a moment after the last cue stops, because opening it again takes up
to a second; while the Video / Image tab of a Video input cue is visible the card stays open, so crop and position
are edited on the live picture.

Cost: with MJPEG the decoding takes roughly 5–25% of a CPU core at 1080p (more at 60 fps), with uncompressed
formats almost nothing; on the GPU output the frame goes to the graphics card without conversion, on the classic
output every frame is converted and drawn by the processor. Memory: a few frames of the driver and of Qt (tens of
MB at 1080p).

## Digital mixers

**Devices › Mixers…**: list of mixers, with **🔍 Search for mixers on the network**, which finds on its own:
- **Behringer X32 / Midas M32** — OSC on UDP 10023 (answer to “/xinfo”: name, model, firmware);
- **Behringer WING** — “WING?” on UDP 2222, OSC commands on 2223;
- **Behringer X Air XR12 / XR16 / XR18, Midas MR18** — “/xinfo” on UDP 10024 (the model too);
- **Soundcraft Ui12 / Ui16** — scan of port 80 and recognition of the mixer's web page;
- **Allen & Heath Qu and SQ** — MIDI over TCP 51325 (scan of the /24 network and recognition of model and MIDI
  channel).

A mixer found is added with a double-click. “Test connection” checks the link.

| Mixer | Connection | Mute | Fader |
|---|---|---|---|
| X32 / M32 | OSC UDP 10023 | 32 channels, 8 aux in, 8 FX returns, 16 mix buses (aux), 6 matrices, master, 8 DCAs, 6 mute groups | all except mute groups |
| WING | OSC UDP 2223 | 40 channels, 8 aux in, 16 buses, 4 mains, 8 matrices, 16 DCAs, 8 mute groups | all except mute groups |
| X Air XR18 / MR18, XR16, XR12 | OSC UDP 10024 | 16 / 14 / 10 channels, aux in, 4 FX returns, 6 buses, 4 FX sends, LR, 4 DCAs, 4 mute groups | all except mute groups |
| Soundcraft Ui16 / Ui12 | WebSocket port 80 | 12 / 8 inputs, line in 1–2, USB player 1–2, FX 1–4, 4 / 2 aux, master (= MUTE ALL), 6 mute groups | all except mute groups |
| Qu-16/24/32, Pac, SB | MIDI TCP 51325 | inputs, ST 1–3, FX returns and sends, 7 mixes, LR, groups and matrices (not Qu-16), 4 DCAs, 4 mute groups | inputs, ST, FX returns, FX sends, mixes, LR, groups, matrices, DCAs |
| SQ-5/6/7 | MIDI TCP 51325 | 48 inputs, 12 groups, 8 FX returns, 12 aux, 4 FX sends, 3 matrices, LR, 8 DCAs, 8 mute groups | inputs and groups (send to LR), aux, FX sends, matrices, LR, DCAs |
| Yamaha 01V96 (i, VCM) | MIDI (SysEx Parameter Change) | 32 channels, 8 aux, 8 buses, stereo | the same |
| Yamaha 02R96 | MIDI, **to be checked** | 56 channels, 8 aux, 8 buses, stereo | the same |
| Yamaha 01V (original) | MIDI Control Change (initial table) | 12 channels, 2 stereo (13-14, 15-16), 2 returns, 4 aux, 4 buses, 2 effects, ST OUT | the same |
| Yamaha 02R (original) | MIDI Control Change (“02R” map) | 16 MIC, 4 stereo LINE, 2 EFF, ST MASTER | the same + aux 1–8 and bus 1–8 (faders only) |

Notes: **X Air** and **Soundcraft Ui** follow protocols that are not officially documented (community OSC table for
X Air; open source library “soundcraft-ui-connection” for Ui): the number of channels per model comes from the
specifications and must be checked, like the commands, before the show. On the **Qu** and the **SQ** the mixer's
MIDI channel must be set (the search detects it); on the SQ the “NRPN Fader Law” must match the mixer's
(recommended *linear*, exact conversion). The **Yamaha** mixers are connected through a MIDI interface: “MIDI
output → mixer” to control and “MIDI input ← mixer” to read the levels; on the mixer “Parameter Change” Rx (and Tx)
ON. For the 02R96 the messages are those of the 01V96 family but they have not been checked on a 02R96: try them
before the show. The old **01V** and **02R** are controlled with the Control Changes of the factory table (Control
Change Rx ON on the given MIDI channel): if the table on the mixer has been changed, it must be corrected in the
`yamaha_vintage.py` plugin. The 01V transmits the Control Changes when a fader moves (Tx ON): “Read from the mixer”
uses the last value received, so move the fader on the mixer first. The 02R does not transmit: set the level in
the cue. On these models the dB values are approximate (128-step scale).

### “Mixer” panel (mutes)

With at least one mixer configured the **≣ Mixer ▾** button (or F10) appears at the top: a panel with a tab per
mixer and, for each section, the mute buttons (green = on, red = muted, grey = state not read yet). A click sends
the mute; **Read** (per section) and **Read all** read the state from the mixer.

### “Mixer” cue

- **Mute** (scene): all the sections of the mixer (channels, aux, groups, effects, matrices, master, DCAs, mute
  groups) with a box per element: **red** = force mute, **green** = force on, **grey** = do not touch. Click:
  grey → red → green → grey; right-click: grey; Shift+click: same state on a range. Per section: “all mute”,
  “all on”, “do not touch”, **⟲ Read** (copies the current state of the mixer); **⟲ Read all from the mixer**
  records the whole scene. Cues of previous versions (mute/unmute on section + channels) are converted when
  opened;
- **Fader**: channels chosen with the numbered buttons of the section (click, Shift+click, “All” / “None”): takes a
  fader (channel, aux, group, matrix, master, DCA…) to a level, with an optional **fade** (25 steps per second,
  S curve; it reads the current position first). **⟲ Read from the mixer** records in the cue the level present on
  the mixer at that moment: set the fader on the mixer, press Read, and the cue will bring back that level. STOP
  stops a fade in progress.

**Channel names**: with the mixers that provide them (Behringer X32 / Midas M32, WING, X Air, Soundcraft Ui) the
names are read automatically the first time the mixer panel or a mixer cue is opened, and appear under the number
in the panel buttons, in the cue boxes and in the list (fader cues on a single channel). They are saved in the
show, so they stay visible with the mixer off too; they are read again with “⟲ Channel names” in the cue or with
“Read all” in the panel. Allen & Heath Qu/SQ and Yamaha over MIDI do not provide names. The commands of each mixer
go through a dedicated queue (in order, without blocking the show); the result appears in the status bar. New
mixers are added with a plugin (see `cuevivo/mixer_plugins/LEGGIMI.md`).

## Video switchers (Roland V-8HD, V-1HD, OBS Studio, Blackmagic ATEM Mini)

Video switchers have their own settings, panel and cue type, separate from the mixers.

- **Devices › Video switchers…**: add the switcher (driver “Roland V-8HD” or “Roland V-1HD”), connect it to the
  computer with the USB cable and choose its MIDI port (on Linux check that it appears with `amidi -l`).
  “Test connection” opens the port.
- **◧ Switchers ▾** button at the top (or **F11**, also in the Settings menu): a tab per switcher with all its
  commands grouped (Switching, Transitions, Memories, PinP and keyers, Effects, Video output, Switcher audio).
  Menus, switches and sliders act immediately; commands without a value have a **▶ Run** button.
- **“Video switcher” cue**: choose the switcher and a **list of commands** run in order at GO (e.g. PinP 1 source
  = STILL 2, PinP 1 on air, AUTO to HDMI 3). **+ Add command**, ↑ ↓ to reorder, ✕ to remove, **Send now** to try
  them. The cue list shows the commands in plain words.

Commands:
- **V-8HD** (MIDI channel fixed at 1): **Program (PGM)**, **Preset (PST)** and **AUX** input; **CUT to** /
  **AUTO to** an input (puts it on preset and takes it to air); **CUT** and **AUTO TAKE**; video fader; transition
  type and times (MIX/WIPE, PinP 1/2, DSK); **memories 1–8**; PinP 1/2 on air, source, position, size, zoom; DSK
  on air, source, key level/gain, mix level; SPLIT/VFX A/B on/off and type; OUTPUT FADE; audio level (in dB, from
  the table of the manual) and mute of HDMI 1–8, AUDIO IN and the audio output. PGM/PST/AUX and PinP/DSK on air use
  SysEx (DT1), the rest Control Changes and Program Changes, as in the *V-8HD Reference Manual*.
- **V-1HD** (on the unit: SETUP › MIDI › Rx SOURCE = USB, Rx CHANNEL = the channel set in Cuevivo): **bus A** and
  **bus B** input; **CUT to** / **AUTO to** an input (loads it on the off-air bus and moves the A/B fader: the V-1HD
  has no MIDI command for AUTO, so Cuevivo moves the fader over the **AUTO time**); cut to bus A / B; A/B fader;
  transition type (WIPE, MIX, CUT); memories 1–8; EFFECTS A/B; OUTPUT FADE; FREEZE; audio levels of HDMI 1–4,
  AUDIO IN, MIC and master (raw 0–127 values).

- **OBS Studio** (WebSocket): **obs-websocket 5**, built into OBS 28 and later (Tools › WebSocket Server Settings ›
  “Enable WebSocket server”, port 4455), and **obs-websocket 4.x**, the plugin for **OBS 27** and earlier (usually
  port 4444) or the “4.x Compat” plugin; optional password, entered in Cuevivo too. The protocol is recognised on
  its own (version 5 greets with a Hello, 4.x does not) and the commands are the same; with 4.x the *Cut to*
  command recognises the “Cut” transition by its default name (Cut, Taglio, Schnitt…) and otherwise makes the
  current transition as short as possible. OBS can run on the
  same computer (address `localhost`) or on another one: **🔍 Search for switchers on the network** (in Devices ›
  Video switchers…) tries ports 4455 and 4444 on the local /24 networks and on **this computer** (localhost, IPv4 and IPv6, and
  its own addresses — also with no network connected) and recognises OBS from its answer (version, password
  required or not); OBS on this computer is listed as “OBS on this computer” with address `localhost`. Scenes, sources and inputs are read from OBS and commands refer to
  them **by name**, so cues stay valid if the order changes in OBS (⟲ Read after adding or renaming scenes).
  Commands: **Go to «scene»** (uses the current transition; works with Studio Mode on or off — in Studio Mode it
  puts the scene in preview and runs the transition), **Cut to «scene»** (without transition, then the previous
  transition comes back), **To preview «scene»** and **TAKE** (Studio Mode only), Studio Mode on/off, choice and
  duration of the transition, **source visible** in each scene, **volume** (dB) and **mute** of every audio input,
  **Play / Pause / Stop / Restart** of media sources, **recording** (and pause), **streaming**, **virtual camera**,
  **replay buffer** and saving the replay. The panel also shows the scene **on air**. Unlike the Roland switchers,
  OBS reports its state: the values shown are the real ones (⟲ Read refreshes them).

- **Blackmagic ATEM Mini, Mini Pro / Pro ISO, Mini Extreme / Extreme ISO** (network): connect the ATEM's
  **Ethernet** port to the network (the IP address is set with ATEM Setup over USB). Cuevivo speaks the ATEM
  protocol on **UDP port 9910**, the same as ATEM Software Control (which can stay open); nothing to install.
  **🔍 Search for switchers on the network** finds the ATEMs on the local /24 networks and reads their model; the
  model (“Automatic detection” by default) decides the commands available. Sources are referred to by their ATEM
  number (inputs 1–4 or 1–8, Black, Color Bars, Color 1/2, Media players, SuperSource on the Extreme), with the
  names set in the ATEM. Commands: **Go to «source»** (to preview, then AUTO), **Cut to «source»** (straight to
  program), **To preview «source»**, **CUT** and **AUTO**, transition type (Mix, Dip, Wipe, DVE, Stinger) and Mix
  duration (frames), **Fade to Black** and its duration, **upstream keyers** on air (1, or 4 on the Extreme),
  **DSK 1/2** on air and AUTO, Fairlight **audio** volume (dB) and On / Off / Audio-follow-video of every input,
  microphones and master volume, **macros** stored in the ATEM (and stop), **recording** and **streaming** (Mini Pro
  and Extreme). The panel shows Program, Preview and the real state of keys, FTB, recording and streaming. The
  protocol is not documented by Blackmagic: it is implemented as in the open libraries that have used it for years
  (SKAARHOJ ATEMmax, PyATEMMax, atem-connection); audio volumes are not read back from the ATEM.

The Roland switchers do not report their state: the values shown are the last ones sent by Cuevivo (for the V-1HD,
“CUT to” / “AUTO to” assume the fader starts on bus A). Check the commands on the unit before the show. Shows
saved with a switcher among the mixers are converted when opened (the switcher moves to Video switchers and its
Mixer cues become Video switcher cues). Other switchers can be added as plugins in the mixer plugin folder
(`SWITCHER = True`, see `cuevivo/mixer_plugins/LEGGIMI.md`).

## Secondary instances: master, slave and redundancy

**On the master** (Instances › **Secondary instances…**): “Enable secondary instances”, TCP port
(default 53900; the next port, UDP, is used for discovery) and instance name. Each connection request must be
**accepted** in a confirmation window. For a **slave** the master chooses what it gets: the **whole project** or
**only some lists** (MAIN, PANELs, GRIDs), each as **Control only** (it runs the cues) or **Edit** (it can also change
them). A slave limited to some lists receives only those lists (the MAIN stays empty if it is not among them) and
only their files, and only the active version; its inspector works only on the lists it may edit, and the master
takes from it only the changes to those lists (any other local change is overwritten by the master's next update).
Redundancy always receives the whole project.

**On the other computer**: Instances › **Become slave…**
- search for masters on the network (or address and port typed by hand);
- **Slave** mode (always up-to-date copy of the project, does not run the master's cues) or **Redundancy** (runs
  exactly the same cues triggered by the master);
- **differential** contents (downloads the missing files and updates the different ones, compared by size and
  SHA-1 fingerprint of the start and end of the file) or **full** (downloads everything again);
- **copy all project settings** (sound cards, mixers, projectors, MIDI, OSC…; only the instance and web interface
  settings stay local). A setting **changed on the secondary** (OSC, MIDI, mixers, sound cards… from any settings
  window) becomes **local**: the master no longer updates it and the secondary does not send it back to the master.
  The local settings are listed in *Instances and messages* (Ctrl+M) with **Take back from the master**, which
  restores the master's values and lets the master update them again; the list is kept in the local copy of the
  show, so it survives a restart;
- local folder: the files go there (same folder structure as on the master; files outside the show folder in
  `_esterni/`) together with the copy of the show, which stays usable without the master too.

After synchronisation Cuevivo **reports hardware that differs** from the master's (missing sound cards or cards
with fewer channels, mixers configured differently or ALSA cards not connected, missing MIDI outputs) and colours
in **red** the cues that use it (the reason is in the row's tooltip).

The master also tells the secondaries **what it is doing** (on every change and at least once a second): the
**playhead** of every list follows the master's; on a **slave** the cues running on the master are shown in the
*Status* column (“▶ on master 0:12”); a **redundant** instance does exactly the same as the master — same list on
screen, same playheads, same pauses (Pause all and single cues), and the cues playing on the master **at the point
the master has reached**: when an instance connects as redundancy while the master is already playing, the running
cues start on it straight away from the master's position (audio, video, images, waits, texts); a cue that drifts
by more than 0.3 s is moved back to the master's position; a cue still running here but stopped on the master for
over a second is stopped, and one started on the master but missing here is started at the master's point. Commands
that act on “the list on screen” (a click on a row, next/previous) use the master's list, whatever list the
secondary is showing.

Every **project change** on the master reaches the secondaries immediately (checked every 200 ms), with the new
files downloaded automatically. Updates do not disturb whoever is working on a secondary: unchanged cues are not touched, changed ones are
updated in place, the inspector is not rebuilt and the field being typed in keeps the cursor and its text; while a
secondary has local changes not yet sent, the update waits for them to reach the master. In **redundancy** the master relays every command: GO (local and PANEL ones too),
start/stop/pause of single cues, STOP ALL, playhead, crossfade and crossfader, live levels and opacity, texts and
leaving groups; random groups use the same seed, so they choose the same cues. On the redundant instance local
commands are blocked (the emergency STOP ALL remains) and the editor is read-only. Commands to **external devices** — mixers,
video switchers, projectors, OSC and MIDI output — leave **only from the master**: while a redundant instance is
connected to a live master it does not send them (an **orange** notice above the master volume says so,
“⚠ Redundancy: external commands held”), so devices do not receive everything twice. They start again from the
redundant instance as soon as the master is lost, or when it is promoted or disconnected.

**Secondaries can update the project** (option on the master, Instances › Secondary instances): with the option on the
secondaries' editor is unlocked and each of their changes (cues, lists, settings if copied) reaches the master
within about half a second and from there all the other secondaries. New files added on a secondary are sent to
the master and saved in the `da_slave` folder next to the show (never overwriting existing files). On the master
the show is “modified” until you save it. If two instances change things at the same moment, the last change that
arrives wins. Without the option the secondaries' editor stays locked; in the indicator at the bottom “✎” shows
that editing is allowed.

**Heartbeat**: the master sends one every 100 ms. If a secondary does not hear it for the chosen time (default
500 ms) or the connection drops, the status bar turns red: a click (or Instances › “Leave slave mode”) **promotes**
it: it becomes independent, the running cues continue, and if it has secondary instances enabled it becomes a
master in turn. At the same time a **flashing red band** appears at the top of the window (“⚠ LOST MASTER: … is not
responding”) with **Promote now** and **OK**: it keeps flashing until OK is pressed (if the master comes back it
stops flashing but stays until it is confirmed). With “promote automatically” it does so on its own. At the bottom right the indicator shows
“◉ MASTER · n secondaries” or “◎ REDUNDANCY of …”. “Leave slave mode” is available as soon as the master accepts the
connection, also during the first download. Files are sent in 64 KB blocks on a separate channel, with heartbeats
and redundancy commands always going first, so long transfers on slow networks do not drop the connection.

**Instances and messages** (Instances › “Instances and messages…”, Ctrl+M, or a click on the indicator): the list of
connected instances with their mode and access — on the master each has a **Disconnect** button (the disconnected
instance becomes independent and is told why; it is not a “lost master”, so no promotion and no event triggers) —
and a **messaging** service among all the connected computers and their web interfaces: write to **All** or to a
single instance. A new message appears in the status bar and opens the window. Without connections the messages
stay on this instance (operator and web interface). Note: the connection is not encrypted and the only protection is
the confirmation on the master: use it on the show network.

**Programs connected via OSC** (e.g. Script Follower) follow a master change too: when a secondary is promoted it
tells every program the old master knew to send its OSC commands to the new address (see “OSC and MIDI” and
[OSC_CLIENTS.md](OSC_CLIENTS.md)).

## Web interface

**Instances › WEB control…**: starts a small web server on the chosen port (default
8080). The **Enable web interface** box turns the server on and off immediately (no need to confirm with OK);
while it is off the QR code is greyed out. The server answers on **all the computer's network addresses** (cable, Wi-Fi, USB…): the tab lists them all
with the name of their interface, and the drop-down chooses the one for the **QR code** to frame with the phone
camera (the one of the network the phone is connected to); the other addresses are shown under the QR code, and
when the server starts the status bar lists them all. With “Include the PIN in the QR code” whoever frames it gets
in without typing the PIN. The QR is generated by Cuevivo itself (no extra library). The page shows:
- **GO** (follows “GO on”), the waiting cue with its list, **STOP**, **Pause / Resume**;
- the MAIN and PANEL tabs; tapping a cue puts it in standby in its list; in the PANELs, with “GO on: MAIN”,
  there is the PANEL's **local GO** with its **STOP**;
- the **active cues** with list, progress, elapsed/remaining time, pause and stop per cue;
- the **📽 Projectors** tab (if there are projectors configured and the “Show projector control in the web
  interface” option is on): for each projector the same commands as the “Projectors” panel — power (power off
  asks for confirmation), shutter, freeze, input, lens (holding the movement continues, without piling up
  commands), lens memory, model actions, free command, status — and the real-time **4-corner correction** (− / +
  held down, or the typed value; Read, Reset, Send all, Disable);
- **automatic backup**: the master's page learns the addresses of the web interfaces of its **redundant**
  instances (those with the web interface on; listed at the bottom as “Backup: …”). If the master stops answering,
  after about a second the page moves on its own to the first backup that answers: a red banner (“⚠ … is not
  responding: commands now go to …”, with OK) and a message to the new instance report it, and GO, STOP and the
  other commands go there (with its PIN if different). The pages allow these cross-instance calls (CORS);
- **💬 Messages** (button at the top, with the number of unread messages; the phone vibrates when one arrives): the
  messages that reach this instance, the recipient (All or one instance) and the sender's name, remembered by the
  browser; messages leave as “name (web · instance)”.

It refreshes 3-4 times per second. Turning the web interface off also cuts the pages that are already open. With a **PIN** set the browser asks for it the first time and remembers it.
Without a PIN anyone on the network can control the show: set one on shared networks. The server does not use
HTTPS: it is meant for the show's local network, not for the Internet.

## Fading an OSC value

An **OSC** cue can **fade** a numeric value instead of jumping to it: with a **Fade time** the cue sends a stream of
messages that take the value from the previous one to the cue's, e.g. cue 1 “fader1 = 0.8” and cue 2 “fader1 = 0.3,
fade 5 s” brings the fader from 80 % to 30 % in 5 seconds.

- **Which value**: in a profile command the parameter marked as fading (QLC+ slider level and custom value, MagicQ
  Exec and playback levels; in the profile editor the **Fades** column); with a manual address the **Argument that fades**
  (1 = the first one). Integer values are rounded and sent only when they change; the last message is always
  exactly the cue's value.
- **Where it starts**: from **From** if ticked; otherwise from the last value Cuevivo sent to that address and
  argument (also from another cue, with or without a fade); if Cuevivo has not sent anything there yet, from 0.
- **Curve** (linear or S) and **Messages per second** (30 by default; lower it for devices that cannot take many).
- While fading the cue is active (with its progress); **Stop**, Stop all and Panic leave the value where it is; a
  new OSC cue on the same address takes over from the value reached and the previous fade stops. Pause holds it.

## Profile-based OSC devices (e.g. ChamSys MagicQ)

In **Audio › Audio, OSC and MIDI › OSC › Outgoing OSC devices** you add devices starting from a **profile**: choose the profile, then type the
IP address or use **🔍 Search the network** (for the MagicQ the search uses Art-Net/ArtPoll and puts the consoles
recognised as MagicQ/ChamSys at the top); the OSC port is already the profile's. In an **OSC** cue you choose the
device and the command, with its parameters; below you see the message that will be sent. “Manual” remains
available to type address and arguments by hand.

**ChamSys MagicQ** profile (port 8000; on the console: Setup › View Settings › Network › OSC, console unlocked; not
on MQ40/MQ40N):

| Command | Message |
|---|---|
| GO of a playback | `/pb/N/go 1` |
| GOTO CUE of a playback | `/pb/N/CUE 1` (e.g. `/pb/2/12.5`) |
| Exec (activate / release) | `/exec/PAGE/ITEM 1` · `0` |
| Exec: fader level | `/exec/PAGE/ITEM 0…100` |
| DBO | `/dbo 0` turns blackout on · `/dbo 1` turns it off |
| FLASH key of a playback | `/pb/N/flash 1` pressed · `0` released |
| SWAP state | `/swap 1` swap · `0` add (global in the MagicQ, applies to all flashes) |
| Level, PAUSE, RELEASE of a playback | `/pb/N 0…100`, `/pb/N/pause 1`, `/pb/N/release 1` |
| Remote command | `/rpc "…"` |

Over OSC the MagicQ accepts playbacks 1–10.

**QLC+** profile (port 7700 = OSC input of universe 1, 7701 universe 2…): in QLC+ tick “Input” on the OSC line of
the universe in Inputs/Outputs, then in the Virtual Console widget properties › External input › “Auto detect”
and press “Test” on the Cuevivo OSC cue: QLC+ learns the address. Values go from 0.0 to 1.0 (QLC+ turns them into
0–255).

| Command | Message |
|---|---|
| Button: press / release | `/PATH 1.0` · `/PATH 0.0` |
| Slider / fader: level | `/PATH 0.0…1.0` |
| Cue list: GO (next cue), previous, play/pause, stop | `/LIST/next 1.0`, `/LIST/previous`, `/LIST/play`, `/LIST/stop` |
| Free message | `/PATH value` |

**Profile editor** (same tab, **OSC profiles** under the devices): every profile — supplied (ChamSys MagicQ,
QLC+) or yours — with **New…**, **Edit…**, **Duplicate…**, **Delete**, **Import JSON…** and **Export JSON…**. The
editor has id, name, default port, Art-Net search (names to look for), notes and the commands: id, label,
address and arguments with the parameters in braces (`/pb/{pb}/go`), help, and the parameters (id, label, type
int/float/enum/text, default, min, max, the enum items as `value=text; …`), with an example of the resulting
message. Saving checks the profile (ids, addresses starting with `/`, parameters used in braces that exist…).
Your profiles are JSON files in the program's data folder (`osc_profiles/`); one with the same id as a supplied
profile replaces it (editing a supplied profile saves such a copy). The outgoing devices can be exported and
imported as JSON too (Import JSON… / Export JSON… under their list).

## Profiles and plugins from the website

**Devices › Profiles and plugins from the website…** (also **From the website…** next to “Reload plugins” in
Projectors… and Video switchers…, **Updates from the website…** in Mixers and audio interfaces…, and under the
OSC profiles) lists the OSC profiles and the plugins for projectors, digital mixers / audio interfaces and video
switchers published on `https://www.fantoma.it/cuevivo/repository.php`.

- Filter by category, search (name, devices, description) and **Only updates**. For each entry: devices,
  completeness (complete / partial, with the note in the tooltip), version on the site and installed, local state,
  rating (★ average and number of votes), author; below the description and **Open on the website**.
- Local state: **Not installed**, **Installed**, **Included in Cuevivo**, **Update available x → y** (also for
  the supplied ones), **Modified locally** (your file differs from the one installed from the site: it is never
  replaced without asking, and a copy is kept), **Requires Cuevivo ≥ x** (cannot be installed; link to update
  Cuevivo), **Not available on this system** (a driver for another operating system, e.g. the ALSA audio
  interfaces outside Linux: it cannot be installed). What is installed is recognised by the plugin `ID` / profile
  `id`, not by the file name; a mixer plugin file with several drivers (e.g. `behringer_x32.py` → X32 and M32) is
  one entry, and its version is the highest of its drivers.
- **Install / Update / Reinstall**, **Update all**, **Open folder**, **Request a plugin…** and **Submit yours…**
  (they open the site). Every installation asks first; the first time a Python plugin is installed the
  confirmation reminds that plugins are Python code run by Cuevivo: install only plugins you trust. A plugin with
  the same ID as a supplied one replaces it; **Restore built-in** removes your copy (it moves to `_backup/`) and
  goes back to the supplied one.
- Installing downloads the file, checks size and SHA-256 against the list (otherwise nothing is installed),
  checks the content without running it (a valid profile with the same id; Python source that compiles and declares
  every `ID` of the file), copies the file it replaces into `_backup/` (`<name>.<YYYYMMDD-HHMMSS>.bak`, not
  loaded), writes the new file atomically and reloads profiles and plugins without restarting. If the new plugin
  does not load, the previous file is put back at once and the error is shown. After a mixer or switcher plugin
  update the mixers that use it close the connection and reopen it with the new code, and the mixer panel (F10)
  is rebuilt; while a cue is running the confirmation warns that the mixer connection drops for a moment.
  Installations are recorded in `repository_installed.json` in the data folder.
- The last list read is kept in `repository_index.json` (with its ETag), so the window opens without network too,
  with the notice “list not updated”.
- At start-up, together with the new-version check and at most once a day, the list is read in the background:
  if a profile or plugin installed from the site (or supplied with Cuevivo) has a newer version,
  **“Plugin updates (N)”** appears next to Help and opens the window with “Only updates”. For mixer plugins
  only the drivers used by a configured mixer count (if they are the only ones: **“Mixer plugin updates (N)”**);
  the Mixers dialog shows **Updates from the website (N)** and “N mixer plugin updates available” for all the
  installed ones. Nothing is installed
  without confirmation; `CUEVIVO_NO_UPDATE_CHECK=1` disables the automatic check (the window can still be opened
  from the menu).

Plugin and profile authors: declare the version (`VERSION = "1.0"` in the plugin class, `"version": "1.0"` in the
profile JSON) and **raise it at every change**; see `cuevivo/plugins/LEGGIMI_PLUGIN.md` and
`cuevivo/mixer_plugins/LEGGIMI.md`.

## OSC and MIDI

OSC input on UDP **53000** (configurable): `/go`, `/stop`, `/panic`, `/pause`, `/resume`, `/next`, `/previous`
(on the GO list), `/playhead/<n>`, `/list/<name>`, `/list/<name>/go`, `/cue/<n>/start|stop|pause|resume`,
`/cue/<n>/level <dB> [sec]`, plus a custom address for each cue. Full list in *Help → Commands*.

**Plain-text commands over UDP** (as QLab's port 53535), on UDP **53535** (configurable, on by default, in the
OSC settings): every UDP packet is one command written as text, without OSC encoding — the address and the
arguments separated by spaces, numbers, `true`/`false` and text (also in quotes) recognised; several commands
in one packet, one per line. Handy from scripts, show-control boxes and devices that can only send a string:

```
echo -n "/go" | nc -u -w1 192.168.1.10 53535
echo -n "/cue/3/level -6.5 2" | nc -u -w1 192.168.1.10 53535
```

**Programs that send OSC to Cuevivo** (e.g. Script Follower) can introduce themselves with
`/cuestage/client/hello` (or `/cuevivo/client/hello`): the master remembers them and passes them to its secondary instances, and when a
secondary is **promoted** it sends each of them `/cuestage/master` with its own address, so they move their
commands to the new master. The protocol is described in [OSC_CLIENTS.md](OSC_CLIENTS.md).

MIDI input (Audio › Audio, OSC and MIDI › MIDI): map of GO / Stop / Pause / Resume / Next / Previous and a trigger for each cue, in the format
`note 1 60`, `cc 1 20`, `pc 1 5` (channel 0 = any), with a **Learn** button (in the settings it listens to the port
chosen in the dialog even before pressing OK). The map also includes **Crossfade to the next**.

### Several MIDI devices

In Audio › Audio, OSC and MIDI › MIDI › “MIDI input devices and filters” you tick **all the MIDI devices** to use: they are opened
together (ticked devices that are disconnected stay in the list as “not connected” and reopen when you restart
Cuevivo with the device connected). Each command — GO, Stop, the faders, the crossfader, the trigger and the
faders of each cue — can state **which device** it must come from, after “@”: `note 1 60 @ Akai APC mini`,
`cc 1 7 @ nanoKONTROL2`. “Learn” adds by itself the device the message comes from (untick “Only from the device it
comes from” to accept it from all). Without “@” the command applies from any device. So the same note or the same
CC on two different controllers can do different things. The device name is saved without the ALSA numbers (e.g.
“20:0”), which may change at every start: the device is recognised anyway.

### MIDI filters per device

Selecting a device in the list shows its **filters** on the right, to discard unwanted messages (e.g. an audio
interface or a keyboard that send continuous CCs, clock, sustain…):
- **Accept**: Note, Control change, Program change, Pitch bend (untick those not needed);
- **Channels**: “all” (empty) or a list, e.g. `1, 10, 13-16`;
- **Ignore CC** / **Ignore notes**: numbers or ranges to discard, e.g. `1, 64, 120-127`;
- **Exclude from “Learn”**: the device still controls the show, but its messages are not captured by “Learn” —
  useful when a device sends messages all the time.

Discarded messages reach neither the commands nor “Learn”. Changed filters apply immediately to “Learn” in the
same dialog too, before pressing OK, and are saved with the show. Devices without filters accept everything.

### MIDI faders and knobs (continuous controls)

Audio › Audio, OSC and MIDI › MIDI › “continuous controls”: you assign a control that sends a **value** — control change (`cc 1 7`),
pitch bend of motorised faders (`pb 1`, 14 bit), or a program change used as a value (`pc 1 *`, the program number
0…127) — with **Learn** (move the fader):
- **Volume of the selected cue** — the cue selected in the list: if it is playing the volume changes live (the
  programmed level does not change), if it is stopped the programmed level is set. Fader law: bottom −∞, ~70% of
  the travel 0 dB, top +6 dB;
- **Transparency of the selected cue** (video and images): 0…100%, live or on the programmed value;
- **Crossfader**: see “Crossfade”.

Each cue can also have its **own** controls: “Trigger” tab › **MIDI volume fader** (audio, video) and **MIDI
transparency fader** (video, images), with Learn and ✕ to remove them. They apply even if the cue is not selected.
The fader is “absolute”: on the first movement the value jumps to the fader position.

### Feedback to the controllers (LED rings, motorised faders, button LEDs)

For each MIDI input device (Audio › Audio, OSC and MIDI › MIDI, filters of the selected device) a **Value
feedback** port can be chosen — **Automatic: same device** (the output with the same name, as with USB
controllers such as the Behringer BCR2000 / BCF2000) or any MIDI output. Cuevivo then sends that controller the
**current value** of every control mapped on it, so LED rings and motorised faders show the real state even when
values change from Cuevivo (mouse, fades, cues, another instance):
- volume and transparency of the cues with a MIDI fader (live while the cue plays, otherwise the programmed value);
- “volume / transparency of the selected cue”, updated when the selection changes;
- the crossfader (resting side);
- LEDs: cue running (the cue's MIDI trigger, note or CC: 127 / 0), DIM, Duck, Pause all.

CC are sent back as CC (0–127), pitch bend as pitch bend (14 bit), notes as Note On 127 / 0. A control moved on the
controller does not get its value back while it is moving (half a second) nor afterwards if Cuevivo reached the
same value, so motorised faders do not fight the hand. When a show is opened or the settings change, all values
are sent again. A redundant instance connected to a live master sends nothing (the master does).

### Crossfade between the current cue and the next

- **Automatic**: Playback › **Crossfade to the next** (F6, ⇄ X-fade button of the web page, MIDI, OSC
  `/xfade [seconds]`). The waiting cue (with its “with previous” cues) starts from zero and rises while the current
  cue goes down and stops at the end; duration in Audio › Audio, OSC and MIDI › Audio › “Crossfade time” (default 3 s). The waiting
  cue's delay (pre-wait) does not apply.
- **Manual**: a MIDI fader assigned to **Crossfader** (or OSC `/xfader 0…1`). Moving it away from the resting side
  starts the waiting cue, and the position decides the transition; at the end the current cue stops and the
  resting side is swapped (the next crossfade is done by bringing the fader back, like on a video mixer); bringing
  it back to the start before the end cancels the crossfade and the waiting cue goes back to standby.

“Current cue” = the audio/video/image cues of the GO list started last together (e.g. a video and its music). Audio
passes at constant power (no dip half way). Images dissolve without black: the one on top (highest layer) fades,
the one below stays full until the end.

## Keyboard

Space GO · Alt+←/→ previous/next text line · F6 Crossfade to the next · Ctrl+Shift+G group · Ctrl+E expand/collapse
group · F10 mixer panel · F11 video switcher panel · Esc Stop all · F7 Pause · F8 Resume · F9 projector panel · Ctrl+T test cue · Ctrl+D
duplicate · Del delete · Ctrl+↑/↓ move · Ctrl+G geometry · Ctrl+S save · Ctrl+Z undo · Ctrl+Shift+Z / Ctrl+Y redo ·
Ctrl+H history · Ctrl+Alt+V show versions. Files and folders can be dragged from the file manager into the list and
cues can be reordered with the mouse.

### Presenter remote and mouse

**Keys STD / PRES** in the top bar, next to “GO on”: switches at once between the standard keys and the
*Presenter* mapping, so the right mouse button is GO only when you need it. More options in
**Devices › Keyboard, presenter and mouse…** (settings of this computer, not of the show):

- **Key mapping**: *Standard* (the keys above) or *Presenter*, for presentation remotes (Logitech, Kensington and
  the like are seen as keyboards). With *Presenter* also: **Next (PgDown) = GO**, **Back (PgUp) = previous cue** in
  standby, **F5 / Shift+F5 = opens / closes the output full screen**; Esc stays Stop all. Optionally also the
  **→ / ←** arrows (some remotes send these; then the arrows no longer move selection and cursors). The remote keys
  work even when the cursor is in a numeric field of the inspector, not in text fields, and not in dialog windows;
  holding a key down does not repeat the GO. Cue keyboard shortcuts on these keys are ignored (with a warning).
- **Right mouse button = GO** in *Presenter* (on by default, can be switched off): a right click anywhere in the
  control windows starts GO; **Ctrl + right click** opens the usual menus.
- **Mouse side buttons**: Forward = GO, Back = previous cue (the right button keeps its menus).
- **Double GO guard**: a GO from keyboard, remote or mouse arriving within this time of the previous one is ignored
  (radio remotes sometimes repeat the key; 300 ms is a good value). MIDI, OSC and the web interface are not affected.

As with the keyboard, the remote works when Cuevivo is the active window.

Small screens (e.g. 1366×768 laptops): on screens narrower than 1500 pixels the Pause / Resume / STOP buttons show
only their symbol (full name in the tooltip), the clock is hidden and the cue preset bar next to the inspector tabs
becomes a list plus a “Preset ▾” menu with all its commands; in the Video / Image tab of the inspector the
fields and the preview are separated by a draggable divider, so the window always fits the screen.

## Technical notes

- Code structure (`cuevivo/`):
  - `model.py` (show, cues, lists, versions), `engine.py` (cue playback), `audio_engine.py` (audio mixer on
    PortAudio), `media.py` (ffmpeg/ffprobe, waveforms), `video_output.py`, `video_deck.py` (video preload),
    `text_render.py`, `history.py` (undo/redo), `i18n.py` + `lang/` (languages);
  - `mixers.py` + `mixer_plugins/` (digital mixers and ALSA sound cards, with `alsactl.py`), `projectors.py` +
    `plugins/` (video projectors), `osc_profiles.py` + `osc_profiles/` (OSC devices), `remote.py` (OSC/MIDI input),
    `webserver.py` (web interface), `cluster.py` (master/slave), `ducking.py`;
  - `main_window.py` is the core of the main window; its functions are split by area in `window/` (playback,
    editing, groups, lists, hardware, instances, OSC/MIDI, web, video, files, history and versions);
  - `ui_inspector.py` is the core of the inspector; its tabs are in `inspector/` (media, text, OSC/MIDI control,
    mixer, projectors, presets); the other windows are in the `ui_*.py` files.
- The differences between operating systems are gathered in `system.py` (data folders, ffmpeg bundled in the
  package, portable paths in shows and in master/slave synchronisation). A mixer plugin can restrict itself to some
  systems with `PLATFORMS = ("linux",)`.
- Packages: `packaging/build_appimage.sh` (Linux), `packaging/build_windows.ps1` and `packaging/build_macos.sh`
  (PyInstaller with `packaging/cuestage.spec`), `.github/workflows/build.yml` (all three on GitHub). On Windows and
  macOS without a console the messages go to `cuestage.log` in the data folder.
- Quick regression tests (no sound card, with a simulated X32 mixer and two instances on the local network):
  `python3 tests/test_smoke.py`. Each package also has `--self-test`.
- Bundled ffmpeg: BtbN LGPL builds (Linux, Windows) and zackees/ffmpeg_bins static builds (macOS); Cuevivo uses it
  as an external program.
- The show is a `.cueshow` JSON file; paths are also saved relative to the show, so the folder can be moved to
  another computer.
- Audio (video audio too) is decoded in advance with the original channels (instant start, gapless loops,
  sample-accurate fades and curves) into a **disk cache** of 32-bit float files (`audio_cache` in the data folder,
  about 22 MB per minute for a stereo file): the engine reads them as memory-mapped files, so only the parts being
  played stay in RAM and the operating system frees the rest when needed. 24-bit files keep their full resolution.
  The decoding is done once per file (the cache is reused while the file doesn't change, also between sessions) and
  a background thread pre-reads each file into the system cache so that GO starts instantly. The cache is trimmed to 20 GB,
  removing the files unused for the longest time. If the cache can't be written, audio is decoded into memory at
  16 bit as before.
- Video loops without “Preload” use FFmpeg seeking: there may be a small discontinuity at the loop point.
- Video output: GPU engine with Qt Quick (`video_quick.py`, `qml/`) or classic engine with QPainter (`video_output.py`);
  if the GPU or OpenGL is not available the output automatically switches to the classic or software rendering.
- `perf.py` is the built-in benchmark of the Performance tab in Help › Diagnostics.

## Renamed from CueStage

Before version 1.0.30 the program was called **CueStage**; from version 1.0.30 it is **Cuevivo**. With the
new name nothing has to be redone:

- **Shows** keep the `.cueshow` extension and the same format; CueStage and Cuevivo open each other's files.
- **Settings** (language, last show, preferences, cluster) are copied from CueStage at the first start, as long as
  Cuevivo has none yet.
- **User data** (autosaves, plugins, OSC/MIDI profiles, caches) are copied from the CueStage folder at the first
  start (`~/.local/share/cuestage` → `~/.local/share/cuevivo`, `%APPDATA%\CueStage` → `%APPDATA%\Cuevivo`,
  `~/Library/Application Support/CueStage` → `…/Cuevivo`); the old folder stays where it was.
- **Linux, install.sh**: the previous installation is moved to `~/.local/share/cuevivo` (the Python environment is
  rebuilt), the old menu entry and icon are removed and the `cuestage` command keeps working.
- **Windows**: the new installer updates the CueStage installation (same installer id) and removes the old program
  file, shortcuts, file association and firewall rule.
- **macOS**: the app is now `Cuevivo.app` with the same bundle identifier, so network and microphone permissions are
  kept; delete `CueStage.app` from Applications after installing.
- **Environment variables**: `CUEVIVO_…` (e.g. `CUEVIVO_LANG`); the `CUESTAGE_…` ones still work.
- **Network**: instances of different versions still recognise each other in the cluster; OSC programs (e.g.
  Script Follower) may use `/cuestage/…` or `/cuevivo/…` and get answers in the same namespace; the web page
  accepts both PIN headers.
- The Python package folder is `cuevivo/` (until 1.0.32 `cuestage/`); user plugins that still import
  `cuestage.…` keep working.
