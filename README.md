# Rețele Electrice România pentru Home Assistant

Integrare custom (neoficială) pentru contul de pe `contulmeu.reteleelectrice.ro`. Citește indexul contorului inteligent și calculează consumul de la ultima citire de referință.

> **Neoficială.** Proiect independent, fără legătură cu Rețele Electrice România. Portalul nu are API public; integrarea folosește aceleași pagini ca browserul și poate înceta să funcționeze dacă portalul se schimbă. Doar **citește** informații: nu modifică nimic în cont.

![Senzorii integrării în Home Assistant](https://raw.githubusercontent.com/alexandruviziteu/ha-retele-electrice/main/docs/senzori.png)

## Ce primești

Pentru fiecare loc de consum (POD) cu contor inteligent, un device „Rețele Electrice <ultimele 4 caractere ale POD>” cu senzorii:

- **Index instant** (kWh): indexul 1.8.0 de la ultima transmisie a contorului. Atribute: `last_updated`, `reading_date`.
- **Ultima transmisie a contorului** (dată și oră): momentul transmis de contor, nu momentul interogării portalului.
- **Index citit** (kWh): citirea de referință aleasă în Configurare, din „Istoric index”. Cu setarea implicită poate fi și o citire automată, nu doar cea oficială lunară. Atribute: `reading_date`, `reading_type`.
- **Consum de la ultima citire** (kWh): index instant − index citit.
- **Cost estimat** (RON): consum × prețul introdus în opțiuni. Este o estimare, nu o factură: nu include tarife reglementate, abonamente sau regularizări.
- **Detalii loc de consum**, **Tip contor**, **Serie contor** și **Adresă loc de consum** (diagnostic).

Nu se expun CNP-ul, titularul, e-mailul sau telefonul. Seria contorului și adresa locului de consum sunt senzori de diagnostic dezactivați implicit; activează-i din Entități dacă ai nevoie (la instalările noi; cele existente își păstrează starea). Nu intră niciodată în loguri.

## Instalare

Necesită Home Assistant **2026.3** sau mai nou.

**Home Assistant 2026.11 sau mai nou (Marketplace)**

Din 2026.11, HACS este integrat în Home Assistant sub numele *Marketplace*. Nu mai instala HACS separat.
1. *Setări → Marketplace* → **Add from link** (dreapta sus).
2. Introdu `https://github.com/alexandruviziteu/ha-retele-electrice`. Pentru repository-uri personalizate Marketplace cere conectarea unui cont GitHub; urmează pașii afișați.
3. Descarcă „Rețele Electrice România” și repornește Home Assistant.

**Home Assistant 2026.3 – 2026.10 (HACS)**
1. HACS → ⋮ → *Custom repositories* → adaugă `https://github.com/alexandruviziteu/ha-retele-electrice`, categoria *Integration*.
2. Instalează „Rețele Electrice România” și repornește Home Assistant.

**Manual:** copiază `custom_components/retele_electrice_ro` în `config/custom_components/` și repornește.

## Configurare

*Setări → Dispozitive și servicii → Adaugă integrare → Rețele Electrice România*. Ai nevoie de e-mailul și parola contului de pe `contulmeu.reteleelectrice.ro`, apoi alegi locurile de consum (POD) de urmărit. Parola se păstrează doar în config entry-ul Home Assistant.

După instalare, setările se schimbă din *Setări → Dispozitive și servicii → Rețele Electrice România → **Configurare***. La salvare integrarea se reîncarcă singură.

| Setare | Implicit | Ce face |
|---|---|---|
| **Interval de actualizare** | 60 min (minim 60, maxim 1440) | Cât de des se cere indexul instant. Istoricul citirilor se cere la cel mult 6 ore, indiferent de acest interval. |
| **Citirea de referință** | Cea mai nouă citire, orice tip | Față de ce citire se calculează „Consum de la ultima citire”. Vezi mai jos. |
| **Preț pe kWh** (RON, TVA inclus) | gol | Dacă îl completezi, apare „Cost estimat” = consum × preț. Fără preț, costul rămâne necunoscut. Se șterge golind câmpul. |

### Citirea de referință: ce alegi

„Consum de la ultima citire” este **indexul instant minus indexul citirii de referință**, deci rezultatul depinde de alegere:

- **Cea mai nouă citire, orice tip** (implicit): cea mai nouă citire din istoric, inclusiv cele automate. Se potrivește cu „ultimul index” afișat de portal; consumul pornește de la acea dată.
- **Doar citirea reală (lunară)**: ultima citire reală, cea de facturare. Consumul crește tot ciclul de facturare și se potrivește cu factura; alege-o dacă vrei costul estimat pentru perioada facturată.

Exemplu, cu indexul instant 8765,1 kWh, ultima citire automată 8736,0 kWh și ultima citire reală 8582,0 kWh:

| Referință | Consum de la ultima citire |
|---|---|
| Orice tip | 29,1 kWh |
| Doar citirea reală | 183,1 kWh |

Dacă nu există nicio citire potrivită în ultimele 90 de zile, „Index citit” și valorile derivate (consum, cost) sunt necunoscute; nu se alege o altă citire în loc.

### Când portalul cere schimbarea parolei

Portalul cere periodic (cam o dată la câteva luni) schimbarea parolei. Integrarea nu schimbă niciodată parola în locul tău și nu trimite nimic pe pagina de schimbare. Pașii:

1. Intră pe `contulmeu.reteleelectrice.ro` și schimbă parola acolo.
2. În Home Assistant apare notificarea **Reautentificare** pentru integrare: introdu parola nouă. Dacă vrei să nu aștepți notificarea, deschide *Setări → Dispozitive și servicii → Rețele Electrice România → ⋮ → **Reconfigurează*** și introdu parola nouă.

Dacă login-ul se blochează de mai multe ori la rând pe o pagină pe care integrarea nu o recunoaște, apare și o problemă în *Setări → Reparații*. Cel mai des cauza e tot parola de schimbat; după ce merge din nou login-ul, problema dispare singură.

## Date personale și CNP

Portalul cere codul fiscal (CNP) al titularului în apelurile pentru citiri. Integrarea îl primește de la portal, îl folosește doar pentru acele apeluri și nu îl salvează, nu îl loghează și nu îl expune. Parola se păstrează doar în config entry-ul Home Assistant.

## Dispozitive și servicii suportate

- Portalul **Rețele Electrice România** (`contulmeu.reteleelectrice.ro`), prin contul tău cu e-mail și parolă.
- Locurile de consum (POD) cu contor inteligent, alese la configurare. Fiecare POD devine un dispozitiv separat.
- Doar citire: integrarea nu are acțiuni (servicii) și nu modifică nimic în cont.

## Limitări cunoscute

- Indexul instant se actualizează cât de des trimite contorul; cadența nu este garantată.
- Istoricul citirilor se reîmprospătează la cel mult 6 ore. Fără nicio citire în ultimele 90 de zile, „Index citit” și valorile derivate sunt necunoscute.
- Dacă citirea de referință e mai nouă decât indexul instant, consumul este necunoscut (nu se forțează la 0).
- „Index instant” are `state_class: total`. La înlocuirea contorului indexul poate scădea; statisticile pot arăta un salt negativ.
- Fără putere, tensiune sau curent instantaneu în această versiune.
- Portalul nu are API public: integrarea poate înceta să funcționeze dacă acesta se schimbă.

## Depanare

Activează logurile de debug în `configuration.yaml`, repornește și reproduce problema:

```yaml
logger:
  default: warning
  logs:
    custom_components.retele_electrice_ro: debug
```

Logurile nu conțin parola, CNP-ul sau token-urile de sesiune. Când raportezi o problemă, atașează doar liniile relevante și șterge orice dată personală (POD, serie contor, adresă, e-mail).

## Dezinstalare

1. *Setări → Dispozitive și servicii → Rețele Electrice România* → ⋮ → **Șterge**. Se elimină intrarea de configurare (inclusiv parola salvată în ea), dispozitivele și entitățile.
2. Dacă ai instalat prin Marketplace sau HACS: deschide integrarea în *Marketplace* (respectiv în HACS) → ⋮ → *Remove*. Instalat manual: șterge folderul `config/custom_components/retele_electrice_ro`.
3. Repornește Home Assistant. Integrarea nu creează fișiere sau date în afara configurației HA.

## Dezvoltare și licență

Cod sub licență [MIT](LICENSE). Contribuțiile și raportările de probleme sunt binevenite.

Iconița din `brand/` este un desen generic (cadran cu fulger), generat cu Claude (Anthropic) la cererea autorului și distribuit sub aceeași licență MIT. Nu folosește elemente grafice oficiale.

---

## English

Unofficial Home Assistant integration for the Romanian **Rețele Electrice România** customer portal (`contulmeu.reteleelectrice.ro`). It reads your account (email + password login) and exposes, per metering point (POD) with a smart meter, the instant meter index, the time of the meter's last transmission, the reference reading, consumption since that reading and an optional cost estimate, plus meter type, serial number and address as diagnostic sensors. Read-only; the portal has no public API, so it may break without notice. Install via the built-in Marketplace (Home Assistant 2026.11+: Settings → Marketplace → Add from link), via HACS (custom repository) on older versions, or by copying `custom_components/retele_electrice_ro`. Not affiliated with Rețele Electrice România. MIT licensed.
