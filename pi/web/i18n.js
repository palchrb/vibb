/* Vibb phone app — its words in Norwegian or English.

   Like the box's own screen (pi/vibb/strings.py): the ENGLISH text is
   the key, NO maps it to Norwegian, and a text with no entry shows in
   English. T("Moved “{name}” to {dest}", {name, dest}) fills the holes.

   Static HTML is marked instead of rewritten:
     data-i18n              the element's text
     data-i18n-html         its text with <strong>/<b>/<code> inside
     data-i18n-placeholder  its placeholder
     data-i18n-title        its title
   The English in the page is the key; apply() remembers it in the
   attribute the first time, so the page can change language again
   without a reload.

   The language belongs to the PHONE (localStorage "vibb.lang"), not the
   box: Norwegian when the phone's own language is Norwegian, else
   English, until someone picks under Settings. Names of music, books,
   speakers and networks never come through here.

   tests/pwa_i18n.py keeps NO complete: every text the app shows has an
   entry, the holes match, and nothing in here is unused. */
"use strict";

(function (root) {
  const NO = {
    /* --- header, tabs, player ------------------------------------------ */
    "Battery": "Batteri",
    "Player": "Spiller",
    "Library": "Bibliotek",
    "Settings": "Innstillinger",
    "Nothing playing": "Ingenting spiller",
    "Previous": "Forrige",
    "Play/pause": "Spill/pause",
    "Next": "Neste",
    "Shuffle": "Bland",
    "Play from the beginning": "Spill fra begynnelsen",
    "Stop": "Stopp",
    "Volume": "Volum",
    "Audio out:": "Lyd ut:",
    "BT speaker": "BT-høyttaler",
    "Built-in": "Boksen",
    "Queue": "Kø",
    "✓ offline": "✓ lastet ned",
    "episode": "episode",
    "Starting {name} …": "Starter {name} …",
    "No internet — Spotify reconnects when it's back":
      "Ingen internett — Spotify kobler til igjen når nettet er tilbake",
    "source: {source}": "kilde: {source}",
    "live": "direkte",
    "Nothing to restart": "Ingenting å starte på nytt",
    "Play from the beginning? The saved position is cleared.":
      "Spille fra begynnelsen? Den lagrede plassen slettes.",
    "Starting from the beginning …": "Starter fra begynnelsen …",
    "Nothing to shuffle": "Ingenting å blande",
    "Shuffle on": "Blanding på",
    "Shuffle off": "Blanding av",
    "Volume cap: {n}%": "Maks volum: {n}%",
    "Switching output (Spotify restarts …)": "Bytter lydutgang (Spotify starter på nytt …)",
    "Audio output switched": "Lydutgang byttet",

    /* --- this phone and the box ---------------------------------------- */
    "✓ Linked to the box": "✓ Koblet til boksen",
    "Not linked — playback only": "Ikke koblet til — bare avspilling",
    "This phone isn't linked to the box": "Telefonen er ikke koblet til boksen",
    "This phone isn't linked to the box — on the box: Settings → Link phone":
      "Telefonen er ikke koblet til boksen — på boksen: Innstillinger → Koble til telefon",
    "This phone isn't linked to the box — open Vibb and link it first":
      "Telefonen er ikke koblet til boksen — åpne Vibb og koble den til først",
    "This phone is now linked to the box": "Telefonen er nå koblet til boksen",
    "Enter the token shown on the box screen": "Skriv inn koden som vises på boksens skjerm",
    "Token removed from this phone": "Koden er fjernet fra denne telefonen",
    "This phone": "Denne telefonen",
    "Settings, Wi-Fi, Bluetooth and shutdown need this phone to be linked to the box. On the box: <b>Settings → Link phone</b>, then scan the QR code. Playback works either way.":
      "Innstillinger, Wi-Fi, Bluetooth og å slå av krever at telefonen er koblet til boksen. På boksen: <b>Innstillinger → Koble til telefon</b>, og skann QR-koden. Avspilling virker uansett.",
    "Box token": "Boksens kode",
    "Link this phone": "Koble til denne telefonen",
    "Forget": "Glem",

    /* --- language ------------------------------------------------------- */
    "Remembered on this phone only. The box screen has its own language under Settings on the box.":
      "Huskes bare på denne telefonen. Skjermen på boksen har sitt eget språkvalg under Innstillinger på boksen.",

    /* --- library --------------------------------------------------------- */
    "auto": "auto",
    "newest first": "nyeste først",
    "oldest first": "eldste først",
    "follows @{user}": "følger @{user}",
    "Stop following @{user}? The section and its playlists leave the box.":
      "Slutte å følge @{user}? Kategorien og spillelistene forsvinner fra boksen.",
    "Category picture for the box's home screen": "Kategoribilde til boksens startskjerm",
    "No public playlists on the profile yet — the box checks again on every sync.":
      "Ingen offentlige spillelister på profilen ennå — boksen sjekker igjen ved hver synkronisering.",
    "The library is empty — tap Add to put the first thing on the box.":
      "Biblioteket er tomt — trykk Legg til for å sette det første på boksen.",
    "{name}: logo updated": "{name}: bildet er oppdatert",
    "Logo failed: {e}": "Bildet feilet: {e}",
    "Could not read that image": "Kunne ikke lese bildet",
    // AM-174: the library as one row per entry, with sheets
    "Add to library": "Legg i biblioteket",
    "Always from the start": "Alltid fra start",
    "Audiobooks, CDs or the kids' own recordings": "Lydbøker, CD-er eller barnas egne opptak",
    "Back": "Tilbake",
    "Change the picture": "Bytt bilde",
    "Choose a picture": "Velg bilde",
    "Close": "Lukk",
    "Don't download": "Ikke last ned",
    "Download to the box": "Last ned til boksen",
    "It needs a name": "Den må ha et navn",
    "Link or folder": "Lenke eller mappe",
    "More choices": "Flere valg",
    "Looking up the name …": "Finner navnet …",
    "Found: {name}": "Fant: {name}",
    "No name found — type one yourself": "Fant ikke noe navn — skriv et selv",
    "Order": "Rekkefølge",
    "Own files": "Egne filer",
    "Pick from your Storytel bookshelf": "Velg fra bokhylla di i Storytel",
    "Play now on the box": "Spill nå på boksen",
    "Podcast": "Podkast",
    "Public playlists show up by themselves": "Offentlige spillelister dukker opp av seg selv",
    "Remove from the library": "Fjern fra biblioteket",
    "Remove the picture": "Fjern bildet",
    "Renamed to “{name}”": "Heter nå «{name}»",
    "Show or hide": "Vis eller skjul",
    "Stop following @{user}": "Slutt å følge @{user}",
    "Category name": "Navn på kategorien",
    "“{name}” already exists, and a category that follows a Spotify profile can't be merged — pick another name": "«{name}» finnes allerede, og en kategori som følger en Spotify-profil kan ikke slås sammen — velg et annet navn",
    "“{name}” already exists. Merge them? Everything in “{from}” moves there, and “{from}” goes away.": "«{name}» finnes allerede. Slå dem sammen? Alt i «{from}» flyttes dit, og «{from}» forsvinner.",
    "Merge": "Slå sammen",
    "Pick another name": "Velg et annet navn",
    "Merged into “{name}”": "Slått sammen med «{name}»",
    "The library changed — try again": "Biblioteket ble endret — prøv igjen",
    "This category follows @{user} — the box manages what is in it.": "Kategorien følger @{user} — boksen styrer hva som ligger i den.",
    "When it starts": "Når den startes",
    "Without internet": "Uten nett",
    "downloads to the box": "lastes ned",
    "all books": "alle bøkene",
    "first {n} books": "de første {n} bøkene",
    "all episodes kept": "alle episoder lagres",
    "newest {n} kept": "nyeste {n} lagres",
    "streamed": "strømmes",
    "1 song": "1 sang",
    "{n} songs": "{n} sanger",
    "1 episode": "1 episode",
    "{n} episodes": "{n} episoder",
    "1 book": "1 bok",
    "{n} books": "{n} bøker",
    "downloaded": "lastet ned",
    "not downloaded yet": "ikke lastet ned ennå",
    "not finished downloading": "ikke ferdig lastet ned",
    "downloading {have} of {want}": "laster ned {have} av {want}",
    "downloading — {n} so far": "laster ned — {n} så langt",
    "{have} of {count} on the box": "{have} av {count} på boksen",
    "{count} on the box so far": "{count} på boksen så langt",
    "{have} of {want} on the box": "{have} av {want} på boksen",
    "all {n} on the box": "alle {n} på boksen",
    "{n} on the box": "{n} på boksen",
    "the folder is not on the box": "mappa finnes ikke på boksen",
    "the box does not get it — download on hold": "boksen får den ikke — nedlastingen er satt på vent",
    "the download does not finish — on hold": "nedlastingen blir ikke ferdig — satt på vent",
    "The box cannot find this folder.": "Boksen finner ikke denne mappa.",
    "In the folder: {count}.": "{count} i mappa.",
    "On the box: {have} of {count}.": "{have} av {count} ligger på boksen.",
    "On the box so far: {count}.": "{count} ligger på boksen så langt.",
    "Downloading now.": "Laster ned nå.",
    "Nothing of it is on the box yet.": "Ingenting av den ligger på boksen ennå.",
    "The box has been through {have} of {count}.": "Boksen har gått gjennom {have} av {count}.",
    "The box has been through {count} so far.": "Boksen har gått gjennom {count} så langt.",
    "It cannot tell whether long episodes are whole on it.": "Om lange episoder ligger hele på boksen, vet den ikke.",
    "The box has asked Spotify for this {n} times in a row and got nothing. Maybe the account has no access to it.":
      "Boksen har bedt Spotify om denne {n} ganger på rad uten å få noe. Kanskje kontoen ikke har tilgang til den.",
    "The download has stopped before the end {n} times in a row.":
      "Nedlastingen har stoppet før den var ferdig {n} ganger på rad.",
    "The box tries again in {days} days.": "Boksen prøver igjen om {days} dager.",
    "The box tries again within a day.": "Boksen prøver igjen innen et døgn.",
    "Turning the download off and on makes it ask sooner.":
      "Slår du nedlastingen av og på, spør den før.",
    "new episode": "ny episode",
    "or": "eller",
    "Playing: {name}": "Spiller: {name}",
    "Books downloaded to the box": "Bøker som lastes ned til boksen",
    "Episodes kept offline": "Episoder som lagres på boksen",
    "download all": "last ned alle",
    "first {n}": "de første {n}",
    "no offline": "ikke last ned",
    "keep all": "behold alle",
    "keep {n}": "behold {n}",
    "{name}: pre-caching for instant playback": "{name}: lastes ned, så den starter med en gang",
    "{name}: no pre-cache": "{name}: lastes ikke ned",
    "{name}: downloading every book": "{name}: laster ned alle bøkene",
    "{name}: downloading the first {n}": "{name}: laster ned de første {n}",
    "{name}: downloading {n} from where the child is":
      "{name}: laster ned {n} fra der barnet er",
    "{n} from where the child is": "{n} fra der barnet er",
    "Books": "Bøker",
    "Hearted only": "Bare hjertede",
    "Whole series": "Hele serien",
    "Whole series: every book of the series in Storytel, hearted or not.":
      "Hele serien: alle bøkene i serien på Storytel, hjertet eller ikke.",
    "{name}: the whole series, {n} books from where the child is":
      "{name}: hele serien, {n} bøker fra der barnet er",
    "{name}: only the hearted books": "{name}: bare de hjertede bøkene",
    "{name}: keeps every episode offline": "{name}: beholder alle episodene på boksen",
    "{name}: keeps the newest {n} offline": "{name}: beholder de {n} nyeste på boksen",
    "{name}: no offline copies": "{name}: lagrer ingenting på boksen",
    "from start": "fra start",
    "{name}: resumes where you left off": "{name}: fortsetter der du slapp",
    "{name}: always starts from the beginning": "{name}: starter alltid fra begynnelsen",
    "Category": "Kategori",
    "New category…": "Ny kategori…",
    "New category name:": "Navn på ny kategori:",
    "Moved “{name}” to {dest}": "Flyttet «{name}» til {dest}",
    "Remove “{name}” from the library?": "Fjerne «{name}» fra biblioteket?",
    "“{name}” follows @{user} — the box manages its contents. Pick another section.":
      "«{name}» følger @{user} — boksen styrer innholdet. Velg en annen kategori.",
    "Added “{name}”": "La til «{name}»",
    "“{name}” already exists with its own content — pick a new section name for the follow.":
      "«{name}» finnes allerede med eget innhold — velg et nytt kategorinavn.",
    "Following @{user} — {n} public playlist(s) on the way to the box":
      "Følger @{user} — offentlige spillelister på vei til boksen: {n}",

    /* --- library: your own audio ---------------------------------------- */
    "Your own audio": "Din egen lyd",
    "Upload audiobooks, ripped CDs or the kids' own recordings straight to the box — no subscription, works offline. Group files into a collection, then tap “Add to library” on it.":
      "Last opp lydbøker, CD-er du har kopiert eller barnas egne opptak rett til boksen — uten abonnement, og det virker uten nett. Samle filene i en samling, og trykk «Legg i biblioteket» på den.",
    "Collection (e.g. Ronja)": "Samling (f.eks. Ronja)",
    "Upload": "Last opp",
    "network error": "nettverksfeil",
    "{n} file": "{n} fil",
    "{n} files": "{n} filer",
    "Delete": "Slett",
    "Delete the whole “{name}” collection from the box?": "Slette hele samlingen «{name}» fra boksen?",
    "Deleted": "Slettet",
    "{free} free on the box": "{free} ledig på boksen",
    "Give the collection a name first": "Gi samlingen et navn først",
    "Pick one or more files": "Velg én eller flere filer",
    "Uploading {i}/{n}: {name}": "Laster opp {i}/{n}: {name}",
    "Done — tap “Add to library” on the collection.": "Ferdig — trykk «Legg i biblioteket» på samlingen.",
    "Uploaded {n} file": "Lastet opp {n} fil",
    "Uploaded {n} files": "Lastet opp {n} filer",
    "Failed: {e}": "Feilet: {e}",

    /* --- library: add, follow -------------------------------------------- */
    "Add": "Legg til",
    "Section (e.g. Stories)": "Kategori (f.eks. Eventyr)",
    "Name (what the kid sees)": "Navn (det barnet ser)",
    "Link or folder (Spotify, NRK, RSS, /path)": "Lenke eller mappe (Spotify, NRK, RSS, /sti)",
    "Order: automatic": "Rekkefølge: automatisk",
    "Start at the oldest (bottom)": "Start med den eldste (nederst)",
    "Start at the newest (top)": "Start med den nyeste (øverst)",
    "Offline: don't download episodes": "Uten nett: ikke last ned episoder",
    "Offline: keep newest 5": "Uten nett: behold de 5 nyeste",
    "Offline: keep newest 10": "Uten nett: behold de 10 nyeste",
    "Offline: keep newest 25": "Uten nett: behold de 25 nyeste",
    "Offline: keep newest 50": "Uten nett: behold de 50 nyeste",
    "Offline: keep all": "Uten nett: behold alle",
    "Resume where you left off": "Fortsett der du slapp",
    "Always start from the beginning": "Start alltid fra begynnelsen",
    "Follow a Spotify profile": "Følg en Spotify-profil",
    "Profile link or username": "Profillenke eller brukernavn",
    "Section on the box (e.g. Dad's picks)": "Kategori på boksen (f.eks. Pappas favoritter)",
    "Follow": "Følg",
    "The section mirrors that profile's <strong>public</strong> playlists: make a playlist public in the Spotify app and it shows up on the box by itself; make it private and it disappears. Private playlists, Liked Songs and Spotify-made editorial lists are never visible. Needs the one-time Spotify API setup in install.sh.":
      "Kategorien speiler profilens <strong>offentlige</strong> spillelister: gjør en spilleliste offentlig i Spotify-appen, så dukker den opp på boksen av seg selv; gjør den privat, så forsvinner den. Private spillelister, Likte sanger og Spotifys egne lister vises aldri. Krever Spotify API-oppsettet som gjøres én gang i install.sh.",

    /* --- Storytel --------------------------------------------------------- */
    "Storytel audiobooks": "Lydbøker fra Storytel",
    "Add your Storytel account under Settings first.": "Legg inn Storytel-kontoen din under Innstillinger først.",
    "Tap “Show my audiobooks” to pick what goes on the box.":
      "Trykk «Vis lydbøkene mine» for å velge hva som skal på boksen.",
    "Show my audiobooks": "Vis lydbøkene mine",
    "Kids' books only": "Bare barnebøker",
    "Section on the box (e.g. Audiobooks)": "Kategori på boksen (f.eks. Lydbøker)",
    "One tile per series. Books download to the box and play offline — the phone only fetches them. Add a book to your shelf in the Storytel app, then check it here to send it to the box.":
      "Én flis per serie. Bøkene lastes ned til boksen og spilles uten nett — på telefonen velger du dem bare. Legg en bok i bokhylla i Storytel-appen, og kryss den av her for å sende den til boksen.",
    "No kids' books on the shelf — untick the filter to see all.":
      "Ingen barnebøker i bokhylla — fjern haken for å se alle.",
    "Nothing on your Storytel shelf yet.": "Ingenting i Storytel-bokhylla di ennå.",
    "on the box": "på boksen",
    "downloading {done}/{total}": "laster ned {done}/{total}",
    "{n} book(s)": "Bøker: {n}",
    "Add checked to the box": "Legg de avkryssede på boksen",
    "Audiobooks": "Lydbøker",
    "Check a series first": "Kryss av en serie først",
    "Added {n} series — downloading to the box": "La til {n} serie(r) — lastes ned til boksen",
    "Already on the box — download nudged": "Allerede på boksen — nedlastingen er satt i gang igjen",
    "Connected — {n} position(s) waiting to sync": "Tilkoblet — {n} lytteposisjon(er) venter på synkronisering",
    "Connected": "Tilkoblet",
    "No account yet": "Ingen konto ennå",
    "Storytel e-mail": "E-post hos Storytel",
    "Password": "Passord",
    "Save account": "Lagre konto",
    "Back up listening positions to Storytel": "Sikkerhetskopier lytteposisjoner til Storytel",
    "Forget account": "Glem konto",
    "Stored only on the box, to download the audiobooks you pick. Positions can sync back as a backup; the box never reads them back, so a book heard on your phone won't move the box. Google/Apple sign-in accounts don't work here — use e-mail and password.":
      "Lagres bare på boksen, for å laste ned lydbøkene du velger. Lytteposisjoner kan sendes til Storytel som sikkerhetskopi; boksen leser dem aldri tilbake, så en bok du hører på telefonen flytter ikke plassen på boksen. Kontoer med Google- eller Apple-innlogging virker ikke her — bruk e-post og passord.",
    "E-mail and password, please": "Skriv inn e-post og passord",
    "Storytel connected — {n} series on your shelf": "Storytel koblet til — {n} serie(r) i bokhylla di",
    "Forget the Storytel account? Downloaded books stay on the box until you remove their tiles.":
      "Glemme Storytel-kontoen? Nedlastede bøker blir på boksen til du fjerner dem fra biblioteket.",
    "Storytel account forgotten": "Storytel-kontoen er glemt",
    "Positions will back up to Storytel": "Lytteposisjoner sikkerhetskopieres til Storytel",
    "Positions stay on the box": "Lytteposisjoner blir bare på boksen",

    /* --- settings ---------------------------------------------------------- */
    "Screen off after": "Skjerm av etter",
    "never": "aldri",
    "Screen brightness": "Lysstyrke på skjermen",
    "Auto-off when idle": "Slå av selv når den står stille",
    "Continue after power-on": "Fortsett etter påslag",
    // AM-175: the settings rows
    "Screen": "Skjerm",
    "Sound": "Lyd",
    "Power": "Strøm",
    "Wi-Fi saving": "Wi-Fi-sparing",
    "Volume cap": "Maks volum",
    "Child safety, every output": "Barnesikring, gjelder alle utganger",
    "under 24 hours": "under 24 timer",
    "under 12 hours": "under 12 timer",
    "under 8 hours": "under 8 timer",
    "under 4 hours": "under 4 timer",
    "under 2 hours": "under 2 timer",
    "under 1 hour": "under 1 time",
    "If it was off for less than this — otherwise the menu": "Hvis den har vært av kortere enn dette — ellers starter den i menyen",
    "Keep Wi-Fi awake": "Hold Wi-Fi våken",
    "While Bluetooth plays": "Mens Bluetooth spiller",
    "on": "på",
    "What does this mean?": "Hva betyr dette?",
    "About switching account": "Om å bytte konto",
    "Advanced: the Soloist key": "Avansert: Soloist-nøkkelen",
    "always": "alltid",
    "Browsing style (on the box screen)": "Visning (på boksens skjerm)",
    "text menus": "tekstmenyer",
    "one big carousel (all)": "én stor karusell (alt)",
    "category carousel": "kategorikarusell",
    "Wi-Fi off when no known network": "Wi-Fi av uten kjent nett",
    "after 5 min": "etter 5 min",
    "after 15 min": "etter 15 min",
    "after 30 min": "etter 30 min",
    "after 60 min": "etter 60 min",
    "On: Wi-Fi skips its power-save naps during Bluetooth playback — fewer radio handovers that can glitch the Bluetooth chip, at the cost of roughly 15–20% shorter listening time on battery. Irrelevant when Wi-Fi is off entirely.":
      "På: Wi-Fi tar ikke strømsparepauser mens Bluetooth spiller — færre radiobytter som kan gi hakk i Bluetooth-lyden, men omtrent 15–20 % kortere spilletid på batteri. Har ingen betydning når Wi-Fi er helt av.",
    "Look for known Wi-Fi while off": "Let etter kjent Wi-Fi mens det er av",
    "every 10 min": "hvert 10. min",
    "only when I reconnect": "bare når jeg kobler til igjen",
    "Spotify cache size": "Plass til Spotify-lagring",
    "Spotify sound quality": "Lydkvalitet i Spotify",
    "96 kbps (saver data)": "96 kbps (sparer data)",
    "160 kbps (normal)": "160 kbps (normal)",
    "320 kbps (best)": "320 kbps (best)",
    "Changing quality restarts Spotify on the box — if music is playing it stops and resumes from the same spot on the next play. Best quality streams about twice the data of normal; already cached songs are unaffected.":
      "Når du bytter kvalitet, starter Spotify på boksen på nytt — spiller det musikk, stopper den og fortsetter fra samme sted neste gang du trykker spill. Beste kvalitet bruker omtrent dobbelt så mye data som normal; sanger som allerede er lagret, endres ikke.",
    "The sound quality on this box follows the download quality you have chosen in the Spotify app (Settings → Audio quality → Download).":
      "Lydkvaliteten på denne boksen følger nedlastingskvaliteten du har valgt i Spotify-appen (Innstillinger → Lydkvalitet → Last ned).",
    "Saved": "Lagret",

    /* --- settings: Spotify -------------------------------------------------- */
    "Switch account": "Bytt konto",
    "Soloist API key": "Soloist API-nøkkel",
    "Save key": "Lagre nøkkel",
    "Forget key": "Glem nøkkel",
    "Pair with the Spotify app": "Koble til Spotify-appen",
    "Update Spotify now": "Oppdater Spotify nå",
    "Generated on Spotify's developer dashboard by the account this box should play for (Premium). Saved on the box only; the engine restarts with it.":
      "Lages på Spotifys utviklersider av kontoen boksen skal spille for (Premium). Lagres bare på boksen; Spotify på boksen starter på nytt med den.",
    "The box locks to one account so no passing phone can take it over. Switch account opens it briefly: pick the box under Devices in the Spotify app (same Wi-Fi) with the account you want — it logs in, stays remembered, and re-locks on its own.":
      "Boksen låser seg til én konto, så ingen telefon som er innom kan ta den over. Bytt konto åpner den en kort stund: velg boksen under Enheter i Spotify-appen (samme Wi-Fi) med kontoen du vil bruke — den logger inn, huskes, og låser seg igjen av seg selv.",
    "Needs a Soloist API key — paste it below.": "Trenger en Soloist API-nøkkel — lim den inn under.",
    "Spotify rejected the API key — paste a new one.": "Spotify godtok ikke API-nøkkelen — lim inn en ny.",
    "Key saved. Pick the box under Devices in the Spotify app to pair.":
      "Nøkkelen er lagret. Velg boksen under Enheter i Spotify-appen for å koble til.",
    "Spotify's build has expired — the box is fetching a new one.":
      "Spotify-versjonen er utløpt — boksen henter en ny.",
    "Spotify could not bind its audio output — check the audio stack.":
      "Spotify fikk ikke tak i lydutgangen — sjekk lydoppsettet.",
    "No internet — Spotify reconnects when it's back.":
      "Ingen internett — Spotify kobler til igjen når nettet er tilbake.",
    "Soloist {version} · {days} days left": "Soloist {version} · {days} dager igjen",
    "Soloist {version} · 1 day left": "Soloist {version} · 1 dag igjen",
    "Soloist {version} · expired": "Soloist {version} · utløpt",
    "New version downloaded: {version}": "Ny versjon lastet ned: {version}",
    "Newer build of the same version: {version}": "Nyere utgave av samme versjon: {version}",
    "Installs when the box is not playing": "Installeres når boksen ikke spiller",
    "{bad} did not work on this box — went back to {good} ({date})":
      "{bad} fungerte ikke på denne boksen — gikk tilbake til {good} ({date})",
    "Fetching the new Spotify build…": "Henter ny Spotify-versjon…",
    "Already fetching — give it a minute": "Henter allerede — vent et minutt",
    "Open the Spotify app on this Wi-Fi and pick the box under Devices":
      "Åpne Spotify-appen på dette Wi-Fi-nettet og velg boksen under Enheter",
    "Paste the API key first": "Lim inn API-nøkkelen først",
    "Save this key in your password manager now:": "Lagre denne nøkkelen i passordbehandleren din nå:",
    "The box keeps it but never shows it again. Use this key?":
      "Boksen beholder den, men viser den aldri igjen. Bruke denne nøkkelen?",
    "Key saved — Spotify engine restarting": "Nøkkelen er lagret — Spotify starter på nytt",
    "Forget the Soloist API key? Spotify stops until a new one is saved.":
      "Glemme Soloist API-nøkkelen? Spotify stopper til en ny er lagret.",
    "Key forgotten": "Nøkkelen er glemt",
    "Open for login as {user} — locking shortly…": "Åpen for innlogging som {user} — låses snart…",
    "Open — pick the box under Devices in the Spotify app": "Åpen — velg boksen under Enheter i Spotify-appen",
    "Locked to {user} — no one else can take the box": "Låst til {user} — ingen andre kan ta over boksen",
    "Not logged in — tap Switch account to open for login":
      "Ikke logget inn — trykk Bytt konto for å åpne for innlogging",
    "Log the box out of Spotify? Afterwards, pick the box under Devices in the Spotify app with the account you want.":
      "Logge boksen ut av Spotify? Etterpå velger du boksen under Enheter i Spotify-appen med kontoen du vil bruke.",
    "Logged out — pick the box in the Spotify app": "Logget ut — velg boksen i Spotify-appen",

    /* --- settings: Bluetooth -------------------------------------------------- */
    "Bluetooth speaker": "Bluetooth-høyttaler",
    "Scan for new": "Søk etter nye",
    "Pair nearest": "Koble til nærmeste",
    "Pair from car": "Koble til fra bilen",
    "Put the speaker in pairing mode first. “Scan” lists nearby devices so you can pick one; “Pair nearest” automatically connects to the single audio device in pairing mode (~30–60 s). “Pair from car” makes the box visible for ~2 minutes — start the pairing from the car’s Bluetooth menu, then pick the car as speaker when it appears above.":
      "Sett høyttaleren i paringsmodus først. «Søk etter nye» viser enheter i nærheten, så du kan velge en; «Koble til nærmeste» kobler automatisk til den ene lydenheten som står i paringsmodus (~30–60 s). «Koble til fra bilen» gjør boksen synlig i ~2 minutter — start tilkoblingen fra Bluetooth-menyen i bilen, og velg bilen som høyttaler når den dukker opp over.",
    "Active: {name} (connected)": "Aktiv: {name} (tilkoblet)",
    "Active: {name} (not connected now)": "Aktiv: {name} (ikke tilkoblet nå)",
    "No speaker selected yet.": "Ingen høyttaler valgt ennå.",
    "paired": "paret",
    "not a speaker": "ikke en høyttaler",
    "Active": "Aktiv",
    "Connect": "Koble til",
    "Connecting to {name} …": "Kobler til {name} …",
    "Disconnect": "Koble fra",
    "Disconnecting …": "Kobler fra …",
    "Rename": "Gi nytt navn",
    "Name for this speaker (blank resets to the factory name):":
      "Navn på denne høyttaleren (tomt felt gir fabrikknavnet tilbake):",
    "Name for this device (blank resets to the factory name):":
      "Navn på denne enheten (tomt felt gir fabrikknavnet tilbake):",
    "Renaming …": "Gir nytt navn …",
    "Forget “{name}”? This removes the pairing.": "Glemme «{name}»? Da fjernes paringen.",
    "Forgetting …": "Glemmer …",
    "Failed": "Feilet",
    "Pairing …": "Kobler til …",
    "Scanning and pairing the nearest speaker …": "Søker og kobler til nærmeste høyttaler …",
    "Visible … (~2 min)": "Synlig … (~2 min)",
    "Box is visible — start the pairing from the car’s Bluetooth menu …":
      "Boksen er synlig — start tilkoblingen fra Bluetooth-menyen i bilen …",
    "Scanning … (~25 s)": "Søker … (~25 s)",
    "No new devices found — is the speaker in pairing mode and nearby?":
      "Fant ingen nye enheter — står høyttaleren i paringsmodus og i nærheten?",
    "Pair and connect": "Koble til",
    "Pairing and connecting to {name} …": "Kobler til {name} …",

    /* --- settings: Wi-Fi ---------------------------------------------------- */
    "Scan for networks": "Søk etter nett",
    "Reconnect": "Koble til igjen",
    "Setup hotspot": "Oppsett-hotspot",
    "Stop hotspot": "Stopp hotspot",
    "Add network by name (SSID)": "Legg til nett med navn (SSID)",
    "Password (blank = open network)": "Passord (tomt = åpent nett)",
    "Save network": "Lagre nett",
    "“Save network” stores it without needing it in range — pre-add the cabin or grandparent Wi-Fi before travelling, and the box joins it by itself on arrival. Joining another network moves the box: reconnect your phone to that network and reopen this page (vibb.local or the new IP). “Reconnect” turns the radio back on and restarts the auto-off timer — same as toggling Wi-Fi on from the box’s screen.":
      "«Lagre nett» lagrer nettet uten at det må være i nærheten — legg inn Wi-Fi på hytta eller hos besteforeldrene før dere reiser, så kobler boksen seg til selv når dere kommer fram. Når boksen kobler til et annet nett, flytter den seg dit: koble telefonen til det samme nettet og åpne siden på nytt (vibb.local eller den nye IP-adressen). «Koble til igjen» slår radioen på igjen og starter tiden til Wi-Fi slår seg av på nytt — det samme som å slå på Wi-Fi fra skjermen på boksen.",
    "Setup hotspot active: {ssid}": "Oppsett-hotspot aktiv: {ssid}",
    "Connected to {ssid} ({ip})": "Koblet til {ssid} ({ip})",
    "no IP": "ingen IP",
    "getting IP …": "henter IP …",
    "On — not connected to any network": "På — ikke koblet til noe nett",
    "Wi-Fi is off": "Wi-Fi er av",
    "Start the setup hotspot? The box LEAVES the current network — connect your phone to the hotspot (see the name/password in the next toast) to reach this page again.":
      "Starte oppsett-hotspot? Boksen FORLATER nettet den er på — koble telefonen til hotspoten (navn og passord står i neste melding) for å nå denne siden igjen.",
    "Hotspot: {ssid} — password: {password}": "Hotspot: {ssid} — passord: {password}",
    "Hotspot failed": "Hotspot feilet",
    "Hotspot stopped": "Hotspot stoppet",
    "Lost contact — the box is now the hotspot; join it and reload.":
      "Mistet kontakten — boksen er nå hotspoten; koble til den og last siden på nytt.",
    "Turn Wi-Fi off? This page loses contact with the box until Wi-Fi is back on (via the screen or a reboot).":
      "Slå av Wi-Fi? Denne siden mister kontakten med boksen til Wi-Fi er på igjen (fra skjermen eller etter en omstart).",
    "Turn Wi-Fi off": "Slå av Wi-Fi",
    "Turn Wi-Fi on": "Slå på Wi-Fi",
    "Wi-Fi on": "Wi-Fi på",
    "Wi-Fi off": "Wi-Fi av",
    "WPA password must be 8-63 characters": "WPA-passord må ha 8–63 tegn",
    "Wi-Fi on — reconnecting…": "Wi-Fi på — kobler til igjen…",
    "Scanning …": "Søker …",
    "Scan failed": "Søket feilet",
    "No networks found.": "Fant ingen nett.",
    "saved": "lagret",
    "Join": "Koble til",
    "Forget the saved network “{ssid}”?": "Glemme det lagrede nettet «{ssid}»?",
    "Forgotten": "Glemt",
    "Password for “{ssid}”:": "Passord for «{ssid}»:",
    "Joining {ssid} … the box may move networks (reconnect your phone if this page stops responding)":
      "Kobler til {ssid} … boksen kan bytte nett (koble telefonen til det samme nettet hvis siden slutter å svare)",
    "Lost contact — if the box joined the new network, reconnect your phone to it and reload.":
      "Mistet kontakten — hvis boksen byttet til det nye nettet, koble telefonen til det og last siden på nytt.",

    /* --- settings: system ------------------------------------------------------ */
    "System": "System",
    "Restart": "Start på nytt",
    "Shut down": "Slå av",
    "Shut down the box?": "Slå av boksen?",
    "Shutting down …": "Slår av …",
    "Restart the box?": "Starte boksen på nytt?",
    "Restarting …": "Starter på nytt …",
    "unknown": "ukjent",
    "charging": "lader",
    "Battery voltage": "Batterispenning",
    "Charge current": "Ladestrøm",
    "Power draw": "Strømforbruk",
    "On battery": "På batteri",
    "{h} h {m} min": "{h} t {m} min",
    "This charge": "Denne ladingen",
    "{t} on": "{t} på",
    "Last charge": "Forrige lading",
    "SD card free": "Ledig på SD-kort",
    "{free} of {total}": "{free} av {total}",
    "Podcast cache": "Podkast lagret",
    "Spotify cache": "Spotify lagret",
    "on (not connected)": "på (ikke tilkoblet)",
    "off": "av",
    "CPU temp": "CPU-temp",
    "Bluetooth crashes": "Bluetooth-kræsj",
    "{n} in {h} h of Bluetooth": "{n} på {h} t med Bluetooth",
    "Last crash": "Siste kræsj",
    "Box": "Boks",

    /* --- backup (the card in Settings, and backup.html) ---------------------- */
    "Backup": "Sikkerhetskopi",
    "Keep a copy of the library, settings, logins and every child’s place in every book — so a dead SD card costs an evening, not the whole box.":
      "Ta vare på en kopi av biblioteket, innstillingene, innloggingene og hvor hvert barn er i hver bok — så et ødelagt SD-kort koster en kveld, ikke hele boksen.",
    "Backup & restore …": "Sikkerhetskopi og gjenoppretting …",
    "Vibb — Backup": "Vibb — Sikkerhetskopi",
    "Backs up the library, settings, RFID cards, the Storytel and Spotify logins, and every child's place in every book. Downloaded audio is left out — it can be fetched again.":
      "Tar kopi av biblioteket, innstillingene, RFID-kortene, innloggingene til Storytel og Spotify, og hvor hvert barn er i hver bok. Nedlastet lyd tas ikke med — den kan hentes på nytt.",
    "Status": "Status",
    "Checking…": "Sjekker…",
    "Where backups go": "Hvor kopiene lagres",
    "Backups are stored with <strong>restic</strong>, which encrypts them before they leave the box. restic reaches your storage through <strong>rclone</strong>, so any provider rclone supports works — S3, Backblaze B2, Nextcloud/WebDAV, Jottacloud, Drive, Dropbox, SFTP.":
      "Kopiene lagres med <strong>restic</strong>, som krypterer dem før de forlater boksen. restic når lagringen din gjennom <strong>rclone</strong>, så alle leverandører rclone støtter virker — S3, Backblaze B2, Nextcloud/WebDAV, Jottacloud, Drive, Dropbox, SFTP.",
    "On your own computer run <code>rclone config</code> to create a remote (that step also handles providers that need a browser login), then paste the resulting block from <code>rclone.conf</code> below.":
      "Kjør <code>rclone config</code> på din egen datamaskin for å lage et lagringssted («remote») — der ordnes også leverandører som krever innlogging i nettleser. Lim så inn blokken du får i <code>rclone.conf</code> under.",
    "rclone remote config": "rclone-oppsett for lagringsstedet",
    "Folder in that remote": "Mappe på lagringsstedet",
    "Repository password": "Passord for kopiene",
    "encrypts the backup": "krypterer sikkerhetskopien",
    "This password encrypts the repository. <strong>Write it down.</strong> Without it the backup cannot be read — not by us, not by anyone. It is stored on the box so backups can run unattended.":
      "Dette passordet krypterer kopiene. <strong>Skriv det ned.</strong> Uten det kan sikkerhetskopien ikke leses — ikke av oss, ikke av noen. Det lagres på boksen, så kopieringen kan gå av seg selv.",
    "Save and connect": "Lagre og koble til",
    "Back up now": "Ta kopi nå",
    "Backups also run on their own a few times a day.": "Boksen tar også kopi av seg selv noen ganger om dagen.",
    // phase 5: a box linked to a vibb server keeps its places there
    "Linked to a server: bookmarks and settings are kept there": "Tilkoblet server: bokmerker og innstillinger ligger der",
    "Back up on its own": "Ta kopi av seg selv",
    "Restore": "Gjenopprett",
    "Replaces this box's library, settings, logins and bookmarks with a saved copy, then <strong>reboots</strong>. The box keeps its own QR code — restoring never brings back an old one — and a Bluetooth speaker has to be paired again.":
      "Erstatter bibliotek, innstillinger, innlogginger og bokmerker på denne boksen med en lagret kopi, og <strong>starter boksen på nytt</strong>. Boksen beholder sin egen QR-kode — en gjenoppretting henter aldri tilbake en gammel — og Bluetooth-høyttaleren må kobles til på nytt.",
    "Backup to restore": "Kopi som skal gjenopprettes",
    "Show backups": "Vis kopier",
    "Press “Show backups”": "Trykk «Vis kopier»",
    "Restore and reboot": "Gjenopprett og start på nytt",
    "No storage connected yet — set one up below.": "Ingen lagring koblet til ennå — sett den opp under.",
    "Connected to {repo}": "Koblet til {repo}",
    "last backup {when}": "siste kopi {when}",
    "no successful backup yet": "ingen vellykket kopi ennå",
    "last attempt failed: {e}": "siste forsøk feilet: {e}",
    "No backups yet": "Ingen kopier ennå",
    "Enter a repository password": "Skriv inn et passord for kopiene",
    "your remote": "ditt lagringssted",
    "Save this in your password manager now:": "Lagre dette i passordbehandleren din nå:",
    "Repository password:": "Passord for kopiene:",
    "Backup location:": "Lagringssted:",
    "Without this password the backup cannot be read — not by us, not by anyone. It is the one thing that is not in the backup itself.":
      "Uten dette passordet kan sikkerhetskopien ikke leses — ikke av oss, ikke av noen. Det er det eneste som ikke ligger i selve kopien.",
    "Use this password?": "Bruke dette passordet?",
    "Storage connected": "Lagring koblet til",
    "Backing up…": "Tar kopi…",
    "Backed up {n} files.": "Tok kopi av {n} filer.",
    "No backup selected": "Ingen kopi valgt",
    "Replace this box's library, settings, logins and bookmarks with the selected backup, then reboot?":
      "Erstatte bibliotek, innstillinger, innlogginger og bokmerker på denne boksen med den valgte kopien, og starte på nytt?",
    "Restoring…": "Gjenoppretter…",
    "Restored {n} files — the box is rebooting.": "Gjenopprettet {n} filer — boksen starter på nytt.",
    "Loading…": "Laster…",

    /* --- the server's phone app, and a linked box's library (AM-181) ---- */
    "No box is linked yet": "Ingen boks er koblet til ennå",
    "On the box: Settings → Link server. Scan the QR code it shows with this phone and approve.":
      "På boksen: Innstillinger → Koble til server. Skann QR-koden den viser med denne telefonen, og godkjenn.",
    "One box is waiting to be approved — scan the QR code on its screen.":
      "En boks venter på godkjenning — skann QR-koden på skjermen dens.",
    "{n} boxes are waiting to be approved — scan the QR code on each screen.":
      "{n} bokser venter på godkjenning — skann QR-koden på skjermen til hver.",
    "just now": "akkurat nå",
    "{n} min ago": "for {n} min siden",
    "{n} h ago": "for {n} t siden",
    "{n} days ago": "for {n} dager siden",
    "online": "på nett",
    "last seen {ago}": "sist sett {ago}",
    "not seen yet": "ikke sett ennå",
    "Address": "Adresse",
    "Version": "Versjon",
    "Open the box (same Wi-Fi)": "Åpne boksen (samme Wi-Fi)",
    "The box's own settings, the queue and playing any link are on its own page, on the same Wi-Fi as the box.":
      "Boksens egne innstillinger, køen og avspilling av lenker er på dens egen side, på samme Wi-Fi som boksen.",
    /* phase 4b: the player card through the server */
    "Not available via the server": "Ikke tilgjengelig via serveren",
    "{box} is not online": "{box} er ikke på nett",
    "{box} must be updated for remote control": "{box} må oppdateres for fjernstyring",
    "{box} did not answer": "{box} svarte ikke",
    "The box said no ({code})": "Boksen sa nei ({code})",
    "answer {s} s": "svar {s} s",
    "Not online · {seen}": "Ikke på nett · {seen}",
    "Asking the box …": "Spør boksen …",
    "The box knows no Sonos speaker": "Boksen kjenner ingen Sonos-høyttaler",
    "Play on {box}": "Spill på {box}",
    "Boxes": "Bokser",
    "Hidden copies": "Skjulte kopier",
    "Server": "Server",
    "Server address (https://…)": "Serveradresse (https://…)",
    "Save address": "Lagre adresse",
    "Link on the box: Settings → Link server.": "Koble til på boksen: Innstillinger → Koble til server.",
    "Open the server app": "Åpne serverappen",
    "Unlink from server": "Koble fra server",
    "The box keeps its library and runs on its own. Storytel is logged in here again.":
      "Boksen beholder biblioteket og klarer seg selv. Storytel logges inn her igjen.",
    "Unlink": "Koble fra",
    "Linked · last contact {ago}": "Koblet til · sist kontakt {ago}",
    "Linked · no contact yet": "Koblet til · ingen kontakt ennå",
    "Not linked": "Ikke koblet til",
    "Not in use: the box runs on its own": "Ikke i bruk: boksen klarer seg selv",
    "Server address saved": "Serveradressen er lagret",
    "Server address removed": "Serveradressen er fjernet",
    "Unlinked: the box runs on its own": "Koblet fra: boksen klarer seg selv",
    "1 entry · {size}": "1 oppføring · {size}",
    "{n} entries · {size}": "{n} oppføringer · {size}",
    "Not on {box}": "Ikke på {box}",
    "On {box}": "På {box}",
    "Status from {box} · last seen {ago}": "Status fra {box} · sist sett {ago}",
    "{box} has not said yet what is on it": "{box} har ikke sagt ennå hva som er på den",
    "“{name}” goes to {box}": "«{name}» legges på {box}",
    "“{name}” is taken off {box}": "«{name}» tas av {box}",
    "Remove “{name}” from the library — from every box?":
      "Fjerne «{name}» fra biblioteket — fra alle boksene?",
    "This category follows @{user} — the server manages what is in it.":
      "Denne kategorien følger @{user} — serveren styrer hva som er i den.",
    "Upload on the box (same Wi-Fi)": "Last opp på boksen (samme Wi-Fi)",
    "Your own files are uploaded on the box itself, from its own page on the same Wi-Fi. The collections on the chosen box show here — tap “Add to library” on one.":
      "Egne filer lastes opp på selve boksen, fra dens egen side på samme Wi-Fi. Samlingene på den valgte boksen vises her — trykk «Legg i biblioteket» på en av dem.",
    "Stored on the server, to show your Storytel shelf here. The boxes download the books with their own login.":
      "Lagres på serveren, for å vise Storytel-hylla di her. Boksene laster ned bøkene med sin egen innlogging.",
    "asked {ago}": "spurte {ago}",
    // AM-185: the short orange lines at the top, and a linked box's own page
    "Server: Storytel login refused": "Serveren: Storytel-innloggingen ble avvist",
    "{box}: waiting for approval": "{box}: venter på godkjenning",
    "{box}: not seen for {n} days": "{box}: ikke sett på {n} dager",
    "{box}: Storytel login refused": "{box}: Storytel-innloggingen ble avvist",
    "{box}: under 1 GB free": "{box}: under 1 GB ledig",
    "The login is kept on the server": "Innloggingen ligger på serveren",
    "Scan the QR code on the box to approve": "Skann QR-koden på boksen for å godkjenne",
    "Approve": "Godkjenn",
    "Deny": "Avvis",
    "“{name}” was turned away": "«{name}» ble avvist",
    "Name": "Navn",
    "Unlink this box": "Koble fra denne boksen",
    "“{name}” stops getting its library from here and keeps the one it has, on its own. It can be linked again from the box's screen.":
      "«{name}» slutter å hente biblioteket herfra og beholder det den har, på egen hånd. Den kan kobles til igjen fra skjermen på boksen.",
    "Unlink “{name}”": "Koble fra «{name}»",
    "Cancel": "Avbryt",
    "“{name}” is unlinked": "«{name}» er koblet fra",
    "Remove this box": "Fjern boksen",
    "“{name}” leaves this list, with what it last reported and the choice of what it has. If it is still linked, it runs on its own the next time it is on, with the library it has. It can be linked again from the box's screen.":
      "«{name}» forsvinner fra lista, med det den sist meldte og valget av hva den har. Er den fortsatt koblet til, klarer den seg selv neste gang den er på, med biblioteket den har. Den kan kobles til igjen fra skjermen på boksen.",
    "Remove “{name}”": "Fjern «{name}»",
    "“{name}” is removed": "«{name}» er fjernet",
    "Link a box": "Koble til en boks",
    "This box is no longer waiting: it was answered already, or the code is more than 10 minutes old. Start again on the box: Settings → Link server.":
      "Denne boksen venter ikke lenger: den er allerede besvart, eller koden er mer enn 10 minutter gammel. Start på nytt på boksen: Innstillinger → Koble til server.",
    "Link “{name}”?": "Koble til «{name}»?",
    "The box gets its library from here, and this app shows what is on it. Only approve a box you have in front of you.":
      "Boksen får biblioteket sitt herfra, og denne appen viser hva som er på den. Godkjenn bare en boks du har foran deg.",
    "“{name}” is linked": "«{name}» er koblet til",
    // phase 5: bookmarks on the server, and replacing a box
    "New box": "Ny boks",
    "Replaces {name}": "Erstatter {name}",
    "“{name}” takes over the library, settings, Wi-Fi networks and bookmarks of “{old}”, which is unlinked.":
      "«{name}» tar over biblioteket, innstillingene, Wi-Fi-nettene og bokmerkene til «{old}», som kobles fra.",
    "Bookmarks": "Bokmerker",
    "{n}, last saved {ago}": "{n}, sist lagret {ago}",
    "The bookmarks of “{name}” are deleted too. If it is to be replaced, approve the new box as its replacement first.":
      "Bokmerkene til «{name}» slettes også. Skal den erstattes, godkjenn den nye boksen som erstatning først.",
    "The library is managed by the server": "Biblioteket styres av serveren",
    "The library is managed by the server — change it in the server app.":
      "Biblioteket styres av serveren — endre det i server-appen.",
    "Open the server app": "Åpne server-appen",
    "Last fetched from the server {ago}": "Sist hentet fra serveren {ago}",
    "The library is empty — add things in the server app.":
      "Biblioteket er tomt — legg til i server-appen.",
    "Upload your own audio": "Last opp egne lydfiler",
    // AM-188: Wi-Fi in advance, on the server
    "Network name": "Navn på nettet",
    "Hidden network": "Skjult nett",
    "Add network": "Legg til nett",
    "Each box saves it the next time it is on. Then the password is deleted here.":
      "Hver boks lagrer nettet neste gang den er på. Da slettes passordet her.",
    "Networks {box} knows": "Nett {box} kjenner",
    "{box} has not said yet which networks it knows": "{box} har ikke sagt ennå hvilke nett den kjenner",
    "connected now": "tilkoblet nå",
    "Waiting for {box}": "Venter på {box}",
    "Not saved on {box}": "Ikke lagret på {box}",
    "Remove": "Fjern",
    "Pick at least one box": "Velg minst én boks",
    "“{name}” is saved on the server": "«{name}» er lagret på serveren",
    // 4c: the chosen box's settings, kept on the server
    "Settings for {box}": "Innstillinger for {box}",
    "{box} has not sent its settings yet": "{box} har ikke sendt innstillingene sine ennå",
    "{box} takes a change the next time it is on.": "{box} tar i bruk en endring neste gang den er på.",
    "Saved — {box} takes it the next time it is on": "Lagret — {box} tar det i bruk neste gang den er på",
    // the Soloist key, set once on the server
    "Remove key": "Fjern nøkkel",
    "Kept on the server and given to every Soloist box the next time it is on, also boxes linked later. It is never shown again.":
      "Lagres på serveren og gis til hver Soloist-boks neste gang den er på, også bokser som kobles til senere. Den vises aldri igjen.",
    "Not a Soloist box — it does not need the key": "Ikke en Soloist-boks — den trenger ikke nøkkelen",
    "Could not save the key on {box}": "Kunne ikke lagre nøkkelen på {box}",
    "Uses a key set on the box itself": "Bruker en nøkkel satt på selve boksen",
    "Has the key": "Har nøkkelen",
    "A key is saved on the server (changed {date})": "En nøkkel er lagret på serveren (endret {date})",
    "No key on the server": "Ingen nøkkel på serveren",
    "The server keeps it but never shows it again. Use this key?":
      "Serveren tar vare på den, men viser den aldri igjen. Bruke denne nøkkelen?",
    "Key saved — the Soloist boxes take it the next time they are on":
      "Nøkkelen er lagret — Soloist-boksene tar den i bruk neste gang de er på",
    "Remove the key from the server and from the boxes that got it from here? Spotify stops on them until a new one is saved.":
      "Fjerne nøkkelen fra serveren og fra boksene som fikk den herfra? Spotify stopper på dem til en ny er lagret.",
    "Key removed": "Nøkkelen er fjernet",
    // "Nytt": the bell in the header and its sheet (server/news.py)
    "News": "Nytt",
    "Last 30 days · all boxes": "Siste 30 dager · alle bokser",
    "Needs you": "Trenger deg",
    "Today": "I dag",
    "Yesterday": "I går",
    "Sunday": "Søndag",
    "Monday": "Mandag",
    "Tuesday": "Tirsdag",
    "Wednesday": "Onsdag",
    "Thursday": "Torsdag",
    "Friday": "Fredag",
    "Saturday": "Lørdag",
    "Not online since {when}": "Har ikke vært på nett siden {when}",
    "The server's Storytel login was refused": "Serverens Storytel-innlogging ble avvist",
    "The Storytel login was refused": "Storytel-innloggingen ble avvist",
    "The box can't get it — the download is on hold": "Boksen får den ikke — nedlastingen er satt på vent",
    "New playlist from @{user}": "Ny spilleliste fra @{user}",
    "New playlist": "Ny spilleliste",
    "{n} new books": "{n} nye bøker",
    "New book: «{title}»": "Ny bok: «{title}»",
    "New book": "Ny bok",
    "{n} new episodes": "{n} nye episoder",
    "New episode: «{title}»": "Ny episode: «{title}»",
    "New episode": "Ny episode",
    "✓ downloaded": "✓ lastet ned",
    "⋯ waiting for the box (it fetches when it is on)": "⋯ venter på boksen (den henter når den er på)",
    "↓ the box has been through it, Spotify fetches it as it plays":
      "↓ boksen har gått gjennom den, Spotify henter den mens den spilles",
    "a name alone: the box cannot say": "bare navnet: boksen kan ikke si det",
    "! needs you": "! trenger deg",
    "The dot: new since you last looked here.": "Punktet: nytt siden du sist så her.",
    "Nothing new in the last 30 days.": "Ikke noe nytt de siste 30 dagene.",
  };

  const LANGS = ["no", "en"];
  const LANG_KEY = "vibb.lang";

  /* localStorage can be absent or throw (Safari private browsing) — the
     page must still come up, in the phone's own language. Only the READ
     lives here (backup.html has no app.js); app.js stores the choice
     through its own storeSet(). */
  function stored() {
    try { return root.localStorage.getItem(LANG_KEY) || ""; }
    catch (e) { return ""; }
  }

  function phoneLang() {
    let l = "";
    try { l = String(root.navigator.language || "").toLowerCase(); }
    catch (e) { /* no navigator */ }
    return /^(nb|nn|no)(-|$)/.test(l) ? "no" : "en";
  }

  let LANG = LANGS.includes(stored()) ? stored() : phoneLang();

  function T(text, holes) {
    let out = text;
    if (LANG === "no" && Object.prototype.hasOwnProperty.call(NO, text)) {
      out = NO[text];
    }
    if (!holes) return out;
    return out.replace(/\{(\w+)\}/g,
      (m, k) => (k in holes ? String(holes[k]) : m));
  }

  const squash = (s) => String(s || "").replace(/\s+/g, " ").trim();

  /* One kind of mark: read the English (once), write the translation. */
  function each(doc, attr, read, write) {
    doc.querySelectorAll("[" + attr + "]").forEach((el) => {
      let key = el.getAttribute(attr);
      if (!key) {
        key = squash(read(el));
        el.setAttribute(attr, key);
      }
      if (key) write(el, T(key));
    });
  }

  function apply() {
    const doc = root.document;
    if (!doc) return;
    doc.documentElement.lang = LANG === "no" ? "nb" : "en";
    each(doc, "data-i18n",
      (el) => el.textContent, (el, s) => { el.textContent = s; });
    each(doc, "data-i18n-html",
      (el) => el.innerHTML, (el, s) => { el.innerHTML = s; });
    each(doc, "data-i18n-placeholder",
      (el) => el.getAttribute("placeholder"),
      (el, s) => el.setAttribute("placeholder", s));
    each(doc, "data-i18n-title",
      (el) => el.getAttribute("title"),
      (el, s) => el.setAttribute("title", s));
  }

  function setLang(lang) {
    LANG = LANGS.includes(lang) ? lang : "en";
    apply();
    return LANG;
  }

  const api = { T, apply, setLang, lang: () => LANG, LANG_KEY, LANGS, NO };
  root.VIBB_I18N = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;

  /* Loaded at the end of <body>, so the page is already there. */
  apply();
})(typeof window !== "undefined" ? window : globalThis);
