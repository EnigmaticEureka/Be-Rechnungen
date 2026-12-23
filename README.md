# Be-Rechungen

Be-Rechungen ist eine lokale deutschsprachige Desktop-Anwendung für Offerten, Rechnungen, Kunden, Standardleistungen und PDF-Dokumente im Schweizer Schreiner-/Handwerksumfeld.

Die Anwendung ist eine originale Implementierung. Sie kopiert keine proprietären Namen, Oberflächen, Logos, Datenbanken, Lizenzmechanismen oder Code von bestehenden Produkten.

Autor: Be-Rechungen Team, <dev@example.invalid>

## Funktionen

- Startseite mit Schnellaktionen und letzten Dokumenten
- Kundenverwaltung mit Suche, Detaildaten und Dokumenthistorie
- Artikel- und Leistungsverwaltung mit Schreiner-Standardpositionen
- Offerten und Rechnungen mit Statusverwaltung
- Rechnung direkt aus einer Offerte erzeugen
- Dokumenteditor mit Positionstabelle, Rabatt, MwSt, Live-Berechnung und Artikelübernahme
- Präzise Berechnung mit `Decimal`, MwSt-Gruppierung und Rundung `0.01` oder `0.05`
- Schweizer Währungsformat, z. B. `CHF 2’963.80`
- PDF-Export, Drucken und Druckvorschau mit gemeinsamem PDF-Layout
- Grafische PDF-Vorlagen mit importierbarer PDF-Hintergrundvorlage
- SQLite-Datenbank mit Demo-Daten
- CSV-Export für Kunden und Dokumentlisten
- Datenbank-Backup und Wiederherstellung
- QR-Rechnung vorbereitet, aber bewusst deaktiviert, bis QR-Bill vollständig normkonform implementiert ist

## Installation für Entwicklung

Python 3.11 oder neuer wird empfohlen.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Falls `python` unter Windows nicht gefunden wird, Python von <https://www.python.org/downloads/windows/> installieren und die Option „Add python.exe to PATH“ aktivieren.

## Starten

```powershell
python main.py
```

Beim ersten Start wird automatisch eine lokale SQLite-Datenbank unter `data/be_rechungen.sqlite3` mit Demo-Daten angelegt.

## Tests

```powershell
python -m pytest -q
```

Die Tests prüfen:

- Decimal-Berechnungen und MwSt-Gruppierung
- Rundung auf `0.05` anhand der Musterrechnung
- Schweizer Währungsformat und deutsche Dezimal-Eingaben
- Nummernkreise mit Jahresreset
- Rechnungserstellung aus Offerte
- PDF-Vorlagen- und Layout-Hilfslogik

## MSI bauen

Für einen lokalen Windows-MSI-Build wird `cx_Freeze` als zusätzliche Build-Abhängigkeit verwendet.

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-build.txt
python setup_msi.py bdist_msi
```

Der Installer wird unter `dist/` erzeugt. Im installierten Zustand speichert die App Datenbank, Logs, Exporte und Vorlagen-Cache unter `%LOCALAPPDATA%\Be-Rechungen\...`. Im Entwicklungsmodus bleiben diese Ordner im Projektverzeichnis.

Nach Änderungen an Code, UI oder Assets muss der MSI-Installer vor einer Weitergabe erneut gebaut werden.

Der Windows-Build bündelt die Microsoft Visual C++-Laufzeit lokal mit der App. Der Build prüft die benötigten x64-DLLs im App-Ordner und im MSI und bricht bei fehlenden Dateien ab, auch bei `--skip-build`. cx_Freeze kann beim Build die Microsoft-Laufzeit herunterladen; der fertige Installer benötigt dafür keine Internetverbindung. Die Microsoft-Lizenz wird mitgeliefert. Laufzeit und Build-Abhängigkeiten müssen für Sicherheitsupdates regelmässig aktualisiert und der Installer neu gebaut werden.

Vor der Weitergabe den Installer auf sauberen, aktualisierten 64-Bit-Windows-10- und Windows-11-Testsystemen ohne installierte Visual-C++-Laufzeit offline installieren und starten. PDF, Druckvorschau und Datenpersistenz prüfen. Aktualisierungen separat mit einer gesicherten Testdatenbank prüfen; ein Update derselben MSI-Version ist nicht automatisch gewährleistet.

Für einen einmaligen Build mit automatischem Start des Installers kann unter Windows
`build_and_install.bat` doppelt angeklickt werden. Das Skript erstellt die virtuelle
Umgebung bei Bedarf, installiert die Build-Abhängigkeiten, führt die Tests aus und startet
anschliessend den MSI-Installer.

## macOS-App bauen und aktualisieren

Der Mac-Build muss auf einem Mac erstellt werden. Der Build verwendet die Architektur des Python-Interpreters auf diesem Mac (Apple Silicon oder Intel). Für die erste Einrichtung wird Python 3.12 empfohlen. Im Terminal im Projektordner:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-macos-build.txt
python build_macos.py --dmg
```

Wenn `.venv` bereits auf dem Mac eingerichtet ist, genügt es, sie zu aktivieren und die Abhängigkeiten zu installieren. Die erstellte App liegt unter `dist/Be-Rechungen.app`; mit `--dmg` entsteht zusätzlich ein datiertes DMG im Ordner `dist/`. Beim nächsten Build werden die generierten App-Builddateien unter `dist/` ersetzt, ältere datierte DMG-Dateien bleiben erhalten. Für eine reine App ohne DMG: `python build_macos.py`.

Alternativ kann auf dem Mac `build_and_install.command` doppelt angeklickt werden. Das Skript
richtet die virtuelle Umgebung ein, installiert die Build-Abhängigkeiten, führt die Tests aus
und erstellt die DMG. Vor dem Ersetzen einer bestehenden App wird nachgefragt; falls die
automatische Installation nicht möglich ist, wird die DMG geöffnet.

Zur Installation das DMG öffnen und `Be-Rechungen.app` nach `Programme` ziehen. Für ein Update die App zunächst beenden, ein Backup über **Einstellungen → Datenbank sichern** erstellen und die neue App in `Programme` anstelle der bisherigen App ablegen. Datenbank, Logs und Vorlagen-Cache liegen ausserhalb der App und werden beim Ersetzen der App nicht gelöscht.

Die installierte Mac-App verwendet `~/Library/Application Support/Be-Rechungen/data/be_rechungen.sqlite3`. Der Entwicklungsstart verwendet weiterhin `data/be_rechungen.sqlite3` im Projektordner; diese Datenbanken werden nicht automatisch synchronisiert. Soll die installierte App bestehende Daten übernehmen, zuerst eine Sicherung erstellen und diese in der App über **Einstellungen → Datenbank wiederherstellen** auswählen; danach die App neu starten. Die Wiederherstellung ersetzt die aktuelle Datenbank der App. Beim ersten Start ohne Datenbank werden Demodaten angelegt.

Datensicherungen werden als geprüfte SQLite-Snapshots erstellt. Eine Wiederherstellung wird zunächst vorbereitet und erst beim nächsten Start ausgeführt. Vor dem Ersetzen erstellt die App eine geprüfte Sicherheitskopie der bisherigen Datenbank im Datenbankordner und zeigt deren Pfad an. Die Daten werden nicht zusammengeführt. Andere Instanzen und Programme, die auf die Datenbank zugreifen, müssen geschlossen sein. Eine bestehende leere Datenbank wird nicht automatisch mit Demodaten gefüllt.

Eine ältere Mac-App, die ihre Daten unter `~/AppData/Local/Be-Rechungen` angelegt hat, verwendet diese Daten weiter, solange unter `~/Library/Application Support/Be-Rechungen` keine Datenbank vorhanden ist. Sind beide Datenbanken vorhanden, wird die unter `Library/Application Support` verwendet. Keine Datenbank wird automatisch verschoben oder überschrieben.

Importierte PDF-Hintergründe und Bilder können absolute Pfade enthalten. Nach einem Wechsel von Windows auf macOS müssen diese Dateien gegebenenfalls kopiert und im Vorlageneditor erneut ausgewählt werden. Den Projektordner und seine `data/`-, `logs/`- und `exporte/`-Ordner beim Aktualisieren des Quellcodes nicht überschreiben oder löschen.

Der Build ist zunächst nicht mit einer Apple Developer ID signiert oder von Apple notarisiert; macOS kann deshalb beim Öffnen warnen. Vor einer Weitergabe oder dem produktiven Einsatz müssen App-Start, Rechnung, Offerte, Mahnung, Vorlagen, PDF-Export, Druckvorschau und Drucken auf dem Ziel-Mac geprüft werden. Weitere Informationen: [Apple Developer ID](https://developer.apple.com/developer-id/) und [PyInstaller für macOS](https://pyinstaller.org/en/stable/usage.html).

## Demo-Rechnung

Die Demo-Daten enthalten die Musterrechnung:

- Kunde: Musterkunde AG, Beispielstrasse 1, 8000 Musterstadt
- Rechnung: `425.235`
- Datum: 22. Mai 2026
- Ihre Referenz: Beispiel
- Kundennummer: K-0001
- Total exkl. MwSt: `CHF 2’963.80`
- MwSt 8.1% mit `0.05`-Rundung: `CHF 240.05`
- Total inkl. MwSt: `CHF 3’203.85`

## Bekannte Einschränkungen

- QR-Rechnung ist architektonisch vorbereitet, aber nicht aktiviert. Für eine produktive QR-Rechnung fehlen QR-Code-Generierung, vollständige Swiss-Payment-Standards-Validierung und Layoutprüfung.
- Excel-Export ist in den Abhängigkeiten vorbereitet; im MVP sind CSV-Exporte umgesetzt.
- Native Windows-Datei- und Druckdialoge werden vom Betriebssystem dargestellt; deren Aussehen kann vom App-Theme abweichen.
- Der MSI-Build ist als konservativer erster Release-Versuch gedacht. Vor Auslieferung sollte der erzeugte Installer einmal auf einem sauberen Windows-Benutzerprofil installiert und manuell geprüft werden.

## Projektstruktur

```text
app/
  models/       SQLite, Tabellen und Repositories
  services/     Berechnung, Nummerierung, Dokumentlogik, PDF, Backup
  ui/           PySide6-Fenster und Seiten
  utils/        Geldformat, Validierung, Logging
tests/          Unit Tests für Geschäftslogik
main.py         Einstiegspunkt
setup_msi.py    cx_Freeze MSI-Build
```
