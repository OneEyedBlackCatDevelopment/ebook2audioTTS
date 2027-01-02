# ebook2audio / ebook2video – Gesamtüberblick

EPUB → Hörbuch (MP3 + Untertitel) → Full-HD-Video mit mitlaufendem Text → YouTube-Upload.
Läuft lokal unter WSL/Ubuntu auf einem Laptop ohne Grafikkarte (CPU, 8 GB RAM).

Dieses Dokument beschreibt den Stand vom 14.12.2026 und dient auch als Zusammenfassung für einen
neuen Chat: Struktur, Bedienung, Formate, getroffene Entscheidungen und bekannte Grenzen.

---

## 1. Ordner

```
~/ebook2audio/                    der Workflow
    tts-engine/                   die Sprach-Engines, je mit eigener Python-Umgebung
        install_pocket.sh             Pocket TTS (Kyutai)  -> tts-engine/pocket-tts/.venv
        install_kokoro.sh             Kokoro (ONNX) mit Deutsch -> tts-engine/kokoro/ (.venv + Modelle)
        tools/                        deutsche Kokoro-Stimmen: victoria umwandeln, martin/victoria mischen
            add_german_voice.sh, export_kokoro_onnx.py, blend_voices.sh, blend_kokoro.py
            pocket_voice_test.sh          kurze Stimmprobe mit Pocket (Sprache, Stimme oder Aufnahme, Text)
    cleanup_old_paths.sh          löscht den alten Ordner ~/tts-engine nach dem Umzug (siehe Abschnitt 2)
    install_ebook2audio.sh        Pakete in jede installierte Engine (ebooklib, lameenc, num2words,
                                  Pillow, YouTube …), ffmpeg + Schriften, Befehle in ~/.bashrc
    ebook2audio.py                EPUB -> MP3, AAC oder M4A + SRT, Abgleich mit dem Original, M4B
    ebook2video.py                ruft ebook2audio auf, dann Untertitel -> Bilder -> Videos -> Zusammenfügen -> Upload
    prepare_ebook.readme          Stimmen-Hinweise im EPUB + LLM-Prompt + YouTube-Einrichtung
    README.md                     dieses Dokument
    helpers/
        engine_switch.py          startet das Script in der Python-Umgebung der gewählten Engine
        launch.sh                 von den Befehlen ebook2audio / ebook2video benutzt
        pocket_engine.py          Pocket-Anbindung (Abbruch-Erkennung, Fortschritt, Deutsch/Englisch-Modell)
        text_prep.py              Textvorbereitung für beide Engines: was geschrieben steht -> was gesprochen wird
        tibetan_phonetics.py      tibetische Schrift -> deutsche Lautschreibung (Lhasa)
        text_prep_lists/          Wortlisten zum Selbst-Ergänzen (Fremdwörter, Abkürzungen, Kürzel, Aussprache, Tibetisch)
        sync_text_figures.py      Untertitel mit dem Text des Original-EPUB + Illustrationen
        video_frames.py           ein Full-HD-Bild pro Untertitel
        make_videos.py            ein Video pro Audiodatei
        audio_files.py            Audiodateien eines Ordners (MP3, AAC, M4A): finden, Tags, genaue Länge
        join_videos.py            ein Video fürs Buch (oder pro Kapitel) + Kapitelliste
        join_audio.py             alle Kapiteldateien -> ein M4B (--create-m4b) oder eine MP3 mit Kapiteln (--join mp3)
        upload_videos.py          YouTube-Upload mit Untertiteln und Kapitelmarken
    output/<Buchtitel>/           alles Erzeugte (wird bei der Installation angelegt)
    youtube/                      client_secret.json + youtube_token.json (Upload-Anmeldung)
```

Grundregeln dieses Setups:
- Jede Engine und jeder Workflow hat einen eigenen Ordner; andere Ordner (z. B. Stimmordner) werden nicht verändert.
- Keine Test-Dateien verstreut: Ergebnisse nur in `output/`, Tests in `output/<Buch>/testrun/` bzw. `/tmp`.
- Code, Kommentare und Programmausgaben auf Englisch; Dokumentation auf Deutsch.
- Dateinamen ohne Datum.
- Das EPUB wird von den Scripts nie verändert.

---

## 2. Installation (von null)

```bash
git clone https://github.com/OneEyedBlackCatDevelopment/ebook2audioTTS.git ~/ebook2audio
bash ~/ebook2audio/install_ebook2audio.sh             # Pocket TTS mit deutschem Modell + ebook2audio
source ~/.bashrc
# zweite Engine Kokoro (optional), immer mit den deutschen Stimmen martin und victoria:
bash ~/ebook2audio/tts-engine/install_kokoro.sh
bash ~/ebook2audio/tts-engine/tools/blend_voices.sh 50 --keep     # Mischstimmen martin/victoria
bash ~/ebook2audio/tts-engine/tools/blend_voices.sh 70 --keep
bash ~/ebook2audio/tts-engine/tools/blend_voices.sh 95
bash ~/ebook2audio/install_ebook2audio.sh             # nach Kokoro wiederholen
```

Kurze Stimmprobe mit Pocket (eingebaute Stimme oder eigene Aufnahme mit 10–20 s, ohne Musik und Hall);
Ergebnis `<stimme>_<sprache>.wav` im aktuellen Ordner, `-o` für einen anderen Namen:
```bash
bash ~/ebook2audio/tts-engine/tools/pocket_voice_test.sh -l de -v alba "Das ist eine kurze Stimmprobe."
bash ~/ebook2audio/tts-engine/tools/pocket_voice_test.sh -l en -v ~/stimmen/anna.wav -o probe.wav "This is a short test."
```

Umzug von einer älteren Installation mit `~/tts-engine` (bis 14.12.2026):
```bash
cd ~ && python3 -m zipfile -e /mnt/c/Users/Test1/Downloads/ebook2audio-setup.zip .
bash ~/ebook2audio/cleanup_old_paths.sh     # kopiert Kokoro-Modelle/-Stimmen, sagt, was zu installieren ist
bash ~/ebook2audio/tts-engine/install_kokoro.sh            # kopierte Modelle werden nicht neu geladen
bash ~/ebook2audio/install_ebook2audio.sh  # installiert auch Pocket TTS
bash ~/ebook2audio/cleanup_old_paths.sh     # löscht ~/tts-engine (fragt vorher)
```
- Python-Umgebungen lassen sich nicht verschieben, daher werden die Engines neu installiert.
- Bis dahin läuft alles mit dem alten Ordner weiter: Ist im neuen Ordner noch keine Engine installiert,
  nimmt ebook2audio `~/tts-engine`. `TTS_ENGINE_DIR` legt einen anderen Ort fest.
- Mischstimmen (`kokoro-martin70victoria30.onnx` …) werden mitkopiert und müssen nicht neu erzeugt werden.

- Pocket: Modelle werden beim ersten Gebrauch geladen; die eingebauten Stimmen brauchen keine Anmeldung.
- Kokoro Deutsch: jede Stimme ist ein eigenes Modell und braucht **beide** Dateien
  `kokoro-NAME.onnx` + `voices-NAME.npz` in `~/ebook2audio/tts-engine/kokoro/`. Nur die `.npz` reicht nicht.
  martin kommt fertig von Godelaune; victoria und die Mischungen werden aus den PyTorch-Modellen von
  kikiri-tts erzeugt (Umwandlungsumgebung ~1,5 GB, mit `--keep` für mehrere Mischungen behalten).
- Ohne Befehle geht auch `python3 ~/ebook2audio/ebook2audio.py …`: das Script wechselt selbst in die
  Umgebung der Engine (`helpers/engine_switch.py`).

Installierte Kokoro-Stimmen prüfen:
```bash
~/ebook2audio/tts-engine/kokoro/.venv/bin/python -c "
import sys, os; sys.path.insert(0, os.path.expanduser('~/ebook2audio'))
import ebook2audio as e
print('English:', ' '.join(e.load_voice_names(e.MODELS['default'][1])))
print('German: ', ' '.join(e.german_voices()) or '-')
print('Slots de:', e.kokoro_german_slots())"
```

---

## 3. ebook2audio – EPUB zu MP3, AAC oder M4A + SRT

```bash
ebook2audio buch.epub -l de --dry-run                 # Dateien, Längen, Stimmen, Warnungen
ebook2audio buch.epub -l de --testrun --chapters 1    # erste Minute von Kapitel 1
ebook2audio buch.epub -l de                           # Pocket (Standard)
ebook2audio buch.epub -l de -e kokoro
ebook2audio book.epub -l en-us -v charles
ebook2audio buch.epub -l de --resume                  # nach Abbruch weitermachen
ebook2audio buch.epub -l de --format m4a --original original.epub --create-m4b   # M4A + Abgleich + M4B
ebook2audio buch.epub -l de --resume --create-m4b     # vorhandene Dateien -> ein M4B
ebook2audio buch.epub -l de --sync-only --original original.epub   # nur der Abgleich mit dem Original
ebook2audio --list-voices                             # alle Pocket-Stimmen und die Plätze male_1 … female_4
```

Wichtige Optionen:

| Option | Bedeutung |
|---|---|
| `-l de \| en-us \| en-gb` | **Pflicht**: Sprache des Buchs |
| `--list-voices` | alle Stimmen der Engine (Name, Geschlecht, Sprache, Quelle) und welche Stimme hinter male_1 … female_4 steht; ohne EPUB, mit `-l` nur diese Sprache, mit `-e kokoro` die installierten Kokoro-Stimmen |
| `--format mp3 \| aac \| m4a` | Format der Kapiteldateien (Standard mp3); `aac` ist reines AAC ohne Tags (Titel nur im Dateinamen), `m4a` ist AAC mit Tags. `--bitrate` gilt für alle drei (Standard 160 kbit/s) |
| `--original buch.epub` | Original-EPUB, wenn aus einer TTS-Fassung gelesen wird. Nach dem Audio werden standardmäßig die Untertitel mit seinem Text abgeglichen und seine Illustrationen gefunden (`original/`); ohne `--original` gilt das gelesene EPUB als Original. Mit `--no-srt` kein Abgleich |
| `--sync-only` | kein Audio: nur der Abgleich mit dem Original (wie nach dem Audio), mit den vorhandenen Dateien |
| `--create-m4b` | am Ende ein M4B in `output/<Buch>/komplett/`: Kapitel; Buchcover als Titelbild, quadratisch durch Ränder in der Durchschnittsfarbe der Coverränder; der Text als Untertitelspur (mov_text, aus `original/`); die Illustrationen als Einträge `----:audiobook:illustration-001` … mit `{"start", "stop", "caption"}` und dem Bild als JPEG (höchstens 1920 × 1080); die Ebene jedes Kapitels im Eintrag `----:audiobook:chapter-levels`, eine JSON-Liste `[{"chapter": 1, "title": "…", "start": 0.0, "level": 1}, …]` (1 = oberste Ebene des Inhaltsverzeichnisses, 2 = darunter …; kommt aus `chapter-levels.json` im Ausgabeordner, das ebook2audio schreibt – normale Player ignorieren den Eintrag). AAC und M4A werden nicht neu codiert, MP3 wird zu AAC. Mit `--resume` werden vorhandene Dateien genommen. Auch einzeln: `python3 helpers/join_audio.py <Ordner> -l de` |
| `--join mp3` | am Ende alle Kapitel-MP3s zu einer MP3 mit Kapitelmarken in `output/<Buch>/komplett/` (braucht `--format mp3`) |
| `-e pocket \| kokoro` | Engine (Standard pocket) |
| `-v`, `-H` | Erzähler- / Überschriftenstimme (überschreibt das Buch, mit Warnung) |
| `--voice-map Hiob=charles,Zitat=female_4` | Stimmen einzelner Sprecher überschreiben (mit Warnung) |
| `-s`, `--heading-speed` | Tempo, nur Kokoro |
| `--sentence-pause 1.0`, `--paragraph-pause 1.5`, `--heading-pause 1.0` | Pausen in Sekunden |
| `--dot-pause 3s` | Pause bei „...“, „....“, „. . .“ und „…“ in Sekunden (`3` oder `3s`); Standard: so lang wie `--paragraph-pause`, `0` = keine Pause. Die Punkte werden nicht gesprochen, im Untertitel bleiben sie |
| `--max-minutes 25` | längere Kapitel werden nach einem Absatz geteilt (Part 1, Part 2 …), nie zwischen Überschrift und erstem Absatz; ein sehr kurzer Rest kommt zum vorigen Teil |
| `--chapters 3`, `2-5`, `1,4` | Auswahl (Nummern aus der `ch`-Spalte von `--dry-run`) |
| `--testrun`, `--testrun-seconds 60` | nur der Anfang jedes Kapitels, Dateien beginnen mit `TESTRUN - ` |
| `-o` | Ausgabeordner (Standard `~/ebook2audio/output/<Buchtitel>`) |
| `--detect-english` | deutsche Bücher: englische Sätze, Wortgruppen und Wörter ohne `lang`-Tag automatisch erkennen (Standard: aus; die Englisch-Liste gilt immer) |
| `--show-text` | kein Audio: zeigt pro Satz, was gesprochen wird (`*` = geändert, ⟨en: …⟩ = andere Sprache) |
| `--plain-text` | ohne Textvorbereitung (zum Vergleichen; nur die alten Zahlenregeln bei Pocket) |

Verhalten:
- Beim Start: Block **Settings** (Engine, Sprache, Stimmen, Pausen …; Standardwerte markiert, Werte aus
  dem Buch als „from the book“) und Block **Voices** (Erzähler, Überschrift, jeder Sprecher mit Anzahl,
  Platz und Stimme) samt INFO/WARNING-Zeilen.
- Fortschritt: eine Zeile pro gesprochenem Stück – Absatz, Rolle/Sprecher, Pause danach, Stimme,
  Dauer, Text.
- Dateien: `<Buch> - NNN - <Kapitel>[ (Part n)].mp3` (bzw. `.aac`, `.m4a`) + `.srt`; Nummern sind in
  Probelauf, Teilauswahl und Volllauf gleich.
- Kapitelname (Dateiname, M4B-Kapitel, Videotitel): der Eintrag im Inhaltsverzeichnis des EPUBs, nur ohne
  Eintrag die Überschrift. Die gesprochene Überschrift (mit Punkt, Lautschreibung) ändert den Namen nicht.
- Illustrationen im M4B: sichtbar ab 10 s vor ihrer Stelle im Text bis 30 s danach. Wird gerade noch
  ein anderes Bild gezeigt, kommt das neue genau an seiner Stelle; ein neues Bild löst das vorige ab;
  am Kapitelende endet jedes Bild.
- Pausen: Satz 1,0 s, Absatz 1,5 s, Überschrift +1,0 s; Sprecherwechsel mitten im Satz 0,3 s; kurzer
  Begleitsatz nach wörtlicher Rede („… sagte er.“) ebenfalls 0,3 s; Kommaschnitt (Pocket) 0,35 s.
- Eine Überschrift ergibt immer genau einen Untertitel, auch mit mehreren Sätzen.
- Untertitel zeigen den Originaltext; ihre Zeiten kommen aus der Länge des tatsächlich erzeugten Audios.

### Textvorbereitung (`helpers/text_prep.py`, für Pocket und Kokoro)

Vor jedem Satz wird der Text für die Sprachausgabe umgeschrieben; der Untertitel bleibt das Original.
Ausprobieren: `ebook2audio buch.epub -l de --show-text --chapters 3` oder
`python3 ~/ebook2audio/helpers/text_prep.py -l de "Er lebte im 3.-4. Jh."`.
Selbsttest (alle Beispiele unten): `python3 ~/ebook2audio/helpers/text_prep.py --selftest`.

Warnungen (bei `--dry-run` und `--show-text` mit Beispiel, beim normalen Lauf kurz am Anfang):
- Tibetisch, Sanskrit, Chinesisch, Griechisch, Russisch: das Modell kennt diese Sprachen nicht, die
  Aussprache wird in deutscher Schreibweise angenähert (im englischen Buch mit dem deutschen Modell).
- Englische Sätze im deutschen Buch (mit `lang="en"` markiert, mit `--detect-english` auch erkannte) und
  mit `lang="de"` markierte deutsche Sätze im englischen Buch. Deutsch wird nicht automatisch erkannt.

| Bereich | Beispiel → gesprochen |
|---|---|
| Aufzählung am Absatz-/Überschriftsanfang | „1.“, „1)“ → „Erstens.“ … „Zwölftens.“, ab 13 „Dreizehn.“ (Englisch „First.“) |
| Kapitelnummern, IP-Adressen (deutsch) | „5.1.2. Gefühlsfrage“ → „fünf Punkt eins Punkt zwei. Gefühlsfrage“; „5.1“ und „3.14“ immer mit Punkt („Abb. 5.1“ → Abbildung fünf Punkt eins, „2.5 kg“ → zwei Punkt fünf Kilogramm; ein deutsch gemeintes Komma korrigiert die Vorbereitung); „am 3.5.“ bleibt Datum, „12.30 Uhr“ → zwölf Uhr dreißig; „192.168.0.1“ → … Punkt … (nicht bei Datum und 1.000.000) |
| Zahlen | „1.000“ → eintausend, „3,75“ → drei Komma fünfundsiebzig, „3,141“ → drei Komma eins vier eins, „1998“ → neunzehnhundertachtundneunzig, „14:30 Uhr“, „3,50 €“, „20 %“, „1,80“ → eins Komma achtzig (zwei Nachkommastellen als Zahl, „1,05“ → eins Komma null fünf), „10 % - 15 %“ → zehn bis fünfzehn Prozent, „bei der 2.“ → zweiten |
| Striche | „1708 – 1757“ → bis; „7 - 3 = 4“ → minus (nur mit „=“ in der Zeile); „-5 °C“ → minus; „– wie immer –“ → Pause |
| Datum | „am 3. 5. 1998“ → am dritten fünften …; „3.-4. Mai“ → dritter bis vierter Mai; „3/5/1998“ → drei Schrägstrich fünf … |
| Jahrhundert | „im 3.-4. Jh.“ → im dritten bis vierten Jahrhundert; „des 3. Jhdt.“ → des dritten Jahrhunderts; „v./n. Chr.“ |
| Einheiten | nach Zahl ausgeschrieben (5 km, 1 Std. → eine Stunde, 20 m², 100 km/h, 3 MB); Bereich „25–30 cm“ → fünfundzwanzig bis dreißig Zentimeter; einbuchstabige buchstabiert („9 g“ → neun geh) |
| Brüche | „½“ → ein halb, „1½ cm“ → eineinhalb Zentimeter, „2¾“ → zweidreiviertel, „3⅓“ → drei ein Drittel (Englisch „one and a half“) |
| Hochzahlen | „m⁴“, „m^4“ → em hoch vier; „x^n“ → iks hoch enn |
| Abkürzungen | Liste `abbreviations_de.tsv` (z. B., Dr., usw. …); „griech.“ → griechisch; „s. Kap. 3“, „s. S. 12“, „s. Abb. 2“ → siehe …; „S. 23“ → Seite, „S. 206–217“ → Seite … bis …; „S. Müller“ → Ess Müller; „Gartenstr.“ → Gartenstraße, „Str.“ → Straße |
| Großbuchstaben | kein Vokal oder nicht aussprechbar → buchstabiert (BMW, MDMA); sonst Wort (ADAM, NATO); über 5 Buchstaben immer Wort; Liste `acronyms_de.tsv` (EU, USA, ORF, WLAN …) |
| Einzelne Buchstaben | deutsche Namen (ah, beh, … iks); Punkt nach Initialen fällt weg; einzelnes i, auch Mundart „i's“ → ih |
| Fremdwörter (deutsche Bücher) | Liste `pronounce_hints_de.tsv`: Englisch (mindfulness → Meindfullness, Reviews → Riefjuhs, Feedback-Runde …), Französisch (Déjà-vu → Deschawü, Fauxpas → Fopah, Grand Prix → Grand Prie …), Italienisch/Spanisch (Gnocchi → Njokki, Jalapeño → Chalapenjo …), Tibetisch/Sanskrit in lateinischer Schrift (Geshe → Gesche, Chekawa → Tschekawa, Bodhisattva → Bodhisattwa …); Akzente, Bindestrich und Leerzeichen egal (Deja vu, Dejavu); häufige Wörter wie Restaurant, Garage auskommentiert, nur bei Bedarf aktivieren; dritte Spalte IPA-Lautschrift (noch ungenutzt, Pocket kann keine Lautschrift); Einträge über 7 Buchstaben sowie online, update, management, business, feedback auch in zusammengesetzten Wörtern, mit Bindestrich (Konfliktmanagement → Konflikt-Mänätschment, Businesstermine → Bissness-termine); nur mit `--detect-english` zusätzlich erkannt: ganze Sätze und Wortgruppen auf Englisch (gleiche Stimme), Einzelwörter in deutscher Lautschreibung (throughout → sru-aut) |
| Sprach-Tags | `lang="en"` / `en-GB` / `en-US` → Englisch mit gleicher Stimme; in englischen Büchern `lang="de"` → Deutsch; `fr`, `es`, `it`, `pt`, `nl` → Französisch, Spanisch, Italienisch, Portugiesisch, Niederländisch (nur Zahlen werden ausgeschrieben); andere Sprachen → Sprache des Buchs |
| Griechisch | Altgriechisch (Schulaussprache), φ → f, ευ/αυ vor Vokal → ev/av; einzelne Buchstaben → Alpha … |
| Kyrillisch | deutsche Umschrift (Duden), Ukrainisch/Serbisch/Bulgarisch an ihren Buchstaben erkannt |
| Tibetisch | Lhasa-Aussprache in deutscher Schreibung, Liste `tibetan.tsv` (Kurs-Schreibweisen, Mantras) |
| Sanskrit | nur mit IAST-Zeichen oder Devanagari (Oṃ maṇi padme hūṃ → om mani padme huhm); ohne Zeichen unverändert |
| Chinesisch | Pinyin in deutscher Lautschreibung (觀音 → guanjin, 西藏 → chitsang) |
| Adressen | ganze Adresse mit „Punkt“, „ät“, „Schrägstrich“ (ohne https://) |
| Anführungszeichen | alle Arten → " („ “ ” » « › ‹ ‚ ‘ ’ '; manche liest das Modell sonst als Geräusch, wie ein kurzes „k“): „›Bitte,‹ sagte sie“ → "Bitte," sagte sie; Apostroph bleibt (geht’s, don’t, the students’ books) |
| Sonderzeichen | / \ # & * + ~ = § × ÷ ± < > ≈ → \|; „#3“ → Nummer drei; „~20“ → circa zwanzig; „Lehrer*innen“ → Lehrer innen; „und/oder“ → und oder |
| Römische Zahlen | werden buchstabiert (Kurs XIII → Kurs Iks Ih Ih Ih); sinnvoll ausschreiben in der Vorarbeit (Prompt) |
| Ziffer für Ziffer | ISBN (I S B N neun sieben acht, drei, …) und Telefonnummern mit „+“ (+43 676 1234567 → plus vier drei, sechs sieben sechs, …) |
| Zahl an Buchstaben | bekommt ein Leerzeichen: „x2“ → x zwei, „B2“ → Beh zwei / B two, „A4“ → Ah vier, „MP3“, „3D“, „3I“ → three I (nicht in E-Mail- und Webadressen) |
| Englische Bücher | „1st“, „March 3, 1998“, „1990s“, „90s“, „2500s“ → twenty-five hundreds, „3:30 p.m.“, „8:02AM“ / „8:02 AM“ → eight oh two A M, „2AM“, „8:30“ → eight thirty, „9:00“ → nine o'clock, „Genesis 3:16-17“ → three sixteen to seventeen, „$5“, „500 BC“ → B C, e.g., Mr., p. 23, 5 mi; fremde Schriften → deutsche Annäherung |

Sprachwechsel: Pocket lädt dafür das Modell der Sprache und behält die Stimme. Höchstens 3 Modelle
bleiben gleichzeitig im Speicher (das der Buchsprache immer); ein selten gebrauchtes wird bei Bedarf neu
geladen. Kokoro nimmt die Stimme mit derselben Platznummer im anderen Modell (martin ↔ am_michael) und
meldet das; Französisch ff_siwis, Spanisch ef_dora/em_alex, Italienisch if_sara/im_nicola, Portugiesisch
pf_dora/pm_alex; Niederländisch gibt es bei Kokoro nicht (wird in der Buchsprache gelesen).

Wortlisten (`helpers/text_prep_lists/*.tsv`, je Zeile `Wort<TAB>Aussprache`, `#` = Kommentar,
`=Wort` = genaue Groß-/Kleinschreibung) lassen sich ohne Programmieren ergänzen.

Pocket-Besonderheiten (`helpers/pocket_engine.py`):
- Sätze über 140 Zeichen werden an Kommas geteilt, weil Pocket bei langen Eingaben Enden verschluckt
  (auch nach der Textvorbereitung, wenn ausgeschriebene Zahlen einen Satz verlängern).
- Abgeschnittene Stücke werden erkannt (zu kurz für das gemessene Sprechtempo der Stimme, oder Ende
  mitten im Laut) und bis zu 3-mal neu erzeugt; was verdächtig bleibt, steht am Ende als Liste.
- Kein Tempo-Regler.

---

## 4. Stimmen

### Standardstimmen

| | Pocket Deutsch | Pocket Englisch | Kokoro Deutsch | Kokoro Englisch |
|---|---|---|---|---|
| Erzähler | juergen | alba | martin | am_michael:0.6+bf_alice:0.4 |
| Überschrift | caro_davy | caro_davy | victoria | af_bella:0.8+bf_alice:0.2 |

Pocket-Auswahl: Männer juergen, alba, peter (peter_yearsley), charles, george (nur Englisch, amerikanisch); Frauen caro_davy, eponine,
vera, anna. Alle Pocket-Stimmen sprechen Deutsch und Englisch nahezu akzentfrei. `male`/`female`
geht als Kurzform (`male` = Standard-Erzähler der Sprache).

### Plätze (für die Stimmen-Tabelle im Buch)

| Platz | Pocket de | Pocket en | Kokoro de (installierte Stimmen) | Kokoro en |
|---|---|---|---|---|
| male_1 | juergen | alba | martin | am_michael |
| male_2 | alba | george | martin95victoria5 | am_adam |
| male_3 | peter | peter | martin70victoria30 | bm_george |
| male_4 | charles | charles | martin50victoria50 | am_eric |
| female_1 | caro_davy | caro_davy | victoria | af_bella |
| female_2 | eponine | eponine | martin50victoria50 | bf_emma |
| female_3 | vera | vera | victoria (wieder vorne) | af_nicole |
| female_4 | anna | anna | … | bf_isabella |

Kokoro Deutsch nimmt alle installierten deutschen Stimmen: Mischungen mit ≥ 50 % martin zählen als
männlich, mit ≥ 50 % victoria als weiblich. Mehr Plätze als Stimmen: die Liste beginnt wieder vorne.

---

## 5. Stimmen-Hinweise im EPUB

Ausführlich mit LLM-Prompt in `prepare_ebook.readme`.

Neues Format (empfohlen): einmal die Tabelle in den Metadaten (`content.opf`, in `<metadata>`),
im Text nur der Sprecher.
```xml
<meta name="ebook2audio:voices" content="narrator=male_1; heading=female_1; Hiob=male_2; Zitat=female_3"/>
```
```html
<span data-speaker="Hiob">„Siehe, ich bin zu gering …“</span> sagte Hiob.
Das Wort <span data-speed="0.85">„Ruhm“</span> bedeutete ihm nichts.
```
- `narrator` (auch `default`) und `heading` (auch `headline`) legen Erzähler und Überschrift fest.
- Werte: Plätze (`male_2`) oder feste Stimmennamen (`charles`, gilt dann nur für die passende Engine).
- Meldungen: INFO „voices taken from the book“; WARNING wenn `-v`/`-H`/`--voice-map` das Buch
  überschreiben; WARNING wenn ein Sprecher im Text keinen Eintrag hat (→ Erzähler liest);
  INFO wenn ein Eintrag nie vorkommt.
- `data-speed`: nur Kokoro, liest das Wort als „. Wort“ mit diesem Tempo (Standard 0.85; 0.7 war zu
  langsam). Pocket setzt stattdessen kurze Pausen um das Wort.

Älteres Format (funktioniert weiter, z. B. Twig):
```html
<span data-voice="english_male_1" data-speaker="Gordon">“It’s not deaf.”</span>
```
Die Sprache im Namen wird ignoriert; male_N/female_N werden der Reihe nach auf Stimmen verteilt,
die nicht Erzähler oder Überschrift sind. Ungültige Werte (`german_mal_1`) → Warnung, Erzähler liest.

---

## 6. ebook2video – vom EPUB zum YouTube-Video

```bash
ebook2video buch.epub -l de --dry-run                       # Plan + Prüfung von ffmpeg, Schriften, Pillow, YouTube-Datei
ebook2video buch.epub -l de --testrun                       # erste Minute je Kapitel, je ein Video, nicht zusammengefügt
ebook2video buch_tts.epub buch_original.epub -l de --per-chapter
ebook2video buch_tts.epub buch_original.epub -l de --upload unlisted --playlist "Titel"
ebook2video buch_tts.epub -l de --upload unlisted --youtube-login-first  # Anmeldung gleich am Anfang
ebook2video buch_tts.epub -l de --from-step upload --upload  # nur hochladen, Video ist fertig
```

Schritte (Logbuch in `output/<Buch>/workflow.log`):

| Nr | Schritt | Ergebnis |
|---|---|---|
| 1 | audio | MP3, AAC oder M4A (`--format`) + SRT (mit `--resume`, nach Absturz bis zu 3 neue Versuche), danach der Abgleich: `original/` mit Untertiteln im Text des Original-EPUB (oder des TTS-EPUB) + Illustrationen |
| 2 | srt | nur der Abgleich noch einmal (mit `--from-step srt`); im normalen Durchlauf erledigt ihn Schritt 1 |
| 3 | frames | `Videobilder/`: ein Full-HD-Bild (1920×1080) pro Untertitel |
| 4 | videos | `Videos/`: ein MP4 pro Audiodatei |
| 5 | join | `finalvideo/`: ein Video fürs Buch bzw. pro Kapitel (`--per-chapter`) + SRT + `kapitel*.txt`; länger als `--max-hours` (Standard 10): mehrere etwa gleich lange Videos, nur zwischen Kapiteln geschnitten („… - Teil 1“, „kapitel - Teil 1.txt“; z. B. 11 h → 2 × 5,5 h) |
| 6 | upload | nur mit `--upload`: alles aus `finalvideo/` zu YouTube; die Anmeldung kommt erst hier, die Videos entstehen also immer |

- Zweites EPUB (Original) optional: dessen Text und Illustrationen erscheinen im Video, gesprochen wird
  das erste. Satzzeichen werden beim Abgleich ignoriert (nur Buchstaben/Ziffern zählen).
- `--testrun`: Ergebnis in `output/<Buch>/testrun/Videos/`, kein Zusammenfügen, kein Upload.
- `--dry-run`: zeigt Einstellungen, Stimmen, geplante Dateien, Schritte und prüft die Werkzeuge; erzeugt nichts.
- `--from-step srt|frames|videos|join|upload`: ab einem Schritt weitermachen.
- `--youtube-login-first` (nur mit `--upload`): bei YouTube gleich am Anfang anmelden, solange man am
  Rechner sitzt. Klappt die Anmeldung nicht, werden die Videos trotzdem erzeugt, nur der Upload
  entfällt; der Befehl zum späteren Hochladen wird angezeigt.
- Alle anderen Optionen gehen an ebook2audio (`-l`, `-e`, `-v`, `--chapters` …).

Design der Videobilder (`helpers/video_frames.py`): dunkler Verlauf mit weichem Rand; oben Buch in
goldenen gesperrten Großbuchstaben (Lato), darunter Kapitel in EB Garamond und ein kurzer goldener
Strich; Text in EB Garamond, aktueller Satz hell mit goldenem Schimmer, Gelesenes gedimmt;
Illustrationen mit runden Ecken und Schatten; kein Fortschrittsbalken (YouTube zeigt die Zeit selbst).
Schriften: `sudo apt install fonts-ebgaramond fonts-lato` (sonst DejaVu).

---

## 7. YouTube-Upload

Einmalig (Details in `prepare_ebook.readme`): Google-Cloud-Projekt, YouTube Data API v3,
OAuth-Client „Desktop-App“, JSON als `~/ebook2audio/youtube/client_secret.json`. Beim ersten Upload
einen Link im Windows-Browser öffnen und erlauben; das Token liegt dann in
`~/ebook2audio/youtube/youtube_token.json`. Im Testmodus der App läuft es nach etwa einer Woche ab,
dann erscheint der Link wieder.

- Anmeldung höchstens 10 Minuten: kommt bis dahin keine Antwort von Google oder keine Anmeldung im
  Browser, endet sie mit „ERROR: YouTube login timed out after 10 minutes“. Die fertigen Videos
  bleiben in `finalvideo/`; mit `--from-step upload` später nur hochladen. Passiert das immer
  wieder: `youtube_token.json` löschen und neu anmelden.

- Titel = Dateiname; Beschreibung = optional `--description`-Text + Kapitelliste
  (Zeitstempel → YouTube-Kapitelmarken, ab drei Einträgen); Untertitel werden mit hochgeladen.
- Jeder Lauf lädt alles aus `finalvideo/` hoch (nichts wird gemerkt); bei erschöpftem Tageskontingent
  kommt eine verständliche Meldung, dann am nächsten Tag erneut starten.
- Nur hochladen: `ebook2video … --from-step upload --upload` oder direkt
  `~/ebook2audio/tts-engine/pocket-tts/.venv/bin/python ~/ebook2audio/helpers/upload_videos.py "<output-Ordner>" -p unlisted`.
- Urheberrecht: geschützte Texte (z. B. Hesse bis Ende 2032, C. G. Jung bis Ende 2031 in DE/AT) nur
  `private`.

---

## 8. Häufige Stolpersteine

| Problem | Ursache / Lösung |
|---|---|
| Neue Funktion fehlt nach Update | Browser speichert Downloads als `datei (1).zip`; neueste Datei nehmen (`ls -lt …`), mit `grep -c` prüfen |
| `No module named 'ebooklib'` | `install_ebook2audio.sh` nach Installation der Engine nicht gelaufen |
| Deutsche Kokoro-Stimme fehlt | `kokoro-NAME.onnx` und `voices-NAME.npz` müssen beide da sein |
| „no voice hints“ obwohl getaggt | Format prüfen (`data-speaker` + Tabelle, oder `data-voice`), `--dry-run` zeigt alles |
| Untertitel verrutscht am Kapitelanfang | Titel mit mehreren Sätzen in älteren SRTs: neuer Abgleich erkennt das an der Pause danach |
| Pocket verschluckt Satzenden | wird erkannt und neu erzeugt; Liste am Ende prüfen |
| `sync_text_figures: unrecognized arguments: --testrun` | alte Helper-Dateien; komplettes Zip entpacken |

---

## 9. Verlauf und Entscheidungen (Kurzfassung)

- Start mit Kokoro (Englisch, dann Deutsch mit martin/victoria und Mischstimmen), Video-Workflow und
  YouTube-Upload.
- Emotionale TTS getestet und verworfen: Chatterbox (eigene Emotionsaufnahmen „nicht so cool“),
  Qwen3-TTS (auf CPU 50–75× langsamer als Echtzeit).
- Pocket TTS (Kyutai) klingt besser als Kokoro → Standard-Engine. Stimmauswahl durch den Nutzer
  (siehe Abschnitt 4).
- Neustart „von null“ mit getrennten Ordnern `~/tts-engine` und `~/ebook2audio`; `~/kokoro` und
  `~/pocket-tts` wurden gelöscht.
- Stimmen-Hinweise: altes `data-voice`-Format aus dem Twig-Projekt bleibt lesbar; neues Format mit
  Tabelle in den Metadaten und `data-speaker` im Text.
- Hiob (C. G. Jung, „Antwort auf Hiob“): eigene TTS-Fassung mit Sprechern Hiob, Jahwe, Christus,
  Weisheit, Zitat, Direkte Rede und `data-speed="0.85"` für 127 Einzelwörter (`Hiob_TTS_stimmen.epub`,
  nicht Teil dieses Zips).
- Video: Full HD, neues Design, `--testrun` und `--dry-run` auch für Video.
- 14.12.: Textvorbereitung für beide Engines (Zahlen, Datum, Jahrhunderte, Abkürzungen, Kürzel,
  Einheiten, Sonderzeichen, Adressen, Englisch, Griechisch, Kyrillisch, Tibetisch, Sanskrit,
  Chinesisch), Sprachwechsel mit gleicher Stimme, `--show-text`, `--plain-text`.
- 14.12.: Engines nach `~/ebook2audio/tts-engine` verschoben (ein Ordner für alles);
  `cleanup_old_paths.sh` entfernt `~/tts-engine`; `install_ebook2audio.sh` installiert Pocket TTS mit.
- 14.12.: Warnungen für angenäherte Sprachen und Sätze in der anderen Sprache; automatische
  Englisch-Erkennung nur noch mit `--detect-english`; Sprach-Tags auch für Französisch, Spanisch,
  Italienisch, Portugiesisch, Niederländisch.
- 14.12.: Englisch-Liste wird allgemeine Fremdwörter-Liste (`pronounce_hints_de.tsv`) mit Französisch,
  Italienisch, Spanisch.
- 14.12.: Kapitelnummern und IP-Adressen, Prozent-Spannen, „…str.“ → „…straße“, „XY“ buchstabiert,
  „bzw.“ ohne Satzpunkt; zwei Nachkommastellen als Zahl; v. a., Bsp., max.; Game → Gähm;
  Prompt in `prepare_ebook.readme` um Vorarbeit für die Aussprache ergänzt (Schrägstrich → Leerzeichen,
  mehrdeutige Abkürzungen wie min., Nummern im Satz, Scanfehler) und eine Warnliste für Stellen, die
  vorgelesen keinen Sinn ergeben.
- 15.12.: Römische Zahlen werden nicht mehr umgewandelt, sondern buchstabiert (Henry VIII → Henry V I I I);
  das Ausschreiben macht die Vorarbeit (Prompt); hochgestellte Ordnungszahlen im Englischen (9^th → ninth); 24/7 und 50/50 ohne „Schrägstrich“; Brüche
  1/2 … 1/10 und ½ ⅓ ¼ ⅕ ⅙ ⅐ ⅛ ⅑ ⅒ (ein Drittel, one third).
- 16.12.: ISBN und Telefonnummern mit „+“ werden Ziffer für Ziffer gelesen (plus vier drei sechs …);
  „$150 million“ → one hundred and fifty million dollars; „9/11“ → nein ileven / nine eleven (Listen).
- 16.12.: Fremdwortliste heißt jetzt `pronounce_hints_de.tsv` (vorher `fremdwoerter_de.tsv`).
- 16.12.: `--list-voices`: alle Stimmen mit Geschlecht, Sprache und Quelle, dazu die Plätze male_1 … female_4.
- 16.12.: Englisch: Beträge mit Tausendertrennzeichen ($2,784, $12,000) werden richtig gelesen (two thousand, seven hundred and eighty-four dollars).
- 22.12.: Lange Kapitel werden nach jedem Absatz geteilt, auch vor einer Überschrift; eine Überschrift und ihr erster Absatz bleiben zusammen. Ein letzter Teil unter einem Fünftel von --max-minutes kommt zum vorigen Teil.
- 22.12.: ebook2video: YouTube-Anmeldung erst beim Upload, die Videos entstehen also immer; `--youtube-login-first` meldet am Anfang an (scheitert sie, entfällt nur der Upload); Anmeldung höchstens 10 Minuten, danach eindeutiger Fehler.
- 23.12.: Gemischte Brüche „1½“ → eineinhalb, „2¾“ → zweidreiviertel; Bereiche mit Einheit „25–30 cm“ → … bis … Zentimeter (auch „1–1½ cm“).
- 24.12.: Prompt (prepare_ebook.readme): Tabellen immer als Bild einfügen und danach zeilen- oder spaltenweise als Text mit „.“ nach jeder Zelle; Sternchen-Trenner („* * *“) entfernen.
- 28.12.: ebook2audio `--format mp3|aac|m4a`; Abgleich mit dem Original (`--original`, ohne: das gelesene EPUB) standardmäßig nach dem Audio, einzeln mit `--sync-only`; `--create-m4b` statt `--join m4b`: AAC/M4A ohne Neucodierung, quadratisches Cover, Text als mov_text, Illustrationen als `----:audiobook:illustration-NNN`; der Video-Workflow nimmt alle drei Formate.
- 22.12.: Aussprachehinweise: Namen von Schriftstellern und Philosophen (Shakespeare, Montaigne, Voltaire, Galiani …) und ältere französische Lehnwörter (Raffinement, Corpsstudent, Etiquette, Ouverture).
- 16.12.: Deutsch ist bei der Installation fest dabei: Pocket lädt das deutsche Modell gleich mit,
  Kokoro installiert martin und victoria immer (`--german` ist nicht mehr nötig). Installation per `git clone`.
- 16.12.: Ein ganzer Satz in Großbuchstaben (Überschrift „LEKTÜRE FÜNF“) wird als Wörter gelesen, nicht
  buchstabiert; „beinhaltet“ → be-inhaltet. Prompt: „14. Jahrhundert“ und einzelne großgeschriebene Wörter ausschreiben.
- 15.12.: Zahl an Buchstaben mit Leerzeichen (x2, B2, A4, MP3, 3D, 3I); Englisch: Uhrzeiten mit AM/PM und ohne,
  Bibelstellen mit Bereich, „90s“, „2500s“.
- 15.12.: Videobilder ohne Fortschrittsbalken und Uhrzeit.
- 15.12.: ebook2audio `--join m4b|mp3`: alle Kapitel zu einer Datei mit Kapitelmarken (M4B mit Cover),
  auch aus bereits erzeugten MP3s (`--resume`); Ergebnis in `komplett/`.
- 15.12.: ebook2video: Videos über 10 h (`--max-hours`) werden in etwa gleich lange Teile zerlegt, nur an
  Kapitelgrenzen; jedes mit eigener SRT und Kapitelliste, beim Upload richtig zugeordnet.
- 15.12.: Fremdwortliste: tibetische und Sanskrit-Namen (Gesche, Rinpotsche, Tschekawa, Gjeltsen …);
  „S. 206–217“ wird „Seite … bis …“ statt „…minus…“.
- 15.12.: Pocket Englisch: male_2 ist jetzt george (amerikanisch) statt juergen (deutsche Stimme);
  Prompt: Stimmen-Tabelle nur mit Plätzen (male_1, female_1, …), nie mit Stimmnamen.
- 14.12.: Prompt: gedrucktes Inhaltsverzeichnis, Werbung und Rechtliches am Ende entfernen; Überschriften als
  echte Überschriften („Kapitel 1.“, „Kapitel 5.1.“, dreistufige Nummern weg); fremdsprachige Namen markieren;
  Sachbücher: Sprecher nach Rolle (Fragender, Antwortender, Zitat).

Mögliche nächste Schritte: Upload standardmäßig (privat) mit `--no-upload`;
`install_kokoro.sh --german --blends 50,70,95` in einem Schritt; Stimmen-Mischen für Pocket
(experimentell).
