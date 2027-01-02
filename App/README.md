# RemoteLive voor Android

[Download RemoteLive.apk](https://github.com/FlorisP/RemoteLive/releases/latest/download/RemoteLive.apk)

De Flutter-app opent het menu en de speler van je eigen [RemoteLive-server](../README.md) in Android WebView. Het spel draait op de pc. De app bevat geen spellen, pc-adres of toegangssleutel.

1. Zet Tailscale aan op de telefoon met hetzelfde persoonlijke account als de RemoteLive-server. Laat de pc aan en de Windows-taak RemoteLive draaien.
2. Open RemoteLive. De app zoekt via MagicDNS naar `remote-live` en controleert het antwoord van `/route`. Daarvoor moet Android een VPN met Tailscale-adres melden. De app slaat het eigen telefoonadres over. Als de naam niet werkt probeert hij het opgeslagen adres. Vul zo nodig het menuadres uit `%LOCALAPPDATA%\PartyBobs\BobLive\address.txt` op de pc in. De naam en het antwoord zijn geen cryptografisch identiteitsbewijs. Gebruik alleen je eigen server. De app accepteert het HTTP-adres binnen het Tailscale-bereik 100.64.0.0/10 of de HTTPS-naam onder ts.net. HTTP vertrouwt op de versleutelde Tailscale-verbinding. De server controleert de eigenaar.
3. Kies een spel. De app volgt de afmetingen van de stream, houdt het scherm aan en verbergt de systeembalken tijdens het spelen. Met Android Terug of QUIT keer je terug. Onder het menu kun je de verbinding wijzigen. Bij een onderbroken stream probeert de speler opnieuw te verbinden.

## Apps live testen

Kies **Apps**. Tik op de appnaam voor de nieuwste gepushte commit van `main`. Updates van de testversie behouden de testgegevens op de pc. Officiële releases voor je telefoon vind je onder **Updates**. De eerste compilatie duurt enkele minuten. Zie [Flutter-apps](../README.md#flutter-apps). De Android-testomgeving op je pc heeft eigen gegevens. Een live test installeert niets op je telefoon. Gebruik voor echte toesteltests de geïnstalleerde app.

## Updates

Unity-spellen van Tanoshi gebruiken com.tanoshimobile.spelnaam of de bestaande ID com.TanoshiMobile.Wordfitt. De client controleert ook het installatiecertificaat. Andere pakketnamen tellen als een aparte installatie. Een anders ondertekende Play-versie kan niet via een lokale test-APK worden bijgewerkt.

Open **Updates** onder het menu. Kies **APK delen** bij een app of spel. RemoteLive haalt de getoonde versie via Tailscale van de pc, controleert deze en opent WhatsApp. Kies daar zelf de ontvanger en bevestig het versturen. Als WhatsApp ontbreekt, opent het Android-deelmenu. Deel alleen met mensen die de APK mogen ontvangen. Het bestand staat tijdelijk in de privé-cache. Je hoeft de app niet te installeren of in te loggen op GitHub.

Vanaf de versie met zelfupdates staat **RemoteLive** ook bij **Updates → Apps**. Gebruik **Bijwerken**, **Alles bijwerken** of de bestaande schakelaar **Automatisch bijwerken**. De pc haalt de officiële release op. RemoteLive start zijn eigen installatie als laatste en stelt die tijdens het spelen uit tot een volgende controle. Android kan de app bij installatie sluiten. Open RemoteLive dan opnieuw. Voor een oudere versie zonder zelfupdates is één keer de downloadlink bovenaan nodig.

Geef Android eenmalig toestemming om via RemoteLive apps te installeren. Zet **Automatisch bijwerken** aan en sta meldingen toe voor bevestigingsverzoeken. Dit kan mobiele data gebruiken. Installeer nieuwe apps en games afzonderlijk. **Alles bijwerken** behandelt alleen oudere, al geïnstalleerde apps en games.

De app vraagt de pc via Tailscale om ondertekende appreleases en gecontroleerde Unity-testbuilds. Openen en terugkeren naar het menu versnellen de controle. In het menu controleert de app elke minuut, op de achtergrond plant Android ongeveer elke 15 minuten een taak. Energiebesparing, een gestopte app, een slapende pc en een uitgeschakelde VPN kunnen dit uitstellen. Spellen opslaan voor een update blijft verstandig. Android kan het spel bij installatie sluiten.

Bij een bevestigingsmelding tik je erop of kies je in de app opnieuw **Bijwerken**. Na annuleren probeert de app die versie alleen op verzoek opnieuw. Handhaaf Play Protect. De app weigert afwijkende ondertekeningen en downgrades. De updater controleert Unity-testondertekening of een vooraf toegestane combinatie van app-ID en releasecertificaat. De RemoteLive-app zelf blijft via GitHub Releases beschikbaar.

## Ontwikkeling

Werk vanuit `App` in FlorisP/RemoteLive. Gebruik Flutter 3.38.9 stable, JDK 21, Android SDK 36, Build Tools 35.0.0 en NDK 28.2.13676358. De app vereist Android 7.0 of hoger en een actuele Android System WebView.

~~~sh
flutter pub get --enforce-lockfile
flutter analyze --no-pub
flutter test --no-pub
BUILD_NUMBER=1 bash tool/build.sh
~~~

De lokale build is unsigned. Gebruik voor lokale ontwikkeling `flutter run` op een testtoestel. Test ook een onbereikbaar adres, starten met een opgeslagen adres, portret en landschap, geluid, aanrakingen, de terugknop en hervatten na een verborgen app.

## APK op verzoek

[RemoteLive Android](https://github.com/FlorisP/RemoteLive/actions/workflows/remotelive-android.yml) draait voor wijzigingen aan deze app of de workflow, en handmatig. Pushes en PR’s draaien analyse en tests. Alleen bij een handmatige run op main bouwt de workflow de APK en tekent tool/package.sh de APK met alias remotelive uit REMOTELIVE_KEYSTORE_BASE64 (PKCS12) en REMOTELIVE_KEYSTORE_PASSWORD. De verwachte certificaatvingerafdruk staat vast in de workflow. Houd de sleutel en het wachtwoord buiten Git.

Alleen de releasejob publiceert de gecontroleerde APK van de actuele main in de openbare repository. App-ID `nl.florisp.remotelive`, versiecode 3 plus het workflowvolgnummer. Houd de teller bij een workflowmigratie hoger dan alle eerdere versies. Server- en spelwijzigingen vereisen geen nieuwe APK.
