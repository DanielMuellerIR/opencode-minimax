**🌐 Sprache / Language:** [English](README.md) · [Deutsch](README.de.md)

# opencode-minimax

opencode-minimax führt Programmieraufgaben mit MiniMax über [OpenCode](https://opencode.ai) aus. Gib dem Skript einen Ordner und eine Aufgabe und prüfe danach die Änderungen. Das Standardmodell ist `MiniMax-M3`.

## Einrichten

1. **OpenCode** im Suchpfad. Installiere es von [opencode.ai](https://opencode.ai) und prüfe es mit `opencode --version`.
2. **Python ab 3.8.** Der Wrapper verwendet die Standardbibliothek. Die Beispiele benötigen außerdem Bash und Git.
3. **Einen MiniMax-API-Schlüssel.** Aktuelle Tarife und den Modellzugang beschreibt die [MiniMax-Dokumentation zum M Plan](https://platform.minimax.io/docs/m-plan/intro).

   **Sicher ablegen (empfohlen, macOS).** Die dauerhafte Kopie im Schlüsselbund halten —
   dort bleibt sie verschlüsselt und aus deiner Shell-History heraus:
   ```bash
   # Fragt nach dem Key; einfügen — die Eingabe bleibt verborgen; -U aktualisiert auch einen alten Eintrag.
   security add-generic-password -a "$USER" -s minimax-api-key -U -w
   ```
   Wrapper und Beispielskripte lesen diesen Eintrag automatisch.

   **Schlüssel während des Laufs:** Der Wrapper übergibt die erzeugte Konfiguration in
   OpenCodes Umgebungsvariable `OPENCODE_CONFIG_CONTENT`. Er legt keine Schlüsseldatei an.
   Der Schlüssel steht OpenCode zur Verfügung und kann über die geerbte Umgebung auch für
   seine Kindprozesse sichtbar sein. Der private Laufzeitordner `opencode-minimax-*` enthält
   den OpenCode-Zustand und wird bei normalem Ende, Strg-C, `SIGTERM` oder `SIGHUP` entfernt.

   Du kannst auch `MINIMAX_API_KEY` in der Prozessumgebung bereitstellen oder mit `--key-command` einen Schlüsselhelfer verwenden.

Dann dieses Repository holen:

```bash
git clone https://github.com/DanielMuellerIR/opencode-minimax.git
cd opencode-minimax
```

## Demo ausprobieren

Die Demo kopiert ein kleines Projekt in einen temporären Worktree, lässt OpenCode eine absichtlich fehlerhafte Funktion mit seinen Dateiwerkzeugen ändern und zeigt den Diff.

```bash
examples/run-demo.sh
```

Ein erfolgreicher Lauf sieht etwa so aus.

```console
$ python3 test_calc.py
FAIL: ZeroDivisionError: division by zero

$ python3 ./minimax_agent.py --dir ./demo --sandbox --edit-only \
    "Fix average(): return 0.0 on empty input instead of raising. Keep it minimal."
-> MiniMax agentic: model MiniMax-M3, dir ./demo [sandboxed]
→ Read calc.py
→ Read test_calc.py
← Edit calc.py

== die Änderung des Agenten ==
 def average(numbers):
     # Return the mean of a list of numbers.
+    if not numbers:
+        return 0.0
     return sum(numbers) / len(numbers)

After reviewing the change above, run its test in the sandbox? [y/N] y
OK
```

Prüfe den Diff und die aufgelisteten Pfade vor der Bestätigung am Terminal. Der Test läuft mit einer schreibgeschützten Kopie der angezeigten `calc.py` und dem ursprünglichen Test, privaten Temp-Ordnern, minimaler Umgebung und ohne Netzwerkzugriff. Unter macOS nutzt er Seatbelt. Unter Linux braucht er funktionierendes `bubblewrap` und `/usr/bin/python3`. Ohne Bestätigung bleibt der Worktree zur Prüfung liegen.

## Am eigenen Code nutzen

Die [Beispielskripte](examples) arbeiten mit einem Git-Worktree aus dem letzten Commit `HEAD`.

```bash
# Den Worktree prüfen lassen
examples/review-repo.sh /pfad/zu/deinem/repo

# Eine Korrektur anfordern und danach den Worktree prüfen
examples/fix-in-sandbox.sh /pfad/zu/deinem/repo "Fixe den Absturz bei leerer Eingabeliste."
```

Unter macOS ergänzen beide Skripte `--sandbox`. Unter Linux arbeiten sie im Worktree ohne Betriebssystemgrenze. Review- und Korrekturskript stoppen, wenn die ursprüngliche Arbeitskopie uncommittete Änderungen enthält.

Oder das Tool direkt aufrufen:

```bash
# --sandbox gibt es nur auf macOS; auf anderen Systemen weglassen und in einer Wegwerf-Kopie arbeiten.
python3 ./minimax_agent.py --dir ./mein-projekt --sandbox "Füge cli.py eine --verbose-Option hinzu."
```

Beschreibe Ziel, betroffene Dateien und wie das Ergebnis geprüft werden kann. Die [Aufgabenvorlagen](examples/briefs) kannst du auch über die Standardeingabe übergeben.

```bash
python3 ./minimax_agent.py --dir ./mein-projekt --sandbox < examples/briefs/fix-failing-test.md
```

## Aus einem anderen Assistenten aufrufen

Die [Assistentenanweisungen](examples/assistant-instructions.md) enthalten eine Vorlage für Assistenten, die Shell-Befehle ausführen. Passe den Pfad zur Arbeitskopie an und prüfe die Änderungen vor der Übernahme.

## Zugriff und Daten

- Die Review-Beispiele geben OpenCode einen Leseauftrag in einem temporären Git-Worktree. Unter macOS setzt die Sandbox das gemeinsame Git-Verzeichnis schreibgeschützt. Git-Befehle, die dort schreiben, schlagen fehl.
- Unter macOS begrenzt `--sandbox` Schreibzugriffe auf den gewählten Ordner und den privaten Laufzeitordner. Seatbelt sperrt auch Lese- und Schreibzugriffe auf gängige Speicherorte für Zugangsdaten im Home-Ordner, darunter SSH-, GnuPG-, AWS- und Schlüsselbunddateien. OpenCode kann weiter auf andere Dateien außerhalb des Worktrees und auf das Netzwerk zugreifen.
- Prüfe den gesamten Diff und neue Dateien, bevor du Änderungen übernimmst oder Code ausführst. Fix- und Demo-Skript vergleichen die versionierten Dateien mit dem vorher erfassten Commit, schalten externe Diff-Werkzeuge und Textkonvertierung ab und listen unversionierte und ignorierte Pfade auf.
- Wähle mit `--dir` den Projektordner. Der Wrapper löst Symlinks auf und lehnt die Dateisystemwurzel, den Home-Ordner samt seinen übergeordneten Ordnern und gängige gemeinsame Systemordner ab.
- Normalerweise übernimmt OpenCode die Prozessumgebung. Bei `--edit-only` und in der Demo übernimmt es nur `PATH`, `LANG`, `LC_ALL`, `LC_CTYPE`, `SSL_CERT_FILE` und `SSL_CERT_DIR`. Der Wrapper ergänzt ein privates Home-Verzeichnis und die Laufzeiteinstellungen. Starte den Wrapper mit den für die Aufgabe benötigten Variablen. OpenCode sendet die Aufgabe und in Anfragen einbezogenen Code oder weitere Inhalte an den eingestellten Modellanbieter.

<details>
<summary><b>Unter der Haube — die vier Einrichtungs-Fallen, die das löst</b> (optional; zum
Benutzen nicht nötig)</summary>

<br>

OpenCode unterstützt eigene Provider, im Prinzip zeigt man es also einfach auf MiniMax. In der
Praxis lassen vier nicht offensichtliche Dinge es so aussehen, als könne „das Modell keine
Dateien schreiben", obwohl die Ursache in der Einrichtung liegt. `minimax_agent.py` erledigt
alle vier für dich:

1. **Das Kontextfenster explizit deklarieren.** Für einen *eigenen* Provider zieht OpenCode
   keine Limits aus `models.dev`. Ohne `models.<name>.limit.context` nimmt es einen
   konservativen Default an und kürzt den Verlauf viel zu früh — das volle Fenster bekommt man
   nie zu sehen. Der Wrapper setzt es (Default `1000000`).
2. **OpenCodes State unter das System-Temp-Verzeichnis legen.** OpenCode hält seine
   SQLite-State-DB unter `~/.local/share/opencode`. Sperrt man das Schreiben auf das
   Arbeitsverzeichnis ein (die Sandbox), wird dieser DB-Zugriff verweigert und OpenCode
   stürzt *sofort* ab (`PRAGMA wal_checkpoint`) — noch bevor das Modell läuft. Genau das ist
   das „MiniMax kann nicht schreiben"-Symptom. Die Lösung: jedem Lauf ein isoliertes
   `XDG_*`-Heim unter dem System-Temp geben und in der Sandbox genau dieses Verzeichnis
   (plus `--dir`) zum Schreiben freigeben. `TMPDIR` zeigt ebenfalls dorthin, damit Werkzeuge,
   die `TMPDIR` beachten, Platz für Zwischendateien haben. macOS-APIs, die direkt
   `DARWIN_USER_TEMP_DIR` oder `DARWIN_USER_CACHE_DIR` verwenden, bleiben in der Sandbox
   schreibgeschützt; eine Freigabe dieser gemeinsamen Verzeichnisse ließe den Agenten auch
   Temp- und Cache-Dateien anderer Prozesse verändern.
3. **Die globale Konfiguration umgehen, um Plugin-Hänger zu vermeiden.** Eine globale
   `~/.config/opencode` kann ein `@latest`-Plugin laden, das bei jedem Start gegen npm
   revalidiert und OpenCode bei langsamem npm blockiert. Ein isoliertes `XDG_CONFIG_HOME`
   umgeht das komplett.
4. **Stille begrenzen, ohne Arbeitsbeginn zu erraten.** Der Wrapper zählt Ausgabestille,
   nicht die Gesamtlaufzeit: Solange ein Lauf etwas ausgibt, wird er nicht abgeschnitten.
   Auch ein stiller Versuch kann bereits ein Werkzeug mit Nebenwirkung gestartet haben;
   automatische Neustarts sind deshalb standardmäßig aus. `--retries` ist eine ausdrückliche
   Option nur für Aufgaben, deren Start keine Nebenwirkungen haben kann. Jeder Versuch läuft
   in einer eigenen Prozessgruppe. Bei Ende oder Abbruch — Timeout, Strg-C, `SIGTERM`,
   `SIGHUP` oder ein bereits beendeter OpenCode-Elternprozess — entfernt der Wrapper übrige
   Nachfahren, bevor er den temporären Laufzeitordner löscht.

Bei aktiver Zeitüberwachung werden stdout und stderr getrennt und mit
begrenztem Puffer weitergereicht. Erzwingt ein voller Puffer eine Lesepause,
beginnt die Stillefrist mit dem Weiterlesen neu. Bei einem defekten Empfänger
oder zwei Sekunden ohne Weitergabe endet der Lauf mit Status 74 ohne Neustart.
Kann stderr die Diagnose nicht annehmen, versucht der Wrapper stdout. Bei `--timeout 0` gehen die Streams direkt an OpenCode.

Die seltener benötigten Einstellungen haben eigene CLI-Schalter:

| Schalter | Standard | Wirkung |
| --- | --- | --- |
| `--timeout` | `300` | Sekunden Ausgabestille; `0` schaltet Timeout und Neustart aus. |
| `--retries` | `0` | Ausdrückliche Neustarts nach völlig stillem Lauf; nur für nebenwirkungsfreie Starts. |
| `--context` | `1000000` | Gegenüber OpenCode deklariertes Kontextfenster. |
| `--max-output` | `16384` | Gegenüber OpenCode deklariertes Ausgabe-Tokenlimit. |
| `--system-prompt` | mitgelieferte `system-prompt.md` | In den Lauf geladene Instruktionsdatei. |
| `--variant` | nicht gesetzt | Optionale OpenCode-Agentenvariante. |
| `--edit-only` | aus | Erlaubt Dateiwerkzeuge im Projekt und deaktiviert Shell-Werkzeuge, Projektkonfiguration und Sprachserver. |

</details>

<details>
<summary><b>Einen anderen Provider</b> oder eine andere Key-Quelle nutzen</summary>

<br>

**Andere Provider.** Außer den Defaults ist hier nichts MiniMax-spezifisch. `--base-url` auf
einen beliebigen Anthropic-kompatiblen Endpunkt zeigen und `--model` entsprechend setzen; die
genaue Modell-ID steht in der Doku des jeweiligen Providers.

**Key-Quellen.** Für den Standard-MiniMax-Endpunkt sucht das Tool in dieser Reihenfolge:
`--key-command` (ein Kommando, das binnen 30 Sekunden genau eine nicht leere Zeile ausgeben
muss), dann `$MINIMAX_API_KEY`, dann — auf macOS — den Eintrag `minimax-api-key` des aktuellen
Kontos. Ein ausdrücklich gesetztes Key-Kommando ist verbindlich: Fehler, Timeout oder mehrere
Ausgabezeilen brechen ab, statt auf ein anderes Credential zurückzufallen. Ein eigener
`--base-url` verlangt
`--key-command`; MiniMax-Umgebungsvariable und -Schlüsselbund-Fallback werden bewusst ignoriert,
damit ihr Credential nicht an einen anderen Provider gelangen kann. Dafür einen
providerspezifischen Eintrag oder Passwort-Manager-Befehl verwenden:
```bash
python3 ./minimax_agent.py --dir ./mein-projekt --sandbox \
  --base-url https://api.example.com/v1 --model example-model \
  --key-command "security find-generic-password -a \"$USER\" -s mein-anderer-key -w" "..."
```

</details>

## Einordnung nach dem EU AI Act

Dieses Repository ist nach seinem Stand vom 2026-08-24 eine
Open-Source-Integrationskomponente und kein unter seinem Projektnamen angebotenes
vollständiges generatives KI-System. Es enthält weder ein Modell noch die
OpenCode-Laufzeit oder einen gehosteten Endpunkt. Nutzer installieren OpenCode
separat, wählen einen kompatiblen Modellanbieter, beschaffen eigene
Zugangsdaten und bleiben Kunden dieser Anbieter. Der Wrapper schreibt nur die
Konfiguration für diese Kombination, startet OpenCode und überwacht den lokalen
Prozess.

Diese Einordnung muss erneut geprüft werden, falls das Projekt später Laufzeit
und Modellzugang bündelt, einen gehosteten Dienst betreibt oder als vollständiges
KI-System unter einem eigenen Namen oder einer eigenen Marke angeboten wird.
Grundlagen sind die
[Leitlinien der EU-Kommission zu Artikel 50](https://digital-strategy.ec.europa.eu/en/policies/guidelines-ai-transparency-obligations)
und die [Anbieterdefinition des EU AI Act](https://ai-act-service-desk.ec.europa.eu/en/ai-act/article-3).

## Gut zu wissen

- Gebaut und getestet auf **macOS** mit **OpenCode 1.16–1.17.x**. Die `--sandbox`-Einsperrung
  gibt es nur dort. Unter Linux trennen die Beispiele mit einem Wegwerf-Worktree lediglich
  die Arbeitsdateien; das ist keine Betriebssystem-Sandbox: Der Agent erreicht weiterhin
  gemeinsame Git-Metadaten und absolute Pfade. Für erzwungene Einsperrung ein freigegebenes
  `bubblewrap`-/`firejail`-Setup verwenden.
- OpenCode entwickelt sich schnell. Als **funktionierendes Rezept** verstehen, nicht als
  gepflegtes Produkt — ändert eine künftige OpenCode-Version das Verhalten, das kurze Skript
  lesen und anpassen.
- Viele MiniMax-Tarife haben ein **rollendes Nutzungsfenster**; wird es überschritten, kommt
  ein generischer Serverfehler statt einer klaren Kontingent-Meldung. Kurz warten und erneut
  versuchen.

## Lizenz

MIT — siehe [LICENSE](LICENSE).

[Änderungen](CHANGELOG.md)
