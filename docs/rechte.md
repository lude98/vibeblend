# Rechte und Protokoll

## Leitplanken, keine Sandbox

Die Stufen fangen Versehen ab: ein Skript, das in den falschen Ordner schreibt, ein Export an die falsche Stelle.
Sie halten keinen Angriff auf. Python im Blender-Prozess kann jede Grenze umgehen (`ctypes`, ein eigener Prozess über
einen nicht erfassten Weg, Code, der den Wächter selbst ändert). Wer fremden Code nicht laufen lassen will, braucht
eine echte Sandbox.

Der Standard ändert nichts: Stufe `files`, Erlaubnisliste `*`. Dann ist der Wächter nicht eingehängt.

## Stufen

| Stufe | Szene ändern | Dateien schreiben | Öffnen, Import, Undo, `recover`, `checkpoint restore` |
|---|---|---|---|
| `read` | nein: Änderungen werden zurückgenommen und gemeldet („read-only: changes undone“) | nur verwaltete Ordner | nein |
| `scene` | ja | nur verwaltete Ordner | ja |
| `files` | ja | verwaltete Ordner und Erlaubnisliste | ja |

Einstellen (Flags gewinnen vor Add-on-Einstellungen, diese vor der Umgebung):

| Wo | Stufe | Erlaubnisliste |
|---|---|---|
| Umgebung | `VIBEBLEND_TIER` | `VIBEBLEND_ALLOW` |
| Headless | `--tier` | `--allow` |
| Add-on-Einstellungen | „Permission tier“ | „Allowed folders“ |

Eine Einstellung, die auf ihrem Standard steht (Files bzw. `*`), überstimmt die Umgebung nicht.

Die Erlaubnisliste sind Ordner, getrennt mit dem Pfadtrenner des Systems (`;` unter Windows, `:` sonst). `*` heißt
überall. Eine unbekannte Stufe in `VIBEBLEND_TIER` bricht den Import des Add-ons mit einer klaren Zeile ab, die die gültigen Namen nennt (`read, scene, files`); es sind dann noch keine Handler eingehängt. Ein Flag `--tier` hilft dagegen nicht: die Umgebung wird beim Import geprüft. `ping` nennt die Stufe, wenn sie vom Standard abweicht.

## Verwaltete Ordner

Immer erlaubt, auch bei `read` und `scene`:

| Ordner | Warum |
|---|---|
| Ledger-Ordner (`<datei>.vibeblend`, bei ungespeicherten Dateien im Temp-Ordner) | Pipeline-Stand |
| Temp-Ordner des Systems | Merge, Ansichten, Checkpoints |
| Cache (`VIBEBLEND_CACHE`, sonst `~/.cache/vibeblend`) | Zwischenergebnisse |
| Protokoll-Ordner | siehe unten |

Die Standardordner werden beim Start festgehalten. Nutzer-Code kann sie danach nicht mehr verschieben.

## Was geprüft wird

Nur Code, den der Nutzer oder die KI geschrieben hat (`exec`, der Ausdruck bei `inspect`). `vb.*`-Befehle, die dieser
Code aufruft, werden wie Nutzer-Code geprüft. Vertrauenswürdig sind nur der Start von Workern und Engines, das
Protokoll und das Verschieben des Ledgers.

| Prüfung | Was sie tut |
|---|---|
| Audit-Hook (`sys.addaudithook`) | verweigert Schreiben, Löschen, Umbenennen, Verknüpfen, `chmod`, `mkdir` und Dateien öffnen zum Schreiben außerhalb der Erlaubnis; Prozessstarts (außer bei Stufe `files` mit `*`) |
| Datei-Operatoren (`bpy.ops`) | Speichern (`wm.save_mainfile`, `wm.save_as_mainfile`), Export (`export_scene.*`, `wm.*_export`), `image.save_as`, `text.save_as`, `screen.screenshot*`, `sound.mixdown`, `render.render` und `render.opengl` mit `write_still` oder `animation` (bei `scene=` gilt der Pfad dieser Szene) werden gegen die Erlaubnis geprüft; `wm.save_homefile` und `wm.save_userpref` brauchen `files`. Öffnen, Import und alles, was eine Datei lädt und den Undo-Stapel leert (`wm.open_mainfile`, `wm.read_homefile`, `wm.read_factory_settings`, `wm.revert_mainfile`, `wm.recover_*`), brauchen `scene`. `//`-Pfade werden vorher zu absoluten Pfaden. |
| Pipeline-Schritte | `export` und `engine_verify` brauchen `files`; darunter antworten sie mit einer Zeile „refused“. Bei `files` muss der Export-Ordner in der Erlaubnis liegen. Bei `read` starten Pipeline-Schritte gar nicht (sie bräuchten `scene`). `vb.rollback` eines Exports braucht dieselbe Erlaubnis und lässt den Verlauf sonst unberührt. |
| Wächter-Helfer | `trusted()` und `add_managed()` verweigern Aufrufe von Code, dessen Dateiname nicht im Add-on-Ordner liegt (auch beim Standard). Das geht nur nach dem Dateinamen: ein gefälschter Name bei `compile()`, Add-on-Helfer, die `add_managed` für den Aufrufer rufen (etwa `Ledger(pfad)`), und die privaten Zustände `_tls`/`_state` umgehen es absichtlich. Leitplanke, keine Sandbox. |

Eine Verweigerung nennt den Pfad und die Stufe („refused: write … (tier scene)“). Auch wenn der Code sie abfängt,
steht sie unter der Antwort.

## Protokoll

Jeder `exec` und jedes `inspect` schreibt eine Zeile.

| Was | Wert |
|---|---|
| Ordner | `VIBEBLEND_LOG_DIR`, sonst `%LOCALAPPDATA%\vibeblend\logs` (Windows) bzw. `~/.local/state/vibeblend/logs` |
| Datei | `exec-JJJJMMTT.jsonl`, eine je Tag |
| Aufbewahrung | 14 Tage; ältere Dateien werden beim ersten Schreiben des Tages gelöscht |
| Felder | `t` (Zeit mit Zeitzone), `tier`, `cmd` (`exec` oder `inspect`), `code` (bis 20 000 Zeichen), `ok`, `ms`, `refused` (Liste) |
| Ausschalten | `VIBEBLEND_LOG=0` |

Das Protokoll ist bei jeder Stufe an, auch beim Standard, und speichert den Code unverändert (samt Pfaden und Tokens, die darin stehen). `VIBEBLEND_LOG=0` schaltet es ab. Der Ordner wird beim Start festgehalten; Nutzer-Code kann ihn per Umgebung nicht umlenken. MCP-Ressourcen (`resource`) schreiben keine Zeile.

Lässt sich das Protokoll nicht schreiben, steht einmal „exec log off: …“ unter der Antwort. Der Aufruf selbst läuft
weiter.

## Bekannte Lücken

Was die Prüfung nicht sieht oder nicht ganz richtig beurteilt:

- `inspect` bei Stufe `read` behält seine Änderungen: nur `exec` nimmt sie zurück.
- Reine Lesezugriffe können bei `read` eine volle Wiederherstellung auslösen, etwa `vb.render` oder das Zuweisen einer
  Eigenschaft mit ihrem eigenen Wert (der Fingerabdruck sieht die Berührung, nicht den Wert).
- Threads, Timer und App-Handler, die Nutzer-Code startet, laufen außerhalb von `user_code()` und sind ungeprüft.
- Schreiben aus C-Code ohne Audit-Ereignis: `Image.save()`, `save_render`, Grease-Pencil-Exporte, `export_mesh.*` und
  `export_anim.bvh` (Blender 4.2), `file.unpack_all`, `image.save`, `image.save_all_modified` und Physik-Cache-Bakes
  (`ptcache.bake*`, `fluid.bake_*`). Bei `text.save_as`, `screen.screenshot*` und `sound.mixdown` ohne `filepath` gibt
  es keinen Pfad zu prüfen.
- `os.utime`, `os.chown`, `os.truncate` über einen Dateideskriptor, `sqlite3`, `_winapi.CreateFile` und
  `CreateJunction`.
- POSIX: `os.open` mit `dir_fd` wird gegen das Arbeitsverzeichnis beurteilt, wenn der Deskriptor sich nicht auflösen
  lässt. Ein Symlink mit `..` kann an `abspath` vor `realpath` scheitern.
- `os.makedirs(exist_ok=True)` auf einen vorhandenen Ordner hinterlässt einen Eintrag in `refused`, obwohl nichts
  geschrieben wurde.
- Pfade mit `\\?\` und UNC-Schreibweise gegen Laufwerksbuchstaben werden verweigert, nicht erlaubt (sicher, aber
  lästig). Wer sie braucht, nimmt die übliche Schreibweise.
- Stufe `read`: Der Fingerabdruck kostet etwa 0,1 s je Durchlauf bei 20 000 Objekten. Er sieht manches nicht: Pose-Bones,
  Strips, Modifier-Eigenschaften, einige ID-Typen. Handler von Fremd-Add-ons auf dem Depsgraph können ein unnötiges
  Undo auslösen.
- Blender 4.2: der Operator-Weg (`_BPyOpsSubModOp.__call__`) ist nicht getestet; geprüft wurde 5.x.
- Rechte im Blender-Fenster (Einstellungen, Undo-Stapel) sind nur dort sichtbar: Zeile 8 in
  [auf-dem-pc.md](auf-dem-pc.md).
