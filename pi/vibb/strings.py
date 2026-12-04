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
    "needs_net":             {"no": "trenger nett",     "en": "needs Wi-Fi"},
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
         "output_switched", "no_sound_card", "needs_net")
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


# --- menus, hints and full-screen messages (AM-136) -------------------------
# Keyed by the ENGLISH text, on purpose: the menus dispatch on their row
# labels (ui.select_setting: "never by index"), so the code keeps saying
# "Shut down" and only the PAINT is translated. A text missing here shows
# in English — visible, harmless. {name}-style holes are filled by tr().
MENU = {
    # list titles
    "Settings": "Innstillinger",
    "Bluetooth speaker": "Bluetooth",
    "Nearby devices": "I nærheten",
    "Sound out of": "Spill lyden på",
    "Extras": "Ekstra",
    "Storage": "Lagring",
    "Link phone": "Koble til telefon",
    "Episodes": "Episoder",
    # hint lines (small print at the bottom)
    "A: select   hold A+B: settings": "A: velg   A+B: innstillinger",
    "✓ = downloaded (plays offline)": "✓ = lastet ned (uten nett)",
    "A: change   B: back": "A: endre   B: tilbake",
    "● connected   ✓ selected": "● tilkoblet   ✓ valgt",
    "A: pair and connect   B: back": "A: koble til   B: tilbake",
    "A: choose   B: back": "A: velg   B: tilbake",
    "No speakers answered here": "Ingen høyttalere svarte her",
    "No speakers found here": "Fant ingen høyttalere her",
    "A: play here   B: back": "A: spill her   B: tilbake",
    "A: start   B: back": "A: start   B: tilbake",
    "A: new token   B: back": "A: ny kode   B: tilbake",
    # rows
    "Box speaker": "Boksens høyttaler",
    "Built-in speaker": "Boksens høyttaler",
    "Look again": "Let på nytt",
    "(empty library)": "(tomt bibliotek)",
    "▶ Play all": "▶ Spill alt",
    "Screen off after": "Skjerm av etter",
    "Brightness": "Lysstyrke",
    "Volume cap": "Maks volum",
    "Auto-off (idle)": "Slå av selv",
    "Browse": "Visning",
    "Language": "Språk",
    "Setup hotspot": "Oppsett-hotspot",
    "Shut down": "Slå av",
    "Restart": "Start på nytt",
    "Pair nearest": "Koble til nærmeste",
    "Scan for new": "Søk etter nye",
    "Pair from car": "Koble til fra bilen",
    "(nothing found)": "(fant ingenting)",
    "(no extras installed)": "(ingen ekstra her)",
    # row values
    "on": "på", "off": "av", "never": "aldri",
    "menus": "menyer", "carousel": "karusell", "categories": "kategorier",
    # storage
    "SD card": "SD-kort", "Free": "Ledig",
    "Podcast cache": "Podkast lagret", "Spotify cache": "Spotify lagret",
    "CPU temp": "CPU-temp",
    # now playing / carousel
    "(nothing playing)": "(ingenting spiller)",
    "live": "direkte",
    "Library is empty": "Biblioteket er tomt",
    "Nothing here yet": "Ingenting her ennå",
    "starting": "starter",
    "could not play there": "fikk ikke spilt der",
    "No token on the box.": "Ingen kode på boksen.",
    "Restart vibbd to make one.": "Start boksen på nytt.",
    # full-screen messages
    "Fetching episodes ...": "Henter episoder ...",
    "Network error — try again": "Nettverksfeil — prøv igjen",
    "Episodes are still loading —\ntry again in a moment":
        "Episodene lastes ennå —\nprøv igjen om litt",
    "Looking for speakers ...": "Leter etter høyttalere ...",
    "Failed: {e}": "Feilet: {e}",
    "Failed": "Feilet",
    "{name} is not answering\n(off or unplugged?)":
        "{name} svarer ikke\n(av eller frakoblet?)",
    "Sending sound to {name} ...": "Sender lyden til {name} ...",
    "New token? Every linked phone must be\nlinked again.  (A confirms, B cancels)":
        "Ny kode? Alle telefoner må kobles til på nytt.\n(A bekrefter, B avbryter)",
    "Please wait ...": "Vent litt ...",
    "Stopping hotspot ...": "Stopper hotspot ...",
    "Starting hotspot ...\n(scanning, ~30 s)": "Starter hotspot ...\n(søker, ~30 s)",
    "On your phone, join\n“{ssid}”\npassword: {password}":
        "Koble telefonen til\n“{ssid}”\npassord: {password}",
    "Hotspot failed — try again": "Hotspot feilet — prøv igjen",
    "Loading speakers ...": "Henter høyttalere ...",
    "Restarting ... (A confirms, B cancels)":
        "Starter på nytt ...\n(A bekrefter, B avbryter)",
    "Shutting down ... (A confirms, B cancels)":
        "Slår av ...\n(A bekrefter, B avbryter)",
    "Restarting ...": "Starter på nytt ...",
    "Shutting down ...": "Slår av ...",
    "Start {name}?\nVibb stops while it runs.\n(A confirms, B cancels)":
        "Starte {name}?\nVibb stopper så lenge.\n(A bekrefter, B avbryter)",
    "Starting {name} ...\n(first run can take a minute)":
        "Starter {name} ...\n(første gang kan ta et minutt)",
    "Could not start — see journalctl -u vibb-extra":
        "Kunne ikke starte — se journalctl -u vibb-extra",
    "Pairing the nearest speaker ... (up to 60 s)":
        "Kobler til nærmeste høyttaler ...\n(opptil 60 s)",
    "Paired!": "Koblet til!",
    "Scanning ... (~25 s)": "Søker ... (~25 s)",
    "Box is visible as a speaker for {n} min.\nStart pairing from the car's\nBluetooth menu.":
        "Boksen er synlig som høyttaler i {n} min.\nStart koblingen fra bilens Bluetooth-meny.",
    "No pairing came in — try again": "Ingen koblet seg til — prøv igjen",
    "Connecting to {name} ...": "Kobler til {name} ...",
    "Connected!": "Tilkoblet!",
    "No internet —\nreconnecting Wi-Fi ...": "Ingen internett —\nkobler til Wi-Fi ...",
    "Still no internet —\ntry again later": "Fortsatt ingen internett —\nprøv igjen senere",
    "Can't shuffle here": "Kan ikke blande her",
    "Can't seek here": "Kan ikke spole her",
}
# which MENU keys are drawn where — the fit test measures each group
MENU_TITLES = ("Settings", "Bluetooth speaker", "Nearby devices",
               "Sound out of", "Extras", "Storage", "Link phone", "Episodes")
MENU_HINTS = tuple(k for k in MENU if k.startswith(("A: ", "● ", "✓ ", "No speakers")))
# (label, widest value) pairs that share one list row
MENU_ROWS = (("Screen off after", "never"), ("Brightness", "100%"),
             ("Volume cap", "100%"), ("Auto-off (idle)", "~60 min"),
             ("Browse", "categories"), ("Language", "English"),
             ("Wi-Fi", "off"), ("Setup hotspot", "on"), ("Shut down", ""),
             ("Restart", ""), ("Box speaker", "●"), ("Look again", ""),
             ("Pair nearest", ""), ("Scan for new", ""), ("Pair from car", ""),
             ("(nothing found)", ""), ("(no extras installed)", ""),
             ("(empty library)", ""), ("▶ Play all", ""),
             ("SD card", "27 GB / 30 GB"), ("Free", "999 MB"),
             ("Podcast cache", "999 MB"), ("Spotify cache", "999 MB"),
             ("CPU temp", "99.9°C"))


def tr(text, lang="no", **holes):
    """Menu/message text -> lang. English is the key AND the fallback."""
    out = text if lang == "en" else MENU.get(text, text)
    if holes:
        try:
            out = out.format(**holes)
        except (KeyError, IndexError, ValueError):
            out = text.format(**holes)
    return out
