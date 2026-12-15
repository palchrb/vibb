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
    # AM-184: a Storytel book the Sonos could not take (a linked box gets
    # its Storytel token from the vibb server)
    "st_needs_server":       {"no": "Trenger server", "en": "Needs the server"},
    "st_on_sonos":           {"no": "Storytel på Sonos", "en": "Storytel on Sonos"},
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
    # --- AM-144: the full-screen messages, in the same box ("m_" keys:
    # the fit test holds them to 85 % of the slot — the panel's DejaVu
    # runs wider than the test container's stand-in font)
    # titles
    "m_wait":                {"no": "Vent litt",        "en": "One moment"},
    "m_connecting":          {"no": "Kobler til",       "en": "Connecting"},
    "m_connected":           {"no": "Tilkoblet!",       "en": "Connected!"},
    "m_paired":              {"no": "Koblet til!",      "en": "Paired!"},
    "m_scanning":            {"no": "Søker",            "en": "Scanning"},
    "m_sending":             {"no": "Sender lyden",     "en": "Sending to"},
    "m_hotspot":             {"no": "Hotspot",          "en": "Hotspot"},
    "m_net_error":           {"no": "Nettverksfeil",    "en": "Network error"},
    "m_not_ready":           {"no": "Ikke klar ennå",   "en": "Not ready yet"},
    "m_no_answer":           {"no": "Svarer ikke",      "en": "No answer"},
    "m_failed":              {"no": "Det gikk ikke",    "en": "Didn't work"},
    "m_not_here":            {"no": "Går ikke her",     "en": "Not here"},
    "m_off_q":               {"no": "Slå av?",          "en": "Turn off?"},
    "m_restart_q":           {"no": "Omstart?",         "en": "Restart?"},
    "m_turning_off":         {"no": "Slår av",          "en": "Turning off"},
    "m_restarting":          {"no": "Starter på nytt",  "en": "Restarting"},
    "m_start_q":             {"no": "Starte {name}?",   "en": "Start {name}?"},
    "m_new_code_q":          {"no": "Ny kode?",         "en": "New code?"},
    "m_not_now":             {"no": "Ikke nå",          "en": "Not now"},
    # lines
    "m_fetching":            {"no": "henter episoder",  "en": "fetching episodes"},
    "m_try_soon":            {"no": "prøv igjen om litt", "en": "try again soon"},
    "m_looking_sonos":       {"no": "leter etter Sonos", "en": "looking for Sonos"},
    "m_loading_speakers":    {"no": "henter høyttalere", "en": "loading speakers"},
    "m_stopping":            {"no": "stopper ...",      "en": "stopping ..."},
    "m_starting_30s":        {"no": "starter, ca. 30 s", "en": "starting, ~30 s"},
    "m_nearest_60s":         {"no": "nærmeste, 60 s",   "en": "the nearest, 60 s"},
    "m_25s":                 {"no": "ca. 25 sekunder",  "en": "about 25 seconds"},
    "m_none_came":           {"no": "ingen koblet til", "en": "no one connected"},
    "m_minute":              {"no": "kan ta et minutt", "en": "can take a minute"},
    "m_no_shuffle":          {"no": "kan ikke blande",  "en": "can't shuffle"},
    "m_no_seek":             {"no": "kan ikke spole",   "en": "can't seek"},
    "m_box_off":             {"no": "boksen skrus av",  "en": "the box turns off"},
    "m_box_restarts":        {"no": "av og på igjen",   "en": "the box restarts"},
    "m_vibb_pause":          {"no": "Vibb tar pause",   "en": "Vibb takes a break"},
    "m_phones_unlinked":     {"no": "mobiler kobles fra", "en": "unlinks all phones"},
    "m_looking_wifi":        {"no": "leter etter nett", "en": "looking for Wi-Fi"},
    "m_pause_music":         {"no": "pause musikken",   "en": "pause the music"},
    # chips
    "m_chip_turn_off":       {"no": "slå av",           "en": "turn off"},
    "m_chip_restart":        {"no": "omstart",          "en": "restart"},
    "m_chip_start":          {"no": "start",            "en": "start"},
    "m_chip_new_code":       {"no": "ny kode",          "en": "new"},
    "m_chip_cancel":         {"no": "avbryt",           "en": "cancel"},
    # hold A in now-playing: the episode from the top? (no by itself)
    "m_from_start_q":        {"no": "Fra starten?",     "en": "Start over?"},
    "m_chip_yes":            {"no": "ja",               "en": "yes"},
    "m_chip_no":             {"no": "nei",              "en": "no"},
}

# which keys are notice TITLES / LINES / CHIPS — the fit test measures each
# against the room its slot has
TITLES = ("spotify_starting", "spotify_refused", "speaker_lost", "speaker_off",
          "speaker_ready", "no_internet", "seek", "shuffle_on", "shuffle_off",
          "m_wait", "m_connecting", "m_connected", "m_paired", "m_scanning",
          "m_sending", "m_hotspot", "m_net_error", "m_not_ready",
          "m_no_answer", "m_failed", "m_not_here", "m_off_q", "m_restart_q",
          "m_turning_off", "m_restarting", "m_start_q", "m_new_code_q",
          "m_not_now", "st_needs_server", "m_from_start_q")
LINES = ("wait_a_bit", "spotify_not_ready", "ask_grownup", "turn_it_on",
         "connecting", "now_you_can_play", "spotify_needs_net",
         "output_switched", "no_sound_card", "needs_net",
         "m_fetching", "m_try_soon", "m_looking_sonos", "m_loading_speakers",
         "m_stopping", "m_starting_30s", "m_nearest_60s", "m_25s",
         "m_none_came", "m_minute", "m_no_shuffle", "m_no_seek", "m_box_off",
         "m_box_restarts", "m_vibb_pause", "m_phones_unlinked",
         "m_looking_wifi", "m_pause_music", "st_on_sonos")
# the chip rows that are drawn together (their widths add up)
CHIP_ROWS = (("chip_connect", "chip_play_here"), ("chip_retry",),
             ("chip_play_here", "chip_ok"),
             ("chip_play",), ("chip_ok",), ("chip_off", "chip_on"),
             ("m_chip_turn_off", "m_chip_cancel"),
             ("m_chip_restart", "m_chip_cancel"),
             ("m_chip_start", "m_chip_cancel"),
             ("m_chip_new_code", "m_chip_cancel"),
             ("m_chip_yes", "m_chip_no"))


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
    # AM-180: the vibb server — the settings rows and the QR screen
    "Link server": "Koble til server",
    "Server": "Server",
    "linked": "koblet til",
    "Waiting for approval…": "Venter på godkjenning…",
    "No app address on server": "Serveren mangler app-adresse",
    "Linked ✓": "Koblet til ✓",
    "Expired – try again": "Utløpt – prøv igjen",
    "Not approved": "Ikke godkjent",
    "Could not link": "Fikk ikke koblet til",
    "B: cancel": "B: avbryt",
    "B: back": "B: tilbake",
    "A: try again   B: back": "A: prøv igjen   B: tilbake",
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
    # the Wi-Fi screen (AM-150): pick, nothing saved here, radio off, and
    # why it did not look (a scan under Bluetooth audio is the crash class)
    "A: connect   B: back": "A: koble til   B: tilbake",
    "No known networks here": "Ingen kjente nett her",
    "Wi-Fi is off": "Wi-Fi er av",
    "Bluetooth is playing: no scan": "Bluetooth spiller: leter ikke",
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
    "Network": "Nettverk",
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
    # full-screen messages: only what does not fit the notice box —
    # the rest are STR "m_" keys since AM-144
    "Failed: {e}": "Feilet: {e}",
    "Failed": "Feilet",
    "On your phone, join\n“{ssid}”\npassword: {password}":
        "Koble telefonen til\n“{ssid}”\npassord: {password}",
    "Could not start — see journalctl -u vibb-extra":
        "Kunne ikke starte — se journalctl -u vibb-extra",
    "Box is visible as a speaker for {n} min.\nStart pairing from the car's\nBluetooth menu.":
        "Boksen er synlig som høyttaler i {n} min.\nStart koblingen fra bilens Bluetooth-meny.",
}
# which MENU keys are drawn where — the fit test measures each group
MENU_TITLES = ("Settings", "Bluetooth speaker", "Nearby devices",
               "Sound out of", "Extras", "Storage", "Link phone", "Episodes")
MENU_HINTS = tuple(k for k in MENU if k.startswith(
    ("A: ", "B: ", "● ", "✓ ", "No speakers", "No known", "Wi-Fi is",
     "Bluetooth is", "Waiting for", "No app address")))
# (label, widest value) pairs that share one list row
MENU_ROWS = (("Screen off after", "never"), ("Brightness", "100%"),
             ("Volume cap", "100%"), ("Auto-off (idle)", "~60 min"),
             ("Browse", "categories"), ("Language", "English"),
             ("Wi-Fi", "off"), ("Network", ""), ("Setup hotspot", "on"),
             ("Link server", ""), ("Server", "linked"),
             ("Linked ✓", ""), ("Not approved", ""), ("Could not link", ""),
             ("Shut down", ""),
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
