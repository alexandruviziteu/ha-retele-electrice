# Changelog

## [0.2.0] - 2026-12-12

### Adăugat

- Pasul **Reconfigurează** (⋮ → Reconfigurează): schimbi parola din Home Assistant oricând, de exemplu imediat după ce ai schimbat-o pe portal. E-mailul nu se poate schimba aici.
- Problemă în *Setări → Reparații* când login-ul se blochează de 3 ori la rând pe o pagină neașteptată după autentificare. Dispare singură la primul login reușit sau la descărcarea integrării.

### Corectat

- Parola expirată lăsa entitățile „Unavailable” fără notificare: când portalul cere schimbarea parolei, integrarea pornește acum reautentificarea imediat, la primul ciclu, fără alte login-uri cu parola veche. Integrarea nu schimbă niciodată parola și nu trimite nimic pe pagina de schimbare.
- Reautentificarea, configurarea și reconfigurarea afișează „Portalul cere schimbarea parolei” în loc de „E-mail sau parolă incorecte” când e cazul.

## [0.1.5] - 2026-12-08

### Corectat

- Fusul orar al portalului (`Europe/Bucharest`) se încarcă o singură dată, la importul modulului, nu la fiecare citire. Astfel nu se mai citește de pe disc pe event loop-ul Home Assistant (cerință din review-ul HACS).

## [0.1.4] - 2026-11-30

### Modificat

- Cardul „Device info” din Home Assistant arată acum „Rețele Electrice România by Alexandru Viziteu” (model „Rețele Electrice România”, producător „Alexandru Viziteu”), adică numele complet al integrării. Un dispozitiv existent își actualizează valorile la reload; numele, identificatorii și ID-urile entităților rămân neschimbate.

## [0.1.3] - 2026-11-30

### Modificat

- Cardul „Device info” din Home Assistant arată acum „Rețele Electrice by Alexandru Viziteu” (model „Rețele Electrice”, producător „Alexandru Viziteu”). Un dispozitiv existent își actualizează valorile la reload; numele, identificatorii și ID-urile entităților rămân neschimbate.

## [0.1.2] - 2026-11-30

### Modificat

- Intervalul minim de actualizare este acum 60 de minute (implicit rămâne 60, maxim 1440). O valoare salvată mai mică se folosește ca 60, fără a modifica intrarea.
- Senzorii „Serie contor” și „Adresă loc de consum” sunt dezactivați implicit; se pot activa din Entități. Se aplică instalărilor noi, cele existente își păstrează starea.
- Numele dispozitivului conține doar ultimele 4 caractere ale codului locului de consum. Un dispozitiv existent își schimbă numele, iar ID-urile entităților rămân neschimbate; cine le vrea mai scurte le poate redenumi manual.

### Adăugat

- Fiecare login nou în portal apare în jurnal la nivel INFO, cu durata sesiunii anterioare în minute. Nu conține date personale.

## [0.1.1] - 2026-11-30

### Corectat

- Sesiune expirată fără semnal: când portalul răspundea cu o listă goală de locuri de consum, entitățile rămâneau „Unavailable” până la reconectarea manuală. Acum integrarea reia singură autentificarea, o dată pe ciclu de actualizare.

## [0.1.0] - 2026-11-30

### Cerințe
- Necesită Home Assistant **2026.3** sau mai nou (iconița integrării e încărcată din folderul local `brand/`, suportat de la 2026.3).

### Adăugat

- Prima versiune: autentificare în contul Rețele Electrice, selectarea locurilor de consum (POD), index instant, index citit, consum de la ultima citire, cost estimat și detalii despre locul de consum.
- Senzori de diagnostic pentru tip contor, serie contor și adresa locului de consum; indexurile se afișează fără zecimale, consumul cu o zecimală; iconiță (`brand/`).
- Citirea de referință implicită este acum „Orice tip” (cea mai nouă citire, ca în portal); „Doar citirea reală” rămâne la alegere în Configurare.
- Senzor nou „Ultima transmisie a contorului” (data și ora transmisiei, din portal).
