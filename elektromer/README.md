# Fakturační elektroměr — odečty VT/NT

Ruční odečty hlavního elektroměru, **2019-08-21 až 2026-05-07**, 70 záznamů.
Přeneseno 1. 12. 2026 z `~/Notebooks/Spotreba` na .224, kde to leželo
**necommitnuté od prosince 2024** — tamní repo `karotka/Notebooks` má poslední
commit 2024-12-15, ale `data.csv` se ručně dopisoval do května 2026.

## Co v tom je

| soubor | |
|---|---|
| `data.csv` | odečty. Název zachován, aby notebook fungoval beze změny |
| `Spotreba.ipynb` | původní notebook, **bez výstupů** (4,8 MB → 3,9 kB) |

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

Tři věci, které z toho jdou přečíst:

- **NT se rozjíždí v prosinci 2020** (0 → 190 kWh), tedy když naskočilo
  tepelné čerpadlo. Do té doby je celý odběr ve VT.
- **Vrchol 2022 (6 860 kWh) a pak propad na 2 846 v roce 2024** — to je
  fotovoltaika. Odběr ze sítě spadl o 58 % proti vrcholu.
- **2025 je zase o 30 % výš než 2024.** Samo o sobě to nic neříká, může to
  být počasí; ale je to stejným směrem jako nárůst spotřeby čerpadla, který
  popisuje `HEATING_OPTIMIZATION.md`.

## Proč je to užitečné vedle InfluxDB

Je to **jediná nezávislá a fakturačně platná** míra odběru ze sítě, a sahá
o čtyři roky dál než cokoli v InfluxDB. `gridPowerIn` ze střídačů existuje až
od října 2026 a `invertor_actual` má retenci jeden den.

❓ **Poslední odečet je z 5. 5. 2026, tedy před celou letošní topnou sezónou.**
Listopad 2026 přitom podle střídačů natáhl ze sítě 783 kWh. Jeden odečet teď
by tenhle rozdíl postavil na fakturační měřidlo místo na dopočet — stojí to
minutu a je to nejlevnější měření v celém domě.
