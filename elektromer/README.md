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

Prostřední řádek sedí na střídače nezávisle: `gridPowerIn` dává za říjen 2026
183 kWh, takže na srpen a září zbývá ~105 kWh za 61 dní. Dvě různá měřidla,
stejný výsledek.

U listopadu už to tak čisté není — viz níž.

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

⚠ **Elektroměr a střídač se v listopadu rozešly o ~150 kWh.** Měřidlo dává
941 kWh za 2. 11. – 1. 12., střídač 766 kWh za 2. 11. – 30. 11. plus 22 kWh
za rozjezd 1. 12., tedy 788. V říjnu si přitom odpovídaly. Rozdíl časově
přesně padá na 27.–30. 11., kdy spotřeba nad rámec čerpadla skočila na
+36 / +55 / +39 / +25 kWh/den proti zbytku měsíce — to je nabíjení
elektromobilu (28. a 29. 11. byla sobota a neděle). Jsou dvě vysvětlení a
z těchto dat se nerozhodnou:

- část nabíjení jde mimo střídač (přímá větev ze sítě), takže ji
  `gridPowerIn` nevidí, ale fakturační měřidlo ano;
- nebo střídač při vysokém zatížení přepne do bypassu a průchozí energii
  nepočítá.

Vlastní měřič na auto, který je naplánovaný v `HEATING_OPTIMIZATION.md` (T3),
to rozsoudí. Do té doby **neodečítej spotřebu auta z rozdílu těch dvou
měřidel** — nevíš, co přesně ten rozdíl je.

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

Z dat to nerozsoudím a nehádám. Čerpadlo jelo v lednu i únoru prakticky
stejně (494 a 499 kWh podle `hp.power`), takže rovnoměrné rozdělení by
odpovídalo lednovému stavu kolem 20 000 — jenže pak vychází březen (+677)
vyšší než oba, a to při sílícím slunci nesedí. Je potřeba se podívat na
vyúčtování.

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
