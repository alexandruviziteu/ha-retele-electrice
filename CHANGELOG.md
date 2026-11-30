# Changelog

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
