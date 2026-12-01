# Fakturační elektroměr — odečty VT/NT

Ruční odečty hlavního elektroměru, **2019-08-21 až 2026-12-01**, 73 záznamů.
Přeneseno 1. 12. 2026 z `~/Notebooks/Spotreba` na .224, kde to leželo
**necommitnuté od prosince 2024** — tamní repo `karotka/Notebooks` má poslední
commit 2024-12-15, ale `data.csv` se ručně dopisoval do května 2026.

## Co v tom je

| soubor | |
|---|---|
| `data.csv` | odečty. Název zachován, aby notebook fungoval beze změny |
| `Spotreba.ipynb` | původní notebook, **bez výstupů** (4,8 MB → 3,9 kB) |
| `to_influx.py` | nasype odečty do InfluxDB, aby na ně dosáhl panel |

⚠ **Sloupce jsou STAVY počítadla, ne spotřeba.** Spotřeba za období je rozdíl
dvou po sobě jdoucích řádků. Notebook to dělá sám; kdo sáhne po CSV přímo, ať
na to nezapomene.

⚠ **Datumy odečtů jsou nepravidelné** — od denních v prosinci 2024 po
osmiměsíční mezery v roce 2020. Měsíční agregace v notebooku proto přiřadí
celý rozdíl do měsíce pozdějšího odečtu. U hrubých řad to nevadí, u jemných
ano; roční čísla níž jsou proto dopočtená lineární interpolací stavu
k 31. 12., ne tímhle groupby.

VT = vysoký tarif, NT = nízký tarif. NT je akumulační sazba, pod kterou jede
tepelné čerpadlo — proto je jeho podíl od roku 2021 přes 80 %.

## Co data říkají

Roční odběr **ze sítě** (interpolováno k 31. 12.):

| rok | VT | NT | celkem | podíl NT |
|---|---|---|---|---|
| 2020 | 2 544 | 190 | **2 734** | 7 % |
| 2021 | 80 | 3 668 | **3 748** | 98 % |
| 2022 | 750 | 6 110 | **6 860** | 89 % |
| 2023 | 448 | 4 182 | **4 630** | 90 % |
| 2024 | 436 | 2 410 | **2 846** | 85 % |
| 2025 | 658 | 3 040 | **3 698** | 82 % |
| 2026 do 1. 12. | 534 | 2 586 | **3 120** | 83 % |

Tři věci, které z toho jdou přečíst:

- **NT se rozjíždí v prosinci 2020** (0 → 190 kWh), tedy když naskočilo
  tepelné čerpadlo. Do té doby je celý odběr ve VT.
- **Vrchol 2022 (6 860 kWh) a pak propad na 2 846 v roce 2024** — to je
  fotovoltaika. Odběr ze sítě spadl o 58 % proti vrcholu.
- **2025 je zase o 30 % výš než 2024.** Samo o sobě to nic neříká, může to
  být počasí; ale je to stejným směrem jako nárůst spotřeby čerpadla, který
  popisuje `HEATING_OPTIMIZATION.md`.

Rozsah mezi létem a topnou sezónou je u tohoto domu bezmála stonásobný:

| období | dní | VT | NT | celkem | na den |
|---|---|---|---|---|---|
| 7. 5. → 1. 8. 2026 | 86 | 9 | 29 | **38** | 0,4 kWh |
| 1. 8. → 2. 11. 2026 | 93 | 48 | 240 | **288** | 3,1 kWh |
| 2. 11. → 1. 12. 2026 | 29 | 132 | 809 | **941** | 32,4 kWh |

⚠ **Tyhle řádky jsou intervaly, ne měsíce.** Prostřední končí 1. 8., poslední
2. 11. — takže v něm jsou i 1. a 2. listopadu, a to je při 22 kWh/den asi
45 kWh z těch 288. Rozdělení po měsících je v `web/energy_monthly.py`; dává
srpen ~14, září ~13, říjen ~216 kWh. Srpen a září se 1090 a 957 kWh výroby
opravdu ze sítě skoro nebraly.

## Listopad 2026 rozpadlý po dnech

Z `invertor.invertor_daily` (**`GROUP BY devNumber`**, jinak dostaneš jen
jeden střídač) a z `hp.power`, za 2. 11. – 30. 11. 2026:

| | kWh |
|---|---|
| odběr ze sítě podle střídače | 766 |
| výroba FVE | 565 |
| na výstupu střídače (spotřeba domu) | 1 247 |
| z toho tepelné čerpadlo | **581** |

Čerpadlo je tedy **47 % spotřeby domu** a asi tři čtvrtiny toho, co projde
sítí. Pro srovnání loni: listopad 2025 vzal 394 kWh TC při průměrných 3,2 °C
venku, letos 580 kWh při 2,7 °C. Půl stupně nevysvětlí +47 % — vysvětluje to
krb, který loni odtápěl 44 % hodin a letos 25 % (detail v
`HEATING_OPTIMIZATION.md`).

## Střídač čte systematicky nízko, a není to závada

`gridPowerIn` z měničů **není měřidlo** — je to energetická bilance zavřená
z druhé strany (`load + do baterie − FVE`, viz `invertor/aggregate.py`).
Porovnané proti tomuhle měřidlu na 25 měsících, kde odečty padají na konce
měsíců, čte **o 9–26 % nízko**, medián asi −15 %:

| měsíc | měřidlo | gridPowerIn | |
|---|---|---|---|
| 1/2024 | 762 | 671 | −12 % |
| 11/2024 | 581 | 502 | −14 % |
| 1/2025 | 759 | 669 | −12 % |
| 11/2025 | 705 | 641 | −9 % |
| 1/2026 | 1034 | 893 | −14 % |
| 10/2026 | 216 | 183 | −15 % |
| 11/2026 | 952 | 783 | −18 % |

Ty tři velké termy se měří různými přístroji a ztráty zůstanou v jejich
rozdílu — proto ten podstřel. V přechodových měsících je to ještě horší
(3/2024 +41 %, 4/2024 −89 %), protože při velké výrobě je odběr ze sítě
malý zbytek dvou velkých čísel.

⚠ **Takže se tím nedá nic cross-checkovat.** Dřív tu stálo, že listopad 2026
ukázal rozdíl ~150 kWh proti měřidlu a že to časově sedí na nabíjení auta,
zatímco v říjnu si měřidla odpovídala. **Obojí bylo špatně.** Říjnová
„shoda" vznikla srovnáním `gridPowerIn` za jeden měsíc proti měřidlu za
interval srpen–listopad; a listopadových −18 % je přesně ta obvyklá
odchylka, ne nález. **Nic neukazuje na to, že by část odběru šla mimo
střídač.** Spotřeba auta je vidět ve vlastní zátěži střídače — 27.–30. 11.
2026 skočila nad čerpadlo o +36 / +55 / +39 / +25 kWh/den — čili auto se
nabíjí přes střídač. Vlastní měřič na auto (T3 v `HEATING_OPTIMIZATION.md`)
má pořád smysl, ale kvůli rozdělení spotřeby, ne kvůli téhle domněnce.

⚠ **2026 ještě není hotový rok.** Do 1. 12. je na 3 120 kWh; prosinec 2025
sám vzal 870 kWh (32,2 kWh/den, téměř identicky jako letošní listopad), takže
rok skončí kolem 4 000 kWh — o desetinu výš než 2025.

## ❓ Nesrovnalost v datech, leden–únor 2026

**Stav NT mezi 31. 1. a 28. 2. 2026 klesá o 43 kWh**, což u kumulativního
počítadla nejde. Jeden z těch dvou řádků je špatně opsaný:

```
2025-12-31   NT 19600
2026-01-31   NT 20443    (+843)
2026-02-28   NT 20400    ( -43)   <-- nemožné
2026-03-31   NT 21077    (+677)
```

**Rozsouzeno 1. 12. 2026: podezřelý je ten únorový řádek.** Součet ledna až
března z měřidla je 1814 kWh a na rekonstrukci z měničů sedí (1034 + 655 +
81 = 1770, při obvyklém podstřelu −15 %). Nesedí jen **rozdělení**: březen
by podle měřidla vzal 754 kWh, ale měničová bilance mu dává 70 kWh — a to
při 1103 kWh výroby FVE a 980 kWh spotřeby domu. Březen s takovou výrobou
nemůže vzít ze sítě 754 kWh; duben vzal 36. Leden naopak sedí na −14 %
přesně jako každý jiný leden.

To ukazuje na **28. 2. 2026, NT 20400**. Pokud by tam mělo být ~21040,
vyjde únor na ~597 kWh NT a březen na ~37 — a obojí sedí. Prohozené
`10`/`04` je přesně ten typ chyby, co se stane při přepisu.

⚠ **Neopraveno a opravovat se nebude odhadem.** Certifikované měřidlo je
pravda a tohle je odvozený argument, ne odečet — na vyúčtování se podívat
stojí za to.

Ale **nemusí se opravit, aby se dalo použít.** Ten špatný odečet leží
*uvnitř* úseku 31. 1. → 31. 3., takže se v rozdílu odečte sám od sebe: úsek
je VT +146, NT +634 = **780 kWh** bez ohledu na to, jak je ten řádek špatně
opsaný. A 780 kWh na únor s březnem je rozumné číslo. Takže od 1. 12. 2026
to `_spans()` v `energy_monthly.py` dělá přesně tohle: podezřelý odečet
vynechá, oba intervaly slije v jeden a rozpočítá ho po dnech podle tvaru
z InfluxDB jako každý jiný dlouhý interval. Vyjde únor ~690 a březen ~90 kWh
místo nesmyslných 26 a 754.

Oba měsíce zůstávají značené `susp` (na panelu červeně, v legendě „součet
přes vynechaný odečet“) — **součet je exaktní, ale hranice mezi nimi je
odhadnutá ze střídače**, ne odečtená.

Že je špatně ten **únorový** řádek, a ne lednový, je rozhodnutelné: kdyby
byl vadný leden, březen zůstane na 754 kWh — a to při 1103 kWh z FVE nejde.
Jen vadný únor vysvětlí oba měsíce zároveň. Proto se vynechává ten pozdější
odečet z klesajícího kroku, což je i doslovné čtení toho „počítadlo nemohlo
jít dolů“.

**Roční součty to neovlivňuje** — ty závisí jen na krajních odečtech, a
chyba je uvnitř úseku. Nespolehlivé je jen rozdělení mezi leden a únor 2026.

⚠ Řádky jsou ponechány tak, jak byly opsané. Naměřená data se neopravují
odhadem.

## Proč je to užitečné vedle InfluxDB

Je to **jediná nezávislá a fakturačně platná** míra odběru ze sítě, a sahá
o čtyři roky dál než cokoli v InfluxDB. `gridPowerIn` ze střídačů existuje až
od října 2026 a `invertor_actual` má retenci jeden den.

Odečty se dopisují ručně nahoru (soubor je řazený od nejnovějšího).
Při každém přidání stojí za to zkontrolovat, že stavy směrem do minulosti
neklesají — na tom se chytila ta nesrovnalost výš. `to_influx.py` to
kontroluje při každém běhu a vypíše to.

## Jak se to dostane na panel

`data.csv` je pořád master — je to to, co se edituje při odečtu, a to, co
čte notebook. Ale webový kontejner bind-mountuje **jen `web/`**, takže na
tenhle adresář vůbec nedosáhne. Takže:

```
data.csv --to_influx.py--> InfluxDB `elektromer` --energy_monthly.py--> panel
```

```bash
python3 elektromer/to_influx.py            # nasype, co tam ještě není
python3 elektromer/to_influx.py --dry-run  # řekne co by udělal
```

Body jsou klíčované **UTC půlnocí** data odečtu, takže opakovaný běh je
no-op a oprava řádku v CSV je přepis bodu. ⚠ Ta UTC půlnoc je úmyslná:
odečet je *datum*, ne okamžik, a stejně stampuje svoje denní labely
`invertor_daily`. Na lokální půlnoc to je v CET 23:00 předchozího dne a
každý čtenář, co vezme `time[:10]`, má pak celou řadu o den vedle.

## Měsíční řada: měřidlo dává součty, influx dává tvar

Panel (`panel.karotka.cz`, Solár → **Měsíce**) kreslí sloupce po měsících:
dole sklizeno z FVE, nahoře to, co naúčtovalo tohle měřidlo. Jak se z
nepravidelných odečtů dělají měsíce, je v **`web/energy_monthly.py`**;
podstatné je tohle:

- **Měřidlo je jediná pravda o odběru ze sítě.** `gridPowerIn` z měničů je
  energetická bilance zavřená z druhé strany (`load + do baterie − FVE`) a
  proti měřidlu vychází **o 14–26 % nízko** — listopad 2026 766 vs 941 kWh,
  leden 2026 893 vs 1034 kWh. Nikdy se tím měřidlo neopravuje; používá se
  jen jeho **denní tvar**.
- Každý interval mezi dvěma odečty se rozdělí na dny v poměru toho tvaru a
  dny se sečtou po měsících. **Součet intervalu je tím přesný bez ohledu na
  váhy**, takže systematický podstřel rekonstrukce se vykrátí.
- **Od 2022-12 do 2025-03 odečty samy padají na konce měsíců**, takže tyhle
  měsíce jsou přesné a nic se nedělí. Rozpočítává se 2025 od dubna a 2026
  od dubna, plus všechno před 2023-11-26, kde influx ještě není.
- Rozpočtený měsíc se v grafu kreslí **šrafovaně**. Odhad se nesmí tvářit
  jako odečet.
- **Únor 2026 nemá sloupec sítě vůbec** — interval s klesajícím počítadlem
  (viz výš) se zahodí celý. Díra je čitelnější než vymyšlené číslo.
