# RemoteLive

[Android-app](App/README.md) · [Download RemoteLive.apk](https://github.com/FlorisP/RemoteLive/releases/latest/download/RemoteLive.apk)

Open op je telefoon met Tailscale het adres uit `%LOCALAPPDATA%\PartyBobs\BobLive\address.txt`. Kies op **/** een game. **QUIT** verlaat het spel en opent de RemoteLive-spellenlijst. In Sandbox kies je **MENU** voor de andere experimenten. **⛶** opent volledig scherm. De pc moet ingeschakeld zijn en de gebruiker aangemeld. Elke game heeft één telefoonsessie en daarnaast ruimte voor één lokale AI-test. De telefoonsessie stopt uiterlijk na 24 uur zonder speler. De stream geeft beeld, aanrakingen en het bestaande spelgeluid door. Via Tailscale staat geluid altijd aan. Als de browser automatisch afspelen blokkeert, start het geluid bij de eerste tik in het spel.

## Indeling

- `private.py` beheert de Windows-processen. `server.py` start de gameserver of een losse AI-test.
- `games/` bevat de catalogus, sessies, bestandsmonitor, Unity-host en streaming.
- `unity/` bevat de C#-code die de host in de speelkopie zet.
- `gateway/` verzorgt de Tailscale-toegang en routering. `web/` bevat het menu en de spelers.
- `previews/` beheert de emulator, appvoorbeelden en APK-controles.
- `App/` bevat de Android-client. `tests/` bevat de Python-tests en mobiele browsertest.

## Geluid

Alle testkopieën krijgen `RemoteLiveAudio.cs` via de host. OnAudioFilterRead leest de mix van de eigen AudioListener, ook bij vertraagde speltijd. Zonder werkende audiocallback schakelt de testkopie over op AudioRenderer. In die modus kan de speltijd ook het geluid vertragen of pauzeren. De microfoon en de systeemaudio van de pc blijven buiten de stream. De audioblokken gaan via een aparte geauthenticeerde loopbackverbinding naar dezelfde gameserver. De speler ontvangt PCM16 mono via de bestaande WebSocket, ook bij WebRTC-beeld. Bij 48 kHz is dit circa 0,77 Mbit/s extra. Een verborgen speler krijgt geen audioblokken.

Een scène zonder actieve audiobronnen blijft stil. Controleer bij problemen het mediavolume op de telefoon, de geluidsinstellingen van het spel en `RemoteLive audio first block` in play.log. Test ook hervatten en terugkeren via QUIT. De browsertest meldt de piekwaarde van de afgespeelde blokken. Nul betekent dat er op dat moment stilte in de mix zat.

| Game | Route | Geïsoleerde kopie |
| --- | --- | --- |
| Party Bobs | /party | Library/BobLivePlayer |
| Brainmaxxing 9000 | /brain | Library/BrainLivePlayer |
| Wordfitt | /wordfitt | Library/WordfittLivePlayer |
| Crash Pets | /crashpets | Library/crashpetsLivePlayer |
| Death Is No Excuse | /dine | Library/dineLivePlayer |
| Drift Gear | /driftgear | Library/driftgearLivePlayer |
| Kitchen Royale | /kitchen | Library/kitchenLivePlayer |
| My Little Roomies | /roomies | Library/roomiesLivePlayer |
| My Little Roomies 2 | /roomies2 | Library/roomies2LivePlayer |
| Nauti Gills | /nauti | Library/nautiLivePlayer |
| Planet Rockshot | /rockshot | Library/rockshotLivePlayer |
| Punchball | /punchball | Library/punchballLivePlayer |
| Sandbox | /sandbox | Library/sandboxLivePlayer |
| Spinblades | /spinblades | Library/spinbladesLivePlayer |

De Windows-taak `RemoteLive` start bij aanmelding. De Python-supervisor start de Tailscale-gateway, één gedeelde gameserver en waar ingesteld de appserver. Elke spelroute heeft een eigen lokale poort, sessiesleutels, beeld, invoer en Unity-kopie. De gedeelde gameserver schrijft per route naar `%LOCALAPPDATA%/RemoteLive/games/private.log`. Het Unity-log blijft in `Library/BobLive/play.log` van elk project. De gateway accepteert alleen persoonlijke, ongetagde apparaten van dezelfde gebruiker. De apparaatnaam is `remote-live`. Hergebruik de bestaande profielmap voor dezelfde Tailscale-identiteit en hetzelfde IP-adres. De oude hoofdlink opent nu het keuzescherm. De oude WebSocket-route `/live` blijft werken voor Party Bobs.

## Spelstatus en capaciteit

De startpagina ververst de status elke twee seconden. **Starten** opent een nieuwe testkopie. **Bezig met starten** betekent dat de plek al gereserveerd is. **Direct spelen** hergebruikt de draaiende kopie. **In gebruik** geeft aan dat er een speler verbonden is. Bij een verborgen tabblad verbreekt de automatische speler de verbinding en bij terugkeer verbindt hij opnieuw.

Bij een mislukte start of update toont de speltegel **Wacht op codewijziging**. RemoteLive laat de Unity-plek vrij en bewaakt de bestanden tot een relevante wijziging of 24 uur inactiviteit. Na een wijziging probeert het spel opnieuw zodra er genoeg geheugen en een vrije plek zijn. Een verbonden speler kan op het laadscherm blijven. Ook wijzigingen tijdens compilatie tellen mee. Gewoon afgesloten spellen en losse AI-tests starten nooit automatisch opnieuw.

Draaiende privéspellen en mislukte starts die op herstel wachten gebruiken Windows-mapmeldingen. RemoteLive registreert bij de start Assets, Packages, ProjectSettings, gekoppelde mappen en de map met speeltestcode. Na twee seconden zonder nieuwe meldingen vergelijkt het de opgeslagen bestanden met de beginsituatie. In rust zijn er geen periodieke projectscans. Als Windows geen meldingen kan leveren, meldt de server dit in het log en controleert hij tijdelijk eens per minuut tot de volgende spelstart. Bij een relevante wijziging herstart een vrije kopie vanzelf. Tijdens het spelen ziet een tweede scherm **In gebruik · update beschikbaar**. Na **QUIT** begint de herstart meteen bij een bevestigde wijziging. Na een verbroken verbinding krijgt de speler acht seconden om terug te komen. Tijdens **Nieuwe versie voorbereiden…** kun je al tikken en wachten op de nieuwe sessie. Daarna verschijnt **Direct spelen**. Gesloten spellen laden de nieuwste bestanden bij de volgende start. AI-sessies blijven afzonderlijk.

Maximaal vier RemoteLive-editors tellen mee, inclusief opstarten en afsluiten. De gewone editor valt erbuiten. Bij een vijfde spel stopt de langst inactieve sessie via haar eigen idle-signaal. De plek komt pas vrij na het afsluiten van het proces. Als alle vier bezet zijn, wacht het nieuwe spel zonder een speler te onderbreken. Een afgesloten sessie begint de volgende keer opnieuw.

De actieve sessie streeft naar 60 FPS. Zonder speler gaat Unity naar 1 FPS en stopt de stream. Na 24 uur zonder speler sluit de kopie. Elke drie seconden controleert de server het beschikbare fysieke geheugen van Windows. Onder 4 GB (4.096 MiB) sluit eerst de langst inactieve testkopie. De server wacht tot die is afgesloten en meet opnieuw voordat hij eventueel een volgende sluit. Actieve spelers, opstartende kopieën en de gewone editor blijven ongemoeid. Controleer de meting in het projectlog via `RemoteLive target`. De server beheert `Library/BobLive/state.txt` zelf.

## Flutter-apps

Kies **Apps** in het menu. Elke app heeft één knop met de status van de nieuwste commit. Het menu start geen builds. Tijdens het bouwen ververst de status ongeveer elke 15 seconden, anders binnen circa anderhalve minuut. **Gebouwd** betekent dat de pc de testversie nog moet ophalen. **Klaar op de pc** betekent dat de gecontroleerde lokale kopie beschikbaar is. Een groene app opent direct de lokaal gecontroleerde versie. Na het starten controleert de pc op de achtergrond of er een nieuwere commit is. Een nieuwe testversie wordt bij de volgende start gebruikt. Pull requests draaien alleen controles. Op main bouwt `preview.yml` na de controles automatisch bij wijzigingen aan lib, android, assets, fonts, shaders, pubspec.yaml, pubspec.lock, l10n.yaml, build.yaml of de previewworkflow. De pc zoekt ongeveer elke twee minuten naar voltooide testversies, ook met het menu gesloten. Deze controle start geen builds of emulator. Bij een ontbrekend of verlopen bestand kan een tik een handmatige run aanvragen. Officiële releases blijven handmatig. Na geslaagde tests levert de previewworkflow een tijdelijk privéartefact voor Android x64. De pc controleert de workflow, commit en SHA-256, ondertekent lokaal met de Android-debugsleutel en verifieert de pakketnaam met achtervoegsel `.preview`. Een herhaalde test van dezelfde commit gebruikt de lokale kopie. Na een tik blijft de pc de aangevraagde build volgen, downloaden en controleren, ook als je het menu sluit. Opnieuw tikken volgt dezelfde taak. Alleen de gecontroleerde lokale versie krijgt een groene status. Android kan dan nog moeten starten. Bij wijzigingen buiten de genoemde buildpaden blijft de bestaande testversie geldig. Bij een onvolledige vergelijking wordt geen oudere versie gekozen. Een mislukte test opent nooit de officiële versie. RemoteLive werkt de bestaande testapp op dezelfde emulator bij met `adb install -r` en behoudt de testgegevens. Gegevens van een eerder gebruikte release blijven apart. De telefoon ontvangt via **Updates** alleen gecontroleerde releases van deze apps.

De liveweergave deelt één aparte Android-emulator. Tikken, vegen, lang indrukken en Terug werken via de stream. De stream stuurt maximaal drie onbevestigde beelden en geeft aanrakingen direct door. Bij een trage verbinding slaat hij tussenliggende beelden over. De beeldsnelheid hangt af van de emulator en verbinding. Audio, camera, multitouch en echte toestelfuncties worden niet doorgestuurd. De emulator heeft eigen opslag. Gebruik testaccounts en testgegevens. Handelingen in een gekoppelde onlinedienst kunnen wel echte gegevens wijzigen. Na 24 uur zonder speler of bij minder dan 4 GB vrij RAM wordt de ongebruikte emulator afgesloten.

### Installatie op de pc

- Gebruik de Android SDK onder `%LOCALAPPDATA%/Android/Sdk`, een eigen AVD `RemoteLiveTest` met Google APIs x86_64, Android 33, 540×1080 en 240 dpi. Reserveer emulatorpoort 5580 en lokale gRPC-poort 8556. Setup.ps1 maakt de Python-koppeling met het protocol uit de geïnstalleerde emulator-SDK. Gebruik altijd de lokale tokencontrole van de emulator. De browser krijgt geen token. Zonder deze koppeling gebruikt de server de tragere ADB-schermafbeeldingen en verwerkt hij vegen na het loslaten. Gebruik geen persoonlijk Google-account. De lokale service luistert alleen op 127.0.0.1:18694. De gateway controleert de Tailscale-eigenaar en de WebSocket-origin.
- Gebruik voor GitHub de bestaande Git Credential Manager van de Windows-gebruiker met toegang tot de gekozen repositories, releases en Actions. Bewaar geen toegangssleutels in de repository. Per app bevat `%LOCALAPPDATA%/RemoteLive/apps/config.json` een vermelding met als sleutel de repositorynaam binnen FlorisP en velden `id`, `name`, `cert` (SHA-256 van het releasecertificaat in kleine letters zonder dubbele punten) en `asset` (vaste naam van de APK). Controleer deze waarden tegen een vertrouwde release. Voeg op Android de SHA-256 van de UTF-8-tekst `id:cert` toe aan appPins voor een nieuwe app. Houd de lijst en APK’s privé.
- De releasesynchronisatie voegt RemoteLive zelf toe. Houd RemoteLive buiten de previewconfiguratie in `apps/config.json`. De telefoon verwerkt de eigen update als laatste en slaat die tijdens het spelen over.
- De server controleert GitHub Releases bij het starten en wanneer de Android-app de updatelijst opvraagt. Dit geldt ook voor automatische updateverzoeken van de telefoon. Gelijktijdige verzoeken delen één controle. Na afloop blijft de uitkomst vijf minuten geldig. Zonder verzoek start er geen nieuwe releasecontrole. Duurt de controle langer dan tien seconden, dan krijgt de telefoon de laatst gecontroleerde lijst. De download gaat op de pc door. De statuscontrole van het geopende Apps-menu staat hier los van. De app controleert het certificaat zelfstandig. Testversies gaan nooit naar de telefoon. De oude Android-client ontvangt alleen games. Controleer `apps/private.log` en `apps/index.json` in de runtime-map. Test met `python -m unittest discover` vanuit de serveromgeving en `go test ./...` in gateway.

## Spelupdates voor eigen apparaten

Standaard vereist de scanner een publicatiebewijs met bijbehorende SHA-256 uit de Party Bobs-releasetaak. Voor alle gecontroleerde lokale testbuilds is expliciete toestemming van de pc-eigenaar nodig. Het lokale bestand `%LOCALAPPDATA%/RemoteLive/allow-local-tests` schakelt die optie in. Verwijder het om na de volgende controle terug te gaan naar uitsluitend gepubliceerde builds.

Elk Tanoshi-spel heeft één vaste Android-ID in ProjectSettings. De lokale bouwtaak en de updater gebruiken dezelfde ID, ook bij persoonlijke tests. Behoud de exacte naam van gepubliceerde games zoals com.TanoshiMobile.Wordfitt. Na een ID-wijziging blijft de vorige APK op schijf en verdwijnt die uit Updates. De volgende geverifieerde APK met de nieuwe ID verschijnt vanzelf. Een update van een bestaande installatie vereist ook een passende ondertekening.

De Windows-gateway voert previews/updates.py bij het starten en daarna met tussenpozen van 30 seconden uit via de bestaande RemoteLive-Pythonomgeving. De lijst komt uit catalog.json, de lokale UnityAutoAndroid-registraties en de afzonderlijke Party Bobs-buildmap. Gebruik Python 3.12, de Android Studio-JBR en Android SDK Build Tools 35.0.0. Bij gewijzigde APK’s controleert de pc met apksigner en aapt de vaste testondertekening, pakketnaam en versiecode. De index in de runtime-map is privé. Zie updates.log bij fouten.

Dezelfde Tailscale-eigenaarscontrole geldt voor de lijst en APK-downloads. Alleen de geverifieerde bestanden in de index kunnen via hun hash worden opgevraagd. De app controleert grootte, SHA-256, certificaat, pakketnaam en versie opnieuw voor de installatie. Maak de spellen zelf nooit openbaar in deze repository. De publieke certificaatvingerafdruk is geen sleutel.

Optioneel voor thuis, alleen met één vertrouwde en reeds geautoriseerde fysieke telefoon via USB of draadloze ADB. Voer in de RemoteLive-map `./Enable-AdbUpdates.ps1` uit. Het apparaat-ID wordt alleen lokaal opgeslagen. De scanner gebruikt ADB uitsluitend voor dat ene aangesloten toestel en slaat actieve processen en ontbrekende pakketten over. Na wisselen van draadloos adres kan opnieuw koppelen nodig zijn. Schakel dit uit met `./Enable-AdbUpdates.ps1 -Disable`. Gebruik bij voorkeur één automatische installatieroute tegelijk.

Controleer met `python -m unittest discover` en `go test -C gateway ./...`. Test een oudere APK en de nieuwe versie op hetzelfde toestel en controleer bevestigingen, versie en behoud van appgegevens.

## Installatie op Windows

1. Kloon FlorisP/RemoteLive als C:/Floris/Unity/~RemoteLive. Zet de Unity-projecten naast `~RemoteLive`. Controleer de geïnstalleerde Unity-versies. Alleen aanwezige projecten krijgen een spelroute.
2. Gebruik Python 3.12 en Go volgens `gateway/go.mod`. Voer hier `./Setup.ps1` uit, eventueel met `-Go 'pad/naar/go.exe'`. De omgeving en gateway komen in `%LOCALAPPDATA%\RemoteLive`. Installeer bij een eerste inrichting met `./Install.ps1` en start met `Start-ScheduledTask RemoteLive`. Laat oude PrivatePlay-taken uitgeschakeld. Start nooit twee gateways op hetzelfde profiel.
3. Meld zo nodig het apparaat aan via de tijdelijke link in `%LOCALAPPDATA%\PartyBobs\BobLive\login.txt`. Houd het profiel, de link en alle sessiesleutels privé. De gateway opent geen LAN-poort.
4. Voor onderhoud aan de server maak je `%LOCALAPPDATA%\RemoteLive\stop` aan. Wacht tot de taak gestopt is, bouw bij Go-wijzigingen opnieuw en start de taak. Het serverlog staat in dezelfde map onder `private.log`.

## AI-speeltests

De gewone spelroute blijft voor de speler op de telefoon. De AI krijgt per spel een aparte Unity-kopie onder `Library/RemoteLiveAI/`, met eigen spelstatus, sessiesleutel, beeld, invoer en geluid. De AI-kopie gebruikt `RemoteLiveAI` en `AI-<route>` als Unity-bedrijf en product voor PlayerPrefs en persistentDataPath. De lokale testvoortgang blijft tussen tests bewaard. Externe accounts en door spellen zelf ingestelde absolute opslagpaden vallen buiten deze scheiding. Beide kopieën tellen mee voor de limiet van vier editors.

Voor een eigen bot start je vanuit deze map de volgende opdracht in een apart proces. Vervang crashpets door de geregistreerde route zonder slash.

```powershell
& "$env:LOCALAPPDATA/RemoteLive/env/Scripts/python.exe" -u server.py --ai crashpets
```

Wacht op de eerste uitvoerregel met de tijdelijke lokale poort. Lees alleen bij een geslaagde start de bijbehorende URL met fragment uit `Library/RemoteLiveAI/BobLive/phone-link.txt` in de spelmap. Houd deze privé. De AI-server luistert alleen op loopback. Een tweede AI-test van hetzelfde spel stopt met een fout. Gebruik nooit de gewone telefoonlink als alternatief. De projectkopie wordt bijgewerkt bij het starten van Unity. Controleer `play.log` en `private.log` in dezelfde AI-map.

Sluit de AI-client na de test. Zonder verbinding stopt de AI-server na acht seconden, of na negentig seconden als er nog geen speler was. Voor direct afsluiten maak je alleen in de eigen AI-map `phone-stop` aan. Wacht tot het proces is afgesloten. De Unity-importcache blijft op schijf. De gewone spelroute, het telefoonmenu en de normale editor blijven beschikbaar.

Voer `python -m unittest discover` uit op Windows voor gelijktijdige reserveringen, cachepaden, de limiet van vier, de RAM-drempel en het vrijgeven van een plek.

Voer hier `go test -C gateway ./...` uit voor routecontroles. De mobiele browsertest start zelf een AI-instantie per spel en sluit die na afloop. Kies expliciet de routes met bijvoorbeeld `REMOTELIVE_TEST_GAMES=wordfitt` of `REMOTELIVE_TEST_GAMES=party,brain`. Stel `REMOTELIVE_SMOKE=1` en `REMOTELIVE_TEST_PYTHON` in op het pad van Python met Playwright en lokaal geïnstalleerde Chrome. Voer `go test -C gateway -count=1 -timeout 12m -v` uit. De tijdelijke loopbackserver toont uitsluitend de gekozen AI-instantie. De eerste import kan enkele minuten duren. Controleer Tailscale apart vanaf een telefoon.

## Nieuw spel of andere startscène

Zet in de root van een nieuw Unity-project naast `~RemoteLive` een bestand `RemoteLive.json` met `{}`. Neem dat bestand mee in Git. Kies in de gedeelde Build Settings een startscène. De taak zoekt elke drie seconden naar nieuwe aanmeldingen en voegt de menukaart, lokale poort en testkopie automatisch toe. Pas de gedeelde spellenlijst of HTML hiervoor niet aan.

De standaardroute bestaat uit kleine letters en cijfers uit de mapnaam. Voor een eigen unieke route of liggend scherm kun je bijvoorbeeld `{"route":"mijn-spel","landscape":true}` gebruiken. Gebruik voor nieuwe spellen het Input System met de touch-adapter. Een optioneel batchscript kan in een verborgen map `.RemoteLive` naast de scène staan. De bestaande projecten leggen hun instellingen in hun eigen `RemoteLive.json` vast. Voorbeeld voor Nauti Gills

```json
{"route":"nauti","landscape":true}
```

Alle velden zijn optioneel. Gebruik `project` als adapter voor een eigen invoerstream. De standaard is `touch`. De kopienaam eindigt op `LivePlayer` en is standaard de route gevolgd door `LivePlayer`. Vaste poorten (18769–19999) krijgen bij het starten voorrang. Laat standaardwaarden weg. Zonder `port` kiest RemoteLive de eerste vrije poort in de lijst. De toewijzing kan bij een volgende taakstart veranderen als er projecten bijkomen of verdwijnen. Een nieuw spel wordt automatisch opgepikt. Wijzigingen en verwijderingen gelden bij de volgende taakstart.

Voor alle spellen leest RemoteLive bij iedere nieuwe Unity-start de eerste ingeschakelde scène uit `ProjectSettings/EditorBuildSettings.asset`. De actuele lijst staat buiten Git in `%LOCALAPPDATA%\RemoteLive\catalog.json`. De taak genereert dit bestand zelf. Bewerk alleen de projectbestanden.

## Controle na wijzigingen

Controleer het menu, de spelstatus, terugnavigatie, alle geregistreerde spelroutes en de scheiding van de Unity-kopieën. Test bij hervatten de invoer en het doel van 60 FPS. Behoud de Tailscale-eigenaarscontrole. Houd lokale poorten en privésleutels buiten Git. Bedien de gewone editor niet. Commit of push alleen op verzoek.
