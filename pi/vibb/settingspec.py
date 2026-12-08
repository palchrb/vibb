"""The box settings' table and validation (phase 4c): pure, no I/O, so
the vibb server imports the same rules the box applies
(docs/PLAN-server-phase4.md, "4c - box settings as desired state").

sysinfo.update_settings validates through validate(); the server's
GET/PUT /boxes/<id>/settings and its merge of a box's report do too.
`server_url` is NOT here: it is the box's own (a server must never move
a box elsewhere), and so are the Soloist key, the box token and the
Storytel login."""

# Defaults double as the validation table: (default, min, max). 0 disables
# the screen timeout / idle shutdown.
SETTING_SPECS = {
    "screen_timeout_s": (30, 0, 600),
    "screen_brightness": (100, 10, 100),  # % backlight (min 10: never black)
    "idle_shutdown_min": (5, 0, 240),  # screen blanks at 30s; no reason to
                                       # burn the ~100mA idle floor for 30 min
    # volume_cap: the ONE ceiling — on the knob and at every landing on every
    # output (owner 2026-09-05; the built-in-only local_fallback_cap is gone,
    # an old settings.json key is simply ignored)
    "volume_cap": (100, 30, 100),
    "spotify_cache_gb": (20, 1, 100),
    "spotify_bitrate": (160, 96, 320),  # further constrained to BITRATES
    # Continue what was playing when the box was switched off: -1 always
    # (the pre-2026-08-13 boolean behaviour), 0 never, N = only if it
    # stopped less than N hours ago. -1-as-always mirrors the library's
    # cache setting. The OLD boolean key cannot be widened in place: a
    # saved 1 meant "always" and would silently become "1 hour".
    "resume_window_h": (-1, -1, 168),
    "wifi_auto_off_min": (15, 0, 240),  # 0 = never auto-off
    "wifi_ps_bt_off": (0, 0, 1),  # 1 = hold wifi power save OFF while BT
    # audio plays (fewer beacon-wake coex arbitrations against A2DP — the
    # suspected BCM43430 crash trigger). Costs ~15-20% listening runtime,
    # so it's the parent's call; default off.
    "wifi_probe": (1, 0, 1),  # auto-off'd wifi: 1 = re-probe ~10 min,
    # 0 = stay off until the PWA/screen reconnect button
    "simple_nav": (0, 0, 2),  # browse: 0 text menus, 1 flat cover carousel,
                              # 2 category carousel -> per-category carousel
    "ui_lang": (0, 0, 1),  # the box screen's language: 0 norsk, 1 english
    # (vibb/strings.py). The phone app picks its own, per phone.
    "storytel_sync": (1, 0, 1),  # 1 = mirror local audiobook positions back
    # to Storytel as a backup (a fresh signed device, one-way out, queued
    # when offline); 0 = the box keeps positions to itself. Default on.
}

# go-librespot streams Ogg Vorbis at exactly these rates — an in-range
# but unknown value (say 200) would make it fail to start
BITRATES = (96, 160, 320)

# The keys a linked box keeps in step with the server: the whole table.
SYNCED = tuple(SETTING_SPECS)

# Applying these restarts the Spotify engine (output.py): a linked box
# holds a server's change to them back while Spotify plays or the radio
# is busy (4c, "deferred keys").
RESTARTS_ENGINE = ("spotify_cache_gb", "spotify_bitrate")


def check(k, v):
    """One key's value as stored (an int), or ValueError."""
    if k not in SETTING_SPECS:
        raise ValueError(f"unknown setting {k!r}")
    if not isinstance(v, (int, float)):
        raise ValueError(f"{k} must be a number")
    lo, hi = SETTING_SPECS[k][1], SETTING_SPECS[k][2]
    if not lo <= v <= hi:
        raise ValueError(f"{k} must be {lo}-{hi}")
    if k == "spotify_bitrate" and int(v) not in BITRATES:
        raise ValueError("spotify_bitrate must be one of 96, 160, 320")
    return int(v)


def validate(changes):
    """{key: value} -> {key: int}, every key checked; ValueError on the
    first bad one (nothing is half-applied)."""
    if not isinstance(changes, dict):
        raise ValueError("settings must be an object")
    return {k: check(k, v) for k, v in changes.items()}


def valid_only(values):
    """The keys of `values` that pass, as ints; the rest dropped (a box's
    report, a server's answer: one bad value spoils no other)."""
    out = {}
    if isinstance(values, dict):
        for k, v in values.items():
            try:
                out[k] = check(k, v)
            except ValueError:
                pass
    return out
