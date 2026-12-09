# Login mit Refresh-Token

**Warum das Thema?** 1KOMMA5° hat auf der Login-Seite `auth.1komma5grad.com` seit Dezember 2026 ein Cloudflare-Turnstile-Captcha vorgeschaltet. Das Captcha löst sich im Browser durch ein JavaScript-Widget, kann also nicht aus einer Headless-Umgebung wie Home Assistant bedient werden. Für bestehende Setups bleibt alles beim Alten: der Refresh-Token im HA-Cache erneuert sich im Hintergrund. **Neueinrichtungen** oder Setups, deren Refresh-Token ungültig wurde, brauchen den hier beschriebenen Umweg: einen Refresh-Token einmal aus einem Browser-Login holen und ins HA-Formular einfügen.

Der SDK-Hintergrund: [`mrebbert/1komma5-api` README, Abschnitt "Captcha on the login page"](https://github.com/mrebbert/1komma5-api#captcha-on-the-login-page).

## Schritt 1: Browser-Login auf app.1komma5grad.com

1. Öffne https://app.1komma5grad.com in einem regulären Browser (Firefox, Chrome, Safari).
2. Logge dich mit E-Mail und Passwort an. Das Captcha-Widget löst sich hier interaktiv.
3. Warte, bis die App-Oberfläche geladen ist.

## Schritt 2: Refresh-Token aus dem Browser-Storage holen

Die Web-App schreibt den Refresh-Token in Local Storage. Zwei Wege führen hin:

### Variante A: Bookmarklet (ein Klick)

Lege dieses Lesezeichen in deinem Browser an und klicke es auf einer eingeloggten Session an:

```js
javascript:(function(){try{var keys=Object.keys(localStorage).filter(function(k){return k.indexOf("auth0")>-1||k.indexOf("@@auth0")>-1});var tok=null;keys.forEach(function(k){try{var raw=localStorage.getItem(k);var o=JSON.parse(raw);if(o&&o.body&&o.body.refresh_token){tok=o.body.refresh_token}else if(o&&o.refresh_token){tok=o.refresh_token}}catch(e){}});if(!tok){alert("Refresh-Token nicht gefunden. Bitte neu einloggen und Bookmarklet erneut ausfuehren.");return}prompt("Refresh-Token fuer HA-Integration (Strg+C kopiert):",tok)}catch(e){alert("Fehler: "+e)}})();
```

Ein Prompt-Fenster zeigt den Token. Markieren, kopieren, fertig.

### Variante B: DevTools von Hand

1. DevTools öffnen (F12 oder ⌥⌘I).
2. Tab "Application" / "Anwendung" → Seitenleiste "Local Storage" → `https://app.1komma5grad.com`.
3. Suche nach einem Eintrag, dessen Key `@@auth0spajs@@::...` enthält.
4. Der Wert ist JSON mit einem Feld `body.refresh_token`. Kopiere diesen String (ohne Anführungszeichen).

## Schritt 3: Token in die HA-Integration einfügen

### Neueinrichtung

1. **Einstellungen → Geräte & Dienste → Integration hinzufügen → 1KOMMA5°**.
2. Im Menü `Mit Refresh-Token anmelden (empfohlen)` auswählen.
3. E-Mail-Adresse und den kopierten Token eintragen.
4. Falls das Konto mehrere Systeme hält, folgt der gewohnte System-Auswahl-Schritt.

### Bestehendes Setup auf Refresh-Token umstellen

1. **Einstellungen → Geräte & Dienste → 1KOMMA5° → ⋮ → Konfigurieren**. (Die Integration muss den `reconfigure`-Menüschritt zeigen; falls nicht sichtbar, HA-Core aktualisieren.)
2. `Mit Refresh-Token anmelden` wählen und wie bei der Neueinrichtung fortfahren. Das bisherige Passwort wird aus der Config-Entry entfernt.

### Token wurde ungültig (HA meldet `reauth required`)

1. HA zeigt im Issues-Panel eine Aufforderung zum Reauth.
2. `Mit Refresh-Token anmelden` wählen und einen frischen Token aus Schritt 1 und 2 einfügen.

## Was speichert HA?

- **Config-Entry** (`username`, `refresh_token`): dauerhaft, in `.storage/core.config_entries`.
- **SDK-Cache** (`.storage/onekommafive.token.<entry_id>`): der zur Laufzeit gültige Token-Satz. Rotiert der Vendor den Refresh-Token bei jedem Refresh, hält diese Datei den aktuellen Stand, sodass der Config-Entry-Token irrelevant wird nach dem ersten erfolgreichen Refresh.

Beide Dateien gehen in HA-Snapshots mit. Keine extra Backup-Aktion nötig.

## Sicherheit

Der Refresh-Token ist ein langlebiges Credential, das API-Zugriff im Namen deines 1KOMMA5°-Accounts gewährt. Behandle ihn wie ein Passwort: nicht in Logs posten, nicht in Chats teilen, nicht in öffentliche Repos committen. Beim Posten von HA-Diagnosen prüft die Integration bereits, dass der Token nicht herausleakt.

## Grenzen

- **Kein Bypass des Captchas**: Die hier beschriebene Methode arbeitet mit 1KOMMA5°, nicht gegen sie. Der Browser-Login löst das Captcha wie vorgesehen; HA bekommt nur den langlebigen Token, den der Vendor dafür ohnehin ausgibt.
- **Token-Lebensdauer**: Auth0-Tenants mit aktivierter Refresh-Token-Rotation geben bei jedem Refresh einen neuen Token aus; die Integration schreibt ihn automatisch in ihren SDK-Cache. Ohne Rotation reicht ein einmaliger Export.
- **Passwort-Reset**: Setzt du dein 1KOMMA5°-Passwort zurück oder meldest dich in allen Browsern ab, invalidiert der Vendor eventuell alle Refresh-Tokens. Dann hilft nur ein frischer Export.
