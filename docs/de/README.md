# Boilerack – Benutzerhandbuch

[English](../../README.md) · Deutsch

> Diese Übersetzung wurde **noch nicht von einer Person mit Deutsch als Muttersprache
> geprüft**. Maßgeblich ist die englische Dokumentation. Korrekturen sind sehr willkommen.

**Bestätigte Heizungsbefehle über MQTT – für alle, die bereits
[vcontrold](https://github.com/openv/vcontrold) an einem Viessmann-Heizkessel betreiben.**

Boilerack beantwortet für jeden Befehl eine Frage: *Hat die Regelung den Wert übernommen?*
Jeder Befehl hat eine Kennung und ein Ablaufdatum und endet im Normalfall mit einem
eindeutigen Ergebnis:

```text
→ boiler/command              {"request_id":"6f0c…","role":"dhw_setpoint","value":50, …}
← boiler/ack/dhw_setpoint     {"request_id":"6f0c…","status":"accepted"}
← boiler/ack/dhw_setpoint     {"request_id":"6f0c…","status":"applied"}
```

`applied` bedeutet: Der gewünschte Wert wurde aus der Regelung **zurückgelesen**. Andernfalls
lautet das Ergebnis `rejected` (abgelehnt, mit Grund) oder `timeout` (nicht bestätigt).

Zusätzlich werden zehn Messwerte veröffentlicht, jeweils mit der Angabe, ob sie noch
aktuell sind.

## Für wen ist das gedacht?

**Geeignet,** wenn `vcontrold` bereits läuft und Ihre Automatisierungen (Home Assistant,
Node-RED, eigene Skripte) wissen müssen, ob ein Befehl wirklich ausgeführt wurde.

**Eher nicht geeignet,** wenn Sie möglichst viele fertige Home-Assistant-Entitäten möchten,
die ViCare-App mit einer Vitoconnect weiter nutzen oder ein Gerät der E3-Generation besitzen.
Dafür gibt es bessere Projekte: siehe [Alternatives](../alternatives.md) (Englisch).

## Was ist nachgewiesen?

Boilerack ist seit dem 4. September 2026 an **einer einzigen** Anlage im Einsatz:
Vitodens 200-W B2HB, Regelung VScotHO1 (`20CB`), Protokoll P300, Heizkreis M1 und
Warmwasser. **Darüber hinaus wird keine Kompatibilität zugesagt.**

Andere Modelle können funktionieren, wenn die `vito.xml` die unten genannten Befehle
enthält. Bisher liegt dazu keine Rückmeldung vor. Welche Aussagen an der echten Anlage,
welche nur in der Simulation und welche nur anhand von Dokumenten geprüft wurden, steht
unter [Evidence](../evidence.md) (Englisch).

## Voraussetzungen

- `vcontrold` läuft und liest Ihre Heizung aus. Boilerack installiert es nicht; siehe das
  [openv-Wiki](https://github.com/openv/openv/wiki).
- ein MQTT-Broker, zum Beispiel Mosquitto, und dessen Zugangsdaten;
- Python 3.11 oder neuer auf dem Rechner mit `vclient`, also Raspberry Pi OS 12 (Bookworm)
  oder neuer, sowie `sudo apt install git python3-venv`;
- Internetzugang während der Installation und bei Aktualisierungen;
- folgende Befehle in der `vito.xml`:

| Lesen | Schreiben (nur falls aktiviert) |
|---|---|
| `getTempA`, `getTempKist`, `getTempWWist`, `getBrennerStatus`, `getTempRaumRedSollM1` | |
| `getTempWWsoll` | `setTempWWsoll` |
| `getTempRaumNorSollM1` | `setTempRaumNorSollM1` |
| `getNiveauM1` | `setNiveauM1` |
| `getNeigungM1` | `setNeigungM1` |

Kurzer Test:

```sh
vclient -h localhost -p 3002 -J -c getTempA
```

## Ausprobieren ohne Heizung

Ein Simulator ersetzt `vclient`:

```sh
git clone https://github.com/antoinevalentinHA/boilerack
cd boilerack
python3 -m venv .venv && .venv/bin/pip install .

cat > demo.toml <<'EOF'
[mqtt]
host = "localhost"
client_id = "boilerack-demo"
[read_surface]
prefix = "boiler-demo"
[vclient]
executable = "examples/simulator/vclient"
EOF

.venv/bin/boilerack --config demo.toml
```

In einem zweiten Terminal: `mosquitto_sub -h localhost -t 'boiler-demo/#' -v`

Das eigene Präfix ist Absicht: Simulierte Werte dürfen nie zwischen echten erscheinen.
Aufräumen: `mosquitto_sub -h localhost -t 'boiler-demo/#' --remove-retained -W 2`

## Installation als Dienst

Es gibt noch keine veröffentlichte Version; installiert wird aus dem Repository. Als `root`:

```sh
python3 install.py install --checkout "$PWD" --root / --allow-system-acts
```

Danach zwei Dateien bearbeiten:

- `/etc/boilerack/boilerack.toml`: mindestens `host` unter `[mqtt]` und `executable` unter
  `[vclient]`;
- `/etc/boilerack/boilerack.env`: `BOILERACK_MQTT_PASSWORD=...`. Die Datei muss vorhanden
  sein, darf aber leer bleiben.

```sh
systemctl daemon-reload
systemctl enable --now boilerack.service
journalctl -u boilerack.service -f
```

Eine erneute Installation behält Konfiguration und Passwort bei.

## Konfiguration

| Schlüssel | Standard | Bedeutung |
|---|---|---|
| `[mqtt] host` | **Pflicht** | Name oder Adresse des Brokers |
| `[mqtt] port`, `username`, `tls` | `1883`, –, `false` | |
| `[vclient] executable` | **Pflicht** | Pfad oder Name von `vclient` |
| `[vclient] host`, `port` | – | nur, wenn `vcontrold` auf einem anderen Rechner läuft |
| `[read_surface] prefix` | `"boiler"` | Anfang **aller** Topics, auch der Befehle |
| `[read_surface] heartbeat_period_s` | `30` | Lebenszeichen in Sekunden; `0` schaltet es ab |
| `[transaction_surface] enabled` | `false` | **`true` erlaubt das Schreiben in die Heizung** |
| `[home_assistant] discovery` | `false` | Messwerte in Home Assistant automatisch anlegen |

Vollständige Liste: [Configuration](../configuration.md) (Englisch).

## Topics

| Topic | Inhalt |
|---|---|
| `boiler/telemetry/temperatures/outdoor`, `supply`, `dhw` | Außen-, Kessel-/Vorlauf- und Warmwassertemperatur |
| `boiler/telemetry/dhw/setpoint` | Warmwasser-Sollwert |
| `boiler/telemetry/heating/setpoint`, `reduced_reference` | Raumsollwert normal und reduziert |
| `boiler/telemetry/heating/curve/slope`, `shift` | Neigung und Niveau der Heizkennlinie |
| `boiler/telemetry/burner/modulation`, `state` | Brenner; die Einheit der Modulation ist nicht belegt |
| `boiler/bridge/online` | `online` oder `offline` |
| `boiler/bridge/telemetry_status` | Zustand der Lesekette und Aktualität jedes Werts (JSON) |
| `boiler/bridge/heartbeat` | regelmäßiges Lebenszeichen |

## Schreiben: Befehle und Ergebnisse

> Schreiben ist standardmäßig **ausgeschaltet**. Schalten Sie es erst ein, wenn die
> Messwerte seit einiger Zeit stimmen und **kein anderes System automatisch schreibt**.

| `role` | Bereich | Schritt |
|---|---|---|
| `dhw_setpoint` – Warmwasser-Sollwert | 10 bis 60 °C | 1 |
| `heating_setpoint` – Raumsollwert | 5 bis 30 °C | 1 |
| `heating_curve_shift` – Niveau | −13 bis 40 | 1 |
| `heating_curve_slope` – Neigung | 0,2 bis 3,5 | 0,1 |

Die Grenzen stammen aus der Vorgängerlösung, nicht vom Hersteller. Werte außerhalb werden
abgelehnt, niemals angepasst.

> **Auch innerhalb dieser Grenzen kann ein Wert schaden.** Eine zu hohe Heizkennlinie kann
> eine Fußbodenheizung überhitzen, zu heißes Wasser verbrühen, zu niedrige
> Warmwassertemperaturen sind hygienisch bedenklich. Legen Sie eigene, engere Grenzen fest.
>
> Ist ein Messwert zehnmal zu groß oder zu klein, verwendet Ihre Regelung eine andere
> Einheit: **Schreiben dann nicht einschalten.**

| Ergebnis | Bedeutung |
|---|---|
| `accepted` | verstanden, aber noch nichts geschrieben |
| `applied` | der zurückgelesene Wert ist der gewünschte |
| `rejected` | abgelehnt; der Grund steht in `reason` |
| `timeout` | nicht bestätigt: geschrieben, nicht geschrieben, oder noch ausstehend |

Wichtig:

- Jeder Befehl braucht eine **neue** UUID (Version 4) als `request_id`.
- Befehle niemals mit `retain` senden und das Ablaufdatum höchstens etwa eine Minute in die
  Zukunft legen: Sonst können sie nach einem Neustart erneut ausgeführt werden.
- Befehle **einzeln** senden und jeweils das Ergebnis abwarten.
- Nach `timeout` oder ohne Antwort nicht einfach wiederholen, sondern zuerst den Wert
  ablesen. `vcontrold` kann den Befehl auch später noch ausführen.
- Jeden der vier Werte zuerst einzeln und von Hand testen, mit einem kleinen Schritt:
  [Anleitung](../operations.md#open-the-command-path) (Englisch).
- Die Uhren beider Rechner müssen per NTP synchronisiert sein, sonst gelten Befehle als
  abgelaufen (`expired`).
- Ein einzelner Befehl beginnt meist nach wenigen Sekunden, ausnahmsweise nach bis zu 30.
  Mit `heartbeat_period_s = 5` geht es schneller.
- Schützen Sie `boiler/command` durch Zugriffsrechte (ACL) im Broker.
- Boilerack wiederholt einen Schreibvorgang niemals selbstständig.

Genaues Format: [MQTT interface](../mqtt.md#commands) (Englisch).

## Home Assistant

Drei Möglichkeiten; die beiden Pakete erfordern Home Assistant **2025.4 oder neuer**:

1. **Discovery** (`discovery = true`): Die Messwerte erscheinen automatisch, nur lesend.
2. **Überwachung**:
   [`boilerack_monitoring.yaml`](../../examples/home-assistant/boilerack_monitoring.yaml) in
   den Ordner `packages` kopieren.
3. **Bestätigte Befehle**: zusätzlich
   [`boilerack_commands.yaml`](../../examples/home-assistant/boilerack_commands.yaml)
   kopieren. **Diese Datei schreibt in die Heizung.** Passen Sie vorher `min` und `max` der
   Schieberegler an.

```yaml
- action: script.boilerack_set
  data:
    role: dhw_setpoint
    value: 50
  response_variable: result
```

`result.status` ist `applied`, `rejected`, `timeout`, `no_verdict` (keine Antwort) oder
`not_sent` (Boilerack war nicht bereit). Einzelheiten:
[Home Assistant](../home-assistant.md) (Englisch).

## Fehlersuche

| Beobachtung | Wahrscheinliche Ursache |
|---|---|
| Dienst endet mit Status `2` | Konfiguration fehlerhaft; das Protokoll nennt den Schlüssel |
| Dienst startet alle 10 s neu (Status `1`) | meist ist der Broker nicht erreichbar |
| `Not authorized` im Protokoll | Benutzername oder Passwort falsch |
| `launch failed` im Protokoll | falscher Pfad in `executable` |
| `daemon_unreachable` | `vcontrold` läuft nicht oder ist nicht erreichbar |
| `unsupported_command` / `unknown_command` | der Befehl fehlt in der `vito.xml` |
| Befehle ohne jede Antwort | Schreiben nicht aktiviert oder falsches Präfix |
| `expired` | Uhren nicht synchron oder Ablaufzeit zu kurz |

## Mitmachen

Rückmeldungen zu anderen Anlagen sind besonders wertvoll, auch wenn etwas nicht
funktioniert – gerne auf Deutsch:
[Hardware report](https://github.com/antoinevalentinHA/boilerack/issues/new?template=hardware_report.yml).

## Rechtliches

MIT-Lizenz. Unabhängiges Projekt, weder mit Viessmann verbunden noch von Viessmann
unterstützt. Viessmann, Vitodens, Vitoconnect, ViCare und Optolink sind Marken ihrer
jeweiligen Inhaber. Boilerack ersetzt keine Sicherheitsfunktion des Heizkessels und darf nie
der einzige Frostschutz sein.
