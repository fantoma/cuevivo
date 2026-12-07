# What's new

## Next version

- **Profiles and plugins from the website** (Devices › Profiles and plugins from the website…, and **From the
  website…** in Projectors…, Video switchers… and the OSC profiles): list of the OSC profiles and of the projector
  and video switcher plugins published on fantoma.it, with completeness, rating, installed version and state;
  install, update, reinstall, update all (download checked with SHA-256, backup of the replaced file, reload
  without restarting). At start-up, at most once a day, **“Plugin updates (N)”** appears next to Help when an
  installed profile or plugin has a newer version.
- Plugins and profiles declare their version (`VERSION = "1.0"`, `"version": "1.0"`): all the supplied ones start
  at 1.0.
- **Vector masks** for video, image and PDF cues and for **groups** (“Mask” tab): rectangle, rounded rectangle,
  ellipse, polygon, linear and radial gradients, PNG image; gray levels, feathered edges, operations (add,
  subtract, intersect, exclude, lighter, darker), invert; following the image / the group or fixed on screen;
  live editing with handles; part of the visual presets; classic and GPU output.
- **“Pause Cue” marker**: the cue now stops exactly on the marker (on Windows it could stop up to 0.2 s later and
  resume from there).
