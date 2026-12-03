"""The box's words, in one place, in both languages (AM-132).

Every text the 240x240 screen says goes through t(key, lang). Norwegian
("no") is the default; "en" is the other one (settings: ui_lang 0/1).
A key missing in one language is a test failure (tests/ui_strings.py),
and so is a notice text too wide for its box — the panel has room for
about 16 title letters, and Norwegian runs long.

Titles of music, books and podcasts are never translated.
"""

LANGS = ("no", "en")          # index = the ui_lang setting
LANG_NAMES = {"no": "Norsk", "en": "English"}

STR = {
    # --- the notice box: title / line / button chips --------------------
    "spotify_starting":      {"no": "Spotify starter",  "en": "Spotify starting"},
    "wait_a_bit":            {"no": "vent litt ...",    "en": "one moment ..."},
    "spotify_refused":       {"no": "Det gikk ikke",    "en": "Didn't work"},
    "spotify_not_ready":     {"no": "Spotify er ikke klar", "en": "Spotify is not ready"},
    "ask_grownup":           {"no": "spør en voksen",   "en": "ask a grown-up"},
    "speaker_lost":          {"no": "Høyttaler borte",  "en": "Speaker lost"},
    "speaker_off":           {"no": "Høyttaler av",     "en": "Speaker off"},
    "speaker_ready":         {"no": "Høyttaler klar!",  "en": "Speaker ready!"},
    "turn_it_on":            {"no": "skru den på",      "en": "turn it on"},
    "connecting":            {"no": "kobler til ...",   "en": "connecting ..."},
    "now_you_can_play":      {"no": "nå kan du spille", "en": "now you can play"},
    "no_internet":           {"no": "Ingen internett",  "en": "No internet"},
    "spotify_needs_net":     {"no": "Spotify trenger nett", "en": "Spotify needs Wi-Fi"},
    "output_switched":       {"no": "lyden spiller her", "en": "sound plays here"},
    "no_sound_card":         {"no": "finner ikke lydkort", "en": "no sound card?"},
    # the volume / seek / shuffle card
    "seek":                  {"no": "Spol",             "en": "Seek"},
    "shuffle_on":            {"no": "Blanding på",      "en": "Shuffle on"},
    "shuffle_off":           {"no": "Blanding av",      "en": "Shuffle off"},
    "chip_off":              {"no": "av",               "en": "off"},
    "chip_on":               {"no": "på",               "en": "on"},
    # chips: the word next to a button
    "chip_connect":          {"no": "koble til",        "en": "connect"},
    "chip_play_here":        {"no": "spill her",        "en": "play here"},
    "chip_retry":            {"no": "prøv igjen",       "en": "try again"},
    "chip_play":             {"no": "spill",            "en": "play"},
    "chip_ok":               {"no": "ok",               "en": "ok"},
}

# which keys are notice TITLES / LINES / CHIPS — the fit test measures each
# against the room its slot has
TITLES = ("spotify_starting", "spotify_refused", "speaker_lost", "speaker_off",
          "speaker_ready", "no_internet", "seek", "shuffle_on", "shuffle_off")
LINES = ("wait_a_bit", "spotify_not_ready", "ask_grownup", "turn_it_on",
         "connecting", "now_you_can_play", "spotify_needs_net",
         "output_switched", "no_sound_card")
# the chip rows that are drawn together (their widths add up)
CHIP_ROWS = (("chip_connect", "chip_play_here"), ("chip_retry",),
             ("chip_play",), ("chip_ok",), ("chip_off", "chip_on"))


def lang_of(settings):
    """settings dict -> "no" | "en" (anything odd -> the default)."""
    try:
        return LANGS[int((settings or {}).get("ui_lang") or 0)]
    except (ValueError, TypeError, IndexError):
        return LANGS[0]


def t(key, lang="no"):
    """The text for key in lang. An unknown key returns the key itself —
    a visible bug on the screen beats a crash in the render loop."""
    row = STR.get(key)
    if row is None:
        return key
    return row.get(lang) or row[LANGS[0]]
