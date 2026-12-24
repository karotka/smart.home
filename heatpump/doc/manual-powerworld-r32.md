# Power World R32 Full Inverter — manuál (pracovní přepis)

Zdroj: `POWER-WORLD-R32-FULL-INVERTER-Heat-Pump-Manualwith-AC-pump.pdf`,
60 stran, staženo z <https://pwhp.eu/wp-content/uploads/2024/03/>, dodal
majitel 2026-12-24. PDF se do repa nedává (5,5 MB, cizí dokument) — tohle
je výtah toho, co se dotýká našeho kódu.

Manuál je psaný pro celou řadu PW030–PW060 a na pár místech si odporuje
(tlakoměry u statusu 17/18 mluví o **R410**, jednotka je R32). Rozhoduje
štítek zařízení.

## Který model je náš

Pravděpodobně **PW030-DKZLRS-A**, 230 V / 1f:

| | PW030 | PW040 |
|---|---|---|
| topný výkon | 1,57–8,40 kW | 4,40–13,00 kW |
| topný příkon | **0,52–2,07 kW** | 1,10–3,22 kW |
| COP | 3,02–4,06 | 4,0–4,04 |
| R32 | 1,3 kg | 1,6 kg |
| rozměr | 970×475×820 | 1100×475×970 |

Naměřený příkon sedí na PW030 a na PW040 ne: v prosinci jede jednotka
0,7–1,7 kW s maximem 1751 W, což je u PW040 **pod jeho minimem** 1,10 kW
jen občas a nikdy by nedosáhlo 3,22 kW. Standby 40–165 W a špička 1,75 kW
proti rozsahu 0,52–2,07 kW je shoda na obou koncích. ⚠ Potvrdit ze štítku,
tohle je odvozeno z dat.

Provozní rozsah venkovní teploty **−30 až 43 °C**, maximální teplota vody
60 °C, hlučnost ≤53 dB(A) při A7/W35.

## Stavové parametry vs. naše DPS

Manuál (str. 29) jich vypisuje 23. **Jednotka jich po Tuyi dává 17** —
ověřeno čtením `status()` 2026-12-24, jednotka vrací přesně `1, 2, 5, 6,
15, 101–109, 111–117`.

| manuál | popis | naše DPS |
|---|---|---|
| 01 | teplota vody na vstupu | 101 |
| 02 | teplota vody na výstupu | 102 |
| 03 | venkovní teplota | 103 |
| 04 | teplota výtlaku | 104 |
| 05 | teplota sání | 105 |
| 06 | teplota lamel výparníku | 106 |
| 07 | vstup ekonomizéru | — |
| 08 | výstup ekonomizéru | — |
| 09 | teplota chladicí lamely | 107 |
| 10 | teplota nádrže | 108 |
| 11 | otevření hlavního EEV | 109 |
| 12 | otevření pomocného EEV | 111 |
| 13 | proud kompresoru | 112 |
| 14 | teplota chladiče | 113 |
| 15 | napětí DC sběrnice | 114 |
| 16 | skutečná frekvence kompresoru | 115 |
| 17 | nízkotlaký manometr | — |
| 18 | vysokotlaký manometr | — |
| 19 | otáčky DC ventilátoru 1 | 116 |
| 20 | otáčky DC ventilátoru 2 | 117 |
| 21 | nízký tlak přepočtený na teplotu | — |
| 22 | vysoký tlak přepočtený na teplotu | — |
| 23 | otáčky DC čerpadla | — |

Dvě věci, které z toho plynou:

- **Naše mapování v `hp_monitor.py` je správné, neposunuté.** Pořadí v
  manuálu a číslování DPS se rozcházejí (manuál má navíc ekonomizér a
  tlaky), takže se nabízí, že je celé od 107 výš posunuté o dvě. Není:
  DPS 114 čte **322 V**, což může být jen napětí DC sběrnice. Kdyby byl
  posun, byla by tam teplota.
- **Mezera na DPS 110 je v zařízení, ne u nás.** Jednotka ji nevrací.
- Ekonomizér, oba tlaky a otáčky oběhového čerpadla jsou **jen na drátovém
  ovladači**, po Tuyi se k nim nedostaneme. Otáčky čerpadla by se hodily
  (viz F04/F06/F08 níž), ale nejdou.

## ❗ DPS 15 je chybový registr a nikam ho nezapisujeme

Jednotka vrací **`15: 0`** a v žádném z našich mapování (`mapping`,
`mapping1`) není. Podle struktury manuálu je to chybový/poruchový registr —
to, co ovladač ukazuje jako `Er xx`. Nula = bez poruchy, což odpovídá
tomu, že teď jednotka jede.

**Takže systém dnes poruchy čerpadla nevidí vůbec.** Když jednotka spadne
na `Er 03` (průtok), `Er 05/06` (tlaky) nebo `Er 20` (měnič), v InfluxDB
to nepoznáme — vidíme jen, že se zastavil kompresor. To je přesně ta díra,
kterou jsme hledali v prosinci u výpadku registrů (`CLAUDE.md`, sekce
`heatpump/`): kdyby se DPS 15 zapisovalo, bylo by vidět, jestli šlo o
poruchu nebo jen o němé čtení.

⚠ Hodnota 0 je zatím jediná pozorovaná, takže že je to opravdu chybový kód
a jakou má škálu, je **domněnka podložená strukturou, ne měřením**. Ověří
se první poruchou, nebo porovnáním s hláškou na ovladači.

## Chybové kódy

| kód | význam |
|---|---|
| Er 03 | závada průtoku vody |
| Er 04 | zimní protimrazová ochrana |
| Er 05 | vysoký tlak |
| Er 06 | nízký tlak |
| Er 09 | komunikační chyba |
| Er 10 | komunikace s frekvenčním měničem (vnější deska ↔ driver) |
| Er 12 | ochrana proti vysoké teplotě výtlaku |
| Er 14 | čidlo nádrže |
| Er 15 | čidlo vstupní vody |
| Er 16 | čidlo lamel výparníku |
| Er 18 | čidlo výtlaku |
| Er 20 | porucha frekvenčního měniče (podrobnosti níž) |
| Er 21 | čidlo venkovní teploty |
| Er 23 | podchlazení výstupní vody při chlazení |
| Er 26 | čidlo chladiče |
| Er 27 | čidlo výstupní vody |
| Er 29 | čidlo sání |
| Er 32 | ochrana proti vysoké teplotě výstupní vody při topení |
| Er 33 | příliš vysoká teplota lamel |
| Er 34 | přehřátý frekvenční měnič |
| Er 42 | čidlo chladicí lamely |
| Er 62 / 63 | čidlo vstupu / výstupu ekonomizéru |
| Er 64 / 66 | DC ventilátor 1 / 2 |
| Er 67 / 68 | nízkotlaký / vysokotlaký spínač |
| Er 69 / 70 | ochrana proti příliš nízkému / vysokému tlaku |

**`Er 20` se dál rozpadá na bitové pole a kódy se sčítají** — stejná logika
jako `QPIWS` u měničů. První třída 1–128 má přednost, druhá 257–384 se
ukáže, jen když žádná z první není. Dvě chyby najednou = součet (16 + 32
se zobrazí jako 48).

| bit | význam |
|---|---|
| 1 | nadproud IPM |
| 2 | ztráta synchronizace kompresoru |
| 8 | chybí fáze na výstupu ke kompresoru |
| 16 | podpětí DC sběrnice |
| 32 | přepětí DC sběrnice |
| 64 | přehřátý chladič (ventilátor / ucpaný vzduchovod) |
| 128 | chyba čidla chladiče |
| 257 | měnič nedostává povely od hlavní desky |
| 258 / 260 / 264 | chybí vstupní fáze / nadproud / podpětí |
| 272 | vysoký tlak kompresoru (rezervováno) |
| 288 | přehřáté IPM |
| 320 | špičkový proud kompresoru |
| 384 | přehřátý PFC modul |

## Systémové parametry (P01–P27, F01–F08)

Ovladač → SETTING → SYSTEM PARAMETERS. Tohle jsou **tovární výchozí
hodnoty z manuálu**, ne odečet z naší jednotky — co je nastavené u nás,
se musí přečíst z ovladače nebo dekódovat z `parameter_group_*` přes
`heatpump/dump_params.py`.

| kód | význam | rozsah | výchozí |
|---|---|---|---|
| P01 | rozdíl vratné vody a cílové teploty (chlazení) | 2–18 °C | **2 °C** |
| P02 | rozdíl vratné vody a cílové teploty (TUV) | 2–18 °C | 5 °C |
| P03 | cílová teplota TUV | 28–60 °C | 50 °C |
| P04 | cílová teplota chlazení | 7–30 °C | 12 °C |
| P05 | cílová teplota topení | 15–50 °C | 35 °C |
| P06 / P07 | ochrana vysokým výtlakem / návrat | 50–125 °C | 120 / 95 °C |
| P08 | kompenzace teploty vody | −5–15 °C | |
| P09 | frekvence při odmrazování | 30–120 Hz | 60 Hz |
| P10 | perioda odmrazování | 20–90 min | 45 min |
| P11 | teplota vstupu do odmrazování | −15–−1 °C | −3 °C |
| P12 | doba odmrazování | 5–20 min | 10 min |
| P13 | teplota ukončení odmrazování | 1–40 °C | 20 °C |
| P14 / P15 | rozdíl venkovní teploty a lamel 1 / 2 | 0–15 °C | 5 / 5 °C |
| P16 | venkovní teplota pro odmrazování | 0–20 °C | 17 °C |
| P17 | perioda termické dezinfekce | 0–30 dní (0 = vyp) | 7 |
| P18–P21 | start / doba / teplota / cíl dezinfekce | | 23 h / 30 min / 70 °C / 53 °C |
| P22 | **automatická korekce cíle topení (ekviterma)** | 0 / 1 | **0 = vypnuto** |
| P23 | bod kompenzace (venkovní teplota) | 0–40 | 20 |
| P24 | koeficient kompenzace (1 = 0,1) | 1–30 | 1 |
| P25 | chování frekvence po dosažení teploty | 0 snižovat / 1 nesnižovat | 0 |
| P26 | **venkovní teplota pro povolení elektrokotle v potrubí** | −20–20 °C | **0 °C** |
| P27 | zpoždění elektrokotle v nádrži | 0–60 min | 30 min |
| F01 | funkce čerpadla | 1 topení / 2 +chlazení / 3 +TUV / 4 vše | 4 |
| F02 | **oběhové čerpadlo po dosažení cíle** | 0 přerušovaně / **1 trvale** / 2 stop | **1** |
| F03 | cyklus čerpadla po dosažení cíle | 1–120 min | 30 (OFF 30 / ON 3) |
| F04 | režim DC oběhového čerpadla | 0 nestartovat / 1 auto / 2 ručně | 1 |
| F06 | ruční otáčky DC čerpadla | 10–100 % | 50 |
| F08 | minimální otáčky DC čerpadla | 10–100 % | 40 |

### P01 je ten „vlastní termostat na vratné vodě“

V `CLAUDE.md` je popsané, že čerpadlo nespíná manifold a jede na vlastní
termostat vratné vody. **Je to P01 a má hysterezi 2 °C.** Elektrokotel
topení startuje při `vstupní voda ≤ P05 − P01`, takže to je ten práh.

### Tovární ekviterma (P22–P24) neumí naši křivku

Vzorec z manuálu (str. 32):

```
Pset = 20 + (P24/10) * (P23 − venkovní teplota)      rozsah 20–60 °C
```

Naše křivka v `checker.py` je `cíl = 30 − 0,22·Ta`, clamp 27–34 °C.
Tovární to **nedokáže napodobit**:

- sklon jde po 0,1 (P24 je celé číslo), takže 0,22 nejde — nejblíž 0,2;
- posun se dělá přes P23, který končí na 40, takže maximální konstanta je
  `20 + 0,2·40 = 28 °C` — naše je 30;
- clamp je napevno 20–60 °C, náš je 27–34.

Nejbližší tovární křivka je tedy `28 − 0,2·Ta` proti naší `30 − 0,22·Ta`,
což je při −5 °C 29 vs. 31,1 °C. **Takže softwarová křivka v `checkerd`
má smysl a nejde ji nahradit nastavením čerpadla** — a P22 má zůstat na 0,
jinak si ekvitermu řídí dvě místa proti sobě. ⚠ Ověřit, že P22 je
opravdu 0; kdyby bylo 1, naše zápisy do PG1[4] si jednotka sama přepisuje.

### F02 vysvětluje doběh čerpadla

Měřili jsme ~45 min doběhu po zavření všech okruhů. **Výchozí F02 = 1
znamená „oběhové čerpadlo běží trvale“**, tedy i po dosažení cílové
teploty. Pokud je u nás výchozí, je to nastavitelné: F02 = 0 s F03
dělá OFF 30 min / ON 3 min, F02 = 2 čerpadlo po dosažení teploty zastaví.

⚠ Neměnit bez rozmyslu — trvalý oběh drží čidlo vratné vody v kontaktu se
soustavou a udržuje protimrazovou ochranu. Ale stojí to příkon čerpadla
24 h denně a je to kandidát na změření, co ten doběh vlastně stojí.

### ❗ P26: elektrokotel pod nulou

Elektrokotel v potrubí se povolí, když jsou **současně** splněny:
topný režim, venkovní teplota **< P26 (výchozí 0 °C)** nebo porucha
venkovního čidla, poptávka po teple (`vstupní voda ≤ P05 − P01`) a běžící
čerpadlo. Vypne nad `P26 + 1`.

Jestli je u nás elektrokotel vůbec zapojený, se z dat nepozná — ale pokud
ano a P26 je na výchozí nule, je to **přímý kandidát na prosincové
špičky spotřeby**, protože venkovní teplota se tenhle měsíc drží kolem
nuly a čidlo čerpadla navíc čte v klidu o 1,4 K vysoko. Stojí za to
zkontrolovat na ovladači.

## Co z toho plyne pro kód

1. **Zapisovat DPS 15** do `hp.hp` v `hp_monitor.py` (nejlépe jen na změnu,
   ne každých 5 s) a dekódovat podle tabulky výš. Dnes jsme na poruchy
   čerpadla slepí.
2. **Přečíst skutečné P22, P26 a F02** z ovladače nebo přes
   `dump_params.py` a dopsat je sem. Výchozí hodnoty z manuálu nejsou
   odečet.
3. Ekonomizér, tlaky a otáčky čerpadla po Tuyi nejsou — kdo je bude chtít,
   musí na drátový ovladač.
