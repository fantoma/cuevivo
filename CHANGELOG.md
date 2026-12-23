# What's new

## Next version

- **Live video inputs** (Devices › Video inputs… and the new **Video input** cue): UVC capture cards and webcams on
  Linux, Windows and macOS, plus internal test bars; format choice, input audio into the mixer, crop, position,
  perspective, masks, groups and presets on the live picture, no timeline. Real frame rate, lost frames and
  internal latency always visible; **loop latency measurement** (flash and beep) that sets the **audio delay** for
  lip sync automatically, plus a display delay. Frames are decoded outside the interface keeping only the latest
  (the output never slows down: input frames are dropped instead); Video inputs section in Diagnostics; device of
  each input selectable from the Devices menu.
- **Profiles and plugins from the website** (Devices › Profiles and plugins from the website…, and **From the
  website…** in Projectors…, Video switchers… and the OSC profiles): list of the OSC profiles and of the projector
  and video switcher plugins published on fantoma.it, with completeness, rating, installed version and state;
  install, update, reinstall, update all (download checked with SHA-256, backup of the replaced file, reload
  without restarting). At start-up, at most once a day, **“Plugin updates (N)”** appears next to Help when an
  installed profile or plugin has a newer version.
- **Mixer and audio interface plugins from the website** (Mixers and audio interfaces… › **Updates from the
  website… (N)**): the digital mixer drivers are updated from the site too, including the supplied ones (the
  update goes to your plugin folder and replaces them); a file with several drivers (X32/M32, Qu/SQ) is one entry;
  drivers for another system are shown as “Not available on this system”; **Restore built-in**; if an update does
  not load the previous file is put back at once; the mixers that use an updated plugin reconnect with the new
  code. “Mixer plugin updates (N)” next to Help counts only the drivers in use.
- **Messages from the author**: read from the website together with the new-version check; a non-modal window
  that never opens by itself while a cue is running (“✉ Message (N)” next to Help instead), replies with optional
  name and email (queued without network and sent at the next check), history in Help › Messages from the
  author….
- **Change preset fades the effects**: the parameters of the cue's effects fade over the transition time
  instead of jumping (on/off and added or removed effects still change at once).
- **Inspector follows recalled presets**: while a Change preset / Recall Preset is active on a playing cue, the
  Effects rack, the volume, the matrix and its fader show the values in use (display only), and the Times and
  loop graph draws the volume and opacity curves in use.
- **Presets and curves**: the opacity curve of a video is saved in the presets; recalling a preset on a
  playing cue (Recall Preset marker, Change preset cue) applies its volume and opacity curves, fading over the
  transition time.
- **Full screen cue › “Open and bring to front”**: opens the output like “Open” and puts it in front of the
  windows of other programs, without taking the keyboard from the control window.
- **Marker action “Go to marker”**: like “Pause Cue and go to marker” but without the pause: the cue jumps to
  the chosen marker and goes on playing; the destination's action runs at once.
- **PDF cue › Pages**: every page has its own checkbox under the thumbnail to pick single pages; the thumbnails
  are drawn in a background thread (visible pages first), so the tab no longer blocks with long PDFs.
- **Diagnostics › Status** shows the installation ID; **Send to the author…** sends the diagnostics to the
  author through the website, with your description of the problem (the text is shown and editable before
  sending).
- Plugins and profiles declare their version (`VERSION = "1.0"`, `"version": "1.0"`): all the supplied ones start
  at 1.0.
- **Vector masks** for video, image and PDF cues and for **groups** (“Mask” tab): rectangle, rounded rectangle,
  ellipse, polygon, linear and radial gradients, PNG image; gray levels, feathered edges, operations (add,
  subtract, intersect, exclude, lighter, darker), invert; following the image / the group or fixed on screen;
  live editing with handles; part of the visual presets; classic and GPU output.
- **“Pause Cue” marker**: the cue now stops exactly on the marker (on Windows it could stop up to 0.2 s later and
  resume from there).
- **Right-click menus**: choosing an item with the right button (e.g. «Add marker here» on the waveform) no longer
  opens a ghost context menu on whatever lies under the menu — the cue list lost its selection, emptied the
  inspector and showed «New cue at the end».
- **Network video inputs (RTSP, SRT, RTMP…)**: a Video input can be the stream of an IP camera, encoder, OBS or
  phone app instead of a capture card. Read by ffmpeg with minimal buffering (about 80 ms end to end on a local
  test stream, against almost a second with Qt's player), TCP / UDP transport, the stream's own audio into the
  mixer, automatic reconnection, password hidden everywhere; a video file loops like a camera for testing.
- **macOS: «certificate verify failed: unable to get local issuer certificate»** when sending Diagnostics (and
  for update checks, messages and plugins from the site): Python on macOS does not see the system certificates.
  `certifi` is now a requirement and is bundled in the packages, and without it the system certificate file is
  used; verification always stays on.
- **Clock cue**: digital or analogue clock (computer time, not affected by pause), countdown and stopwatch on the
  video output, with area, colours, background and font. Countdown: start time, warning before zero with colour
  change and/or blinking and a beep at every blink, what happens at zero; stopwatch: maximum time (or none) and
  split time. Beep and/or a cue to start at the start, at the warning / split time and at zero / maximum time.
  It can be shown only on the connected slaves, like subtitles.
- **Cue list colours** (Edit › Cue list colours…): row colours of active cues, of the cue ready to start (next GO)
  and of waiting cues.
- **Web interface: “◷ Clocks” view** (tab, or the address with `?orologi`): full screen with only the running
  clocks, as they are on the output.
- **Web “◷ Clocks” in sync with the output**: the page estimates the time offset with the show computer (round
  trip of the requests) and counts the clocks itself at every frame: a few milliseconds from the output on a
  local network, instead of up to half a second behind.
- **Clock cue**: in the inspector preview the clock is moved by dragging it and resized with its handles.
- **Clock presets**: all the clock's settings (type included), recalled by Change preset with fades — numbers and
  colours fade, type, font and options cross-fade.
- **Web interface**: a phone or tablet that drops the connection (standby, network change, closed tab) no longer
  prints «Connection reset by peer» tracebacks in the terminal.
- **Plain-text OSC over UDP** (as QLab's port 53535): on UDP 53535 (configurable) every packet is a command
  written as text — `/go`, `/cue/1/start`, `/cue/3/level -6.5 2` — without OSC encoding.
- **Diagnostics: files playing and in memory** — container, codec, resolution, frame rate, bitrate, pixel format,
  disk type (SSD, hard disk, USB, network), hardware or software decoding, frames received, video/audio sync;
  decoded audio, preloaded videos, thumbnails; processor model, power and power plan; Qt decoder messages.
  No file names or paths.
- **Smoother video on slow computers**: small video/audio offsets are recovered with the playback speed instead of
  jumps, repeated useless jumps are stopped; previews convert video at most 12 times a second; video thumbnails
  are made at the lowest priority with one thread, with a progress circle after “File duration”.
- Diagnostics window: more compact, fits in 720 px of height including the buttons — slightly smaller font, related values (version/Python/Qt, CPU load/memory, buffer/voices, file/disk, video/audio, decoding/received frames…) on one line, and the status text scrolls if there is more than fits.
- Diagnostics: warning for H.264 Baseline/Extended videos (VAAPI and some drivers only accelerate Constrained Baseline, so they are decoded by the processor); the warnings now also appear on the preloaded videos line.
- Diagnostics: the decoding line counts every frame of the last second (share drawn from a graphics-card texture vs from normal memory), checking each frame once the output has drawn it, instead of looking at the last frame only, so it no longer flickers.
- Network video input: no more "I/O operation on closed file" traces in the terminal when an ffmpeg stream is stopped.
- Text cue «Remember the times»: when the linked video stops first (Stop all), the last phrase ends at the video's real final position instead of an estimate from the previous tick.
- Quitting: Cuevivo exits right after saving instead of letting Python tear down the Qt objects one by one, which sometimes crashed the already-closed process (seen on macOS: "Pure virtual function called"). The test suite exits the same way.
- AppImage: carries fallback copies of the X11 libraries that Qt's xcb plugin needs (libxcb-icccm, -image, -keysyms, -render-util, -util, -xkb, libxkbcommon(-x11)…), used only when the system lacks them. On minimal systems (e.g. the appimage.github.io catalog test) Cuevivo used to quit at once with "Could not load the Qt platform plugin xcb".
- Audio: «Keep awake» per card — an inaudible -80 dBFS noise instead of digital silence, so Bluetooth headphones (also with their USB dongle, e.g. Jabra Link 390) and some HDMI TVs no longer switch off between cues and cut the first second or two. On automatically for wireless-headphone names, settable by hand for each card; shown in Diagnostics.
- Messages from the author: the next check is scheduled before the messages are delivered (on slow machines the order could invert); test waits for the timer.
- Quitting on Windows: TerminateProcess instead of os._exit (which still ran the DLLs' clean-up and could change the exit code: the test suite reported 1 with every test passed).
- AppImage: embedded update information (gh-releases-zsync, latest release on GitHub) and a .zsync file published next to it, so AppImageUpdate, Gear Lever and similar tools can update Cuevivo downloading only the changed parts.
- AppImage: AppStream metadata (io.github.fantoma.cuevivo: description, links, licence, release, screenshot from docs/screenshots/main.png), checked offline with appstreamcli during the build; the .desktop file inside the AppImage is named after the AppStream id. The appimage.github.io catalog page shows this description and screenshot.
- The “experimental software” notice now appears over the already open main window instead of before it.
- Videos without an audio track stopped after a couple of frames (preloaded) or did not start at all (not preloaded): the player no longer gets a muted audio output when the file has no audio, and a deck started before the file is open no longer stays paused (the pause asked to decode the first frame could arrive after “opened”).
- Inspector: **Copy from another cue…** in the Audio and Video / Image tabs copies that tab's settings (level, sound card, matrix, outputs, ducking; size, layer, opacity, fit, crop, rotation, position, warp) from a cue chosen in a list.
- Copy from another cue: the Video / Image tab also copies the mask, and the Mask tab has its own button to copy only the mask.
- Stop command (and any stop of a single cue: OSC, web app) on a group now stops all the cues of the group, with their fade: also in a Sequence group, which does not stay active and so was not stopped, in nested groups, and cues still in their pre-wait.
- Find and edit: **IN / OUT** for the ticked audio and video cues (e.g. all from 3 s to 12 s), optionally with their fade in / fade out, and **Remove IN/OUT** to play the whole file again; the dialog now acts on the current cues also after an Undo made while it is open.
- Stop on a group: its fade now also applies to cues of the group that are already fading out with a longer fade (e.g. the previous cue of a Sequence), instead of leaving them on their own fade.
- Command cue with a group as target (not “All together”): new option **Applies to** “Whole group” / “Only the current cue of the group” for Stop, Pause, Resume and Exit loop; Pause and Resume on the whole group now also pause and resume its cues (e.g. in a Sequence).
- Command cue “Stop → only the current cue of the group” used as POST of a Stinger group (or any Command inside the group): the current cue is now the playing content cue (audio, video, image…), not the Command itself, so it stops the image of the block.
- OSC cue: **Fade time** to fade a numeric value from the previous one to the cue's (e.g. fader1 from 0.8 to 0.3 in 5 s), with curve, messages per second and an optional **From** value; the previous value is the last one Cuevivo sent to that address (0 if none). Stop leaves it where it is, a new cue on the same address takes over. Profiles mark the parameter that can fade (QLC+ slider level, MagicQ levels; new **Fades** column in the profile editor).
- Video previews in the control window adapt to the computer: a video is converted for the previews at most 12 times a second, and less when a conversion is expensive (on an old laptop a Full HD frame can take 15–20 ms on the GUI thread, which made the output video stutter); Diagnostics shows the current preview rate.
- Button **Moving video** above the output preview (and Video output › Moving video in previews): turned off, videos in the control window previews update once every 2 s, to lighten a slow computer; the output does not change. Remembered.
- Right-click on the empty part of a cue list opened no menu on Wayland (and could fail elsewhere): the check against “ghost” context menus used the global pointer position, which Wayland does not provide; it now uses the widget where the right button was pressed, found with local coordinates.
- Multichannel audio files with a surround layout (e.g. a 6-channel WAV marked 6.0) kept their tracks in order only when not cached: decoding for the disk cache asked ffmpeg for the channel count with `-ac`, which remixes to the default layout (6.0 → 5.1: track 4 ended up in tracks 5 and 6). Now the tracks are read as they are in the file; the cache is rebuilt once.
- Diagnostics: **Late blocks** for each sound card — how many times the card asked for a block later than expected (the audio thread could not start in time, e.g. while the interface is busy opening a window), the longest delay and when; in red when it exceeds the card latency, which means an audible gap even without underruns. Reset with “Reset maxima”.
- Linux: switching the input card of an audio bus (e.g. from the built-in card to a Scarlett) could close Cuevivo with a PortAudio "assertion … nfds" error. Opening, closing and listing audio cards now happen one at a time, never from two threads at once.
- Linux: changing the input or output card of a bus could freeze the interface for a few seconds (Ubuntu reported the program as not responding). PortAudio retried a card busy with another program (e.g. PipeWire) 100 times for about 1 s per attempt, and the card lists waited for those openings; a busy card now fails at once and the lists no longer wait.
- Audio inputs: the physical inputs of several buses, ducking and the audio of live cues on the same sound card now share one input stream, opened with all the channels they need. Before, each opened its own stream: with a direct ALSA card ("hw:", e.g. a Scarlett), which can be opened only once, only the first one worked and the others failed with "device busy".
- Sound card lists: cards that another program keeps open (e.g. an HDMI output used by PulseAudio) are shown as "in use by …" and cannot be chosen, also when PortAudio does not list them at all (an output-only card that is busy at startup is skipped by PortAudio); Cuevivo finds them in /proc/asound. A saved card that is now busy says so instead of "not connected". Applies to cue, bus, beep, preview and default outputs, and to bus, ducking and live inputs.
- The ALSA entries that go through the system sound server ("default", "pulse", "pipewire") are at the top of the lists, named "System — …".
- Diagnostics: new **Sound cards** section at the bottom, listing every output and input card with its state: free, in use by Cuevivo, in use by another program (also cards PortAudio does not list), going through the system sound server, ALSA virtual device; on Windows, ASIO cards that cannot be opened because ASIO allows a single stream at a time.
- MIDI settings › Commands: **Master volume** right after GO, with Learn: a fader or knob moves the main window's master volume slider (bottom −∞, about 70% 0 dB, top +6 dB), with feedback to motorised faders and rings.
- Effect buses: a cue playing on one sound card that sends to a bus on another card was not heard in the bus (the send was dropped and the source meter in the bus window stayed at zero). The send now reaches the bus through a short queue between the two cards' mixers (one block of the sending card plus a margin, at most ~150 ms; the cards' clocks may drift, so old samples are dropped or the queue restarts as for physical inputs).
- Windows, ASIO: PortAudio lets a program open only one ASIO card and one stream at a time. The sound card lists now explain this on ASIO entries (tooltip) and suggest WASAPI; an output or input that fails to open on an ASIO card says so in its error message.
- Diagnostics and card lists: a busy card shows the name of the program that holds it with its pid (e.g. "pulseaudio (pid 1520)"); when it is another copy of Cuevivo (recognised from its command line, also when it runs as "python3"), it says "Cuevivo (another instance, pid …)". Only the program name is shown, never script names or paths.
- Windows, ASIO: an ASIO card with inputs is now opened in full duplex (output and inputs in a single stream), because ASIO allows only one stream per program; bus inputs, ducking and the audio of live cues on the same ASIO card attach to that stream (an input opened before the output moves to it). A second ASIO card still cannot be used at the same time: the warning now says so and suggests WASAPI. If a driver refuses full duplex, the output opens alone, with a message.
- Linux: a card opened by Cuevivo itself from a background thread (e.g. the input of a bus) was shown as "in use by another program (pid …)": ALSA records the thread that opened the card, not the program, and that thread had already ended. Cuevivo now checks which process has the card's device file open (like `fuser`) and maps threads to their process.
- WAV files read without ffmpeg (when ffmpeg is missing or does not respond): Cuevivo now reads them with its own reader, which also understands the WAVE_FORMAT_EXTENSIBLE header (files with more than 2 channels and many 24-bit files from DAWs) and 32/64-bit float WAV; the Python "wave" module rejects that header before Python 3.12 (e.g. on Ubuntu 22.04). The regression test of 6-channel files no longer uses "wave" either, so it passes on Python 3.10/3.11.
- macOS: deleting cues (Edit › Delete) also responds to ⌘⌫ (Cmd+Backspace), since Mac keyboards have no Delete (Canc) key.
- Presenter mode: Page Up (and the presenter's "previous" key or mouse button) during a PDF cue goes to the previous page; on the first page it moves the playhead to the cue before the PDF. Without a running PDF it still moves the playhead back.
- Output preview: when the selected cue is a PDF that is playing, the preview shows the page on screen over the total pages of the file, chosen or not (e.g. "p. 5 / 12"). Only in the preview, never on the output.
- New audio, video, image or PDF cue: if no file is chosen in the file dialog, Cuevivo offers to create the cue without a file; the file can be chosen later in the inspector ("Browse…", which starts from the last folder used and also names the cue). Cancel creates nothing, as before.
- PDF cues: GO, Page Down and Page Up browse the PDF only while it is playing and the playhead is on its row. The playhead now stays on the PDF while you browse it; from the first page Page Up moves to the previous cue, from the last page GO / Page Down starts the following cue (the PDF is not restarted, the standby line says so). If the playhead is moved to another cue, the keys act on the cues; when the PDF ends or is stopped the playhead moves on.
- PDF inspector, Pages tab: the page currently on the output is highlighted in colour (and scrolled into view) while the cue is playing.
- New cues without a file, without questions: Cue › "New cue without file" (and "Without file (choose it later)" in the list's and the GRID's new-cue menus) creates an audio, video, image or PDF cue directly, with no file dialog and no confirmation; the file is chosen later in the inspector. The question shown after cancelling the file dialog is gone: Cancel creates nothing, as before.
- New audio, video, image or PDF cue: closing the file dialog with Cancel now creates the cue anyway, without a file (choose it later in the inspector), with no further questions.
- "Full screen" cue: new actions **Blank** / **Remove blank** (the output turns all black, cues keep running underneath) and **Freeze** / **Unfreeze** (the output image is held as it is: whatever starts or ends afterwards does not appear on the output until Unfreeze). They work with every video engine; the preview keeps showing the cues with a red "OUTPUT: BLANK / FREEZE" label, and the Video output menu has the same two switches to enter or leave them by hand. Loading another show clears both.
- Audio matrix (cues and effect buses): new **Ø** column to invert the phase (polarity) of each input channel towards all outputs; orange when inverted, one click to toggle. It is saved with the cue or bus, follows presets and "Copy from another cue…", and changes apply at once during playback.
- GO on a Control cue followed by a "Move playhead" Control cue (started with it, e.g. "With previous"): the playhead now stays where the command put it; before, the GO moved it back to the cue after the first one (e.g. the next cue of the group).
- "Exit group" cue: besides closing the group it now moves the playhead to the first cue after the group (when the playhead is inside the group), so the next GO continues after the group.
- Main window: new **Playhead follows selection** toggle button, to the right of + PANEL / + GRID (yellow when on, remembered between sessions). Off (default): a single click only selects a cue, a double click moves the playhead to it. On: the playhead follows the selection and a double click starts the cue. Double clicking the "#" and "Name" columns still edits them.
- Inspector audio timeline: **input gain** (clip gain) on zones of the file. Shift+drag on the waveform selects a stretch; right-click (or Enter) › "Input gain on the selection…" sets −24…+24 dB with fade in/out and fade shape, previewed live. It is applied to the sound as it is read from the file, before the effects rack, pre sends, volume, curve, fades, ducking and OUT TRIM; the waveform is drawn corrected and each zone shows its band and "IN ±x dB" label (double-click to edit, right-click to delete). Also for the audio of video cues played by the Cuevivo engine.
- Normalize (LUFS) measures the cues with their input gain. A normalized cue that is later changed (file, IN/OUT or input gain) shows "⚠ Renormalize" under its OUT TRIM knob, which opens Normalize with that cue.
- Input gain zones: their start and end edges (and those of the selection before applying it) can be dragged on the timeline, with Snap.
- Settings › Audio: shorter default card menu and, next to it, a **test signal** (white/pink/brown noise, sine 50 Hz…15 kHz, Dirac delta) with level (dBFS) and an on/off toggle; it plays on all channels of the chosen card and stops when the window closes.
- Settings › Audio: the default card menu now reads just "System default".
- Cue sheet: the PDF no longer has the Markers column (still in the CSV) and gives the notes the room; GRID PANELs get a "Button" column (Normal, Toggle, Pushbutton with the cue started on release).
- Cue sheet: 1.5 cm margins in the PDF (Qt added 2 cm of its own) with page numbers; before saving it asks for the paper size (A4 / Letter), the PANELs to include and whether to list only the cues started by GO; each PANEL shows its total duration (sum of the IN–OUT of its enabled audio and video cues).
- Cue sheet PDF: text printed black also with the dark theme (it came out light grey).
- 1366 px screens: the "Playhead follows selection" button is shortened to "Follow" (full name in the tooltip) and may shrink, so the main window no longer gets wider than the screen (Windows CI).
- Markers: each marker can have a keyboard shortcut, a MIDI trigger and an OSC address that play the cue from that marker on (⌨ in the marker table; ▶ plays from there); `/cue/<number>/marker/<name or position>` always works. Command cue "Play" can start an audio or video target from one of its markers ("From marker"). Also replicated on redundancy instances.
- Active cues: **Start at / Stop at** row for all audio and video cues (rehearsals): each can be switched on and off, as a time (as on the timeline) or a percentage of IN–OUT, negative values counting from OUT. Start moves where every cue starts, Stop stops every playing cue at that point (also inside a loop). Saved with the show; the row turns yellow while on.
