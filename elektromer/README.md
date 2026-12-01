# Fakturační elektroměr — odečty VT/NT

Ruční odečty hlavního elektroměru, **2019-08-21 až 2026-11-02**, 72 záznamů.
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
| 2026 do 2. 11. | 402 | 1 777 | **2 179** | 82 % |

Tři věci, které z toho jdou přečíst:

- **NT se rozjíždí v prosinci 2020** (0 → 190 kWh), tedy když naskočilo
  tepelné čerpadlo. Do té doby je celý odběr ve VT.
- **Vrchol 2022 (6 860 kWh) a pak propad na 2 846 v roce 2024** — to je
  fotovoltaika. Odběr ze sítě spadl o 58 % proti vrcholu.
- **2025 je zase o 30 % výš než 2024.** Samo o sobě to nic neříká, může to
  být počasí; ale je to stejným směrem jako nárůst spotřeby čerpadla, který
  popisuje `HEATING_OPTIMIZATION.md`.

Letní měsíce ukazují, jak málo se bez topení odebírá:

| období | dní | VT | NT | celkem | na den |
|---|---|---|---|---|---|
| 7. 5. → 1. 8. 2026 | 86 | 9 | 29 | **38** | 0,4 kWh |
| 1. 8. → 2. 11. 2026 | 93 | 48 | 240 | **288** | 3,1 kWh |

Druhý řádek sedí na střídače nezávisle: `gridPowerIn` dává za říjen 2026
183 kWh, takže na srpen a září zbývá ~105 kWh za 61 dní. Dvě různá měřidla,
stejný výsledek.

⚠ **2026 ještě není hotový rok.** Do 2. 11. je na 2 179 kWh, ale samotný
listopad podle střídačů natáhl 783 kWh — tedy víc než celý srpen až říjen
dohromady. Tam začíná letošní topná sezóna a to je přesně to, co řeší
`HEATING_OPTIMIZATION.md`.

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
neklesají — na tom se chytila ta nesrovnalost výš.
