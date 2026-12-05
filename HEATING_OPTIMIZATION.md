# Optimalizace vytápění — měření a implementační ticket

Stav k 1. 12. 2026. Navazuje na `ENERGY_CONTROL.md` (návrhová poznámka, proč
nahradit prahová pravidla účelovou funkcí) — tenhle dokument je o krok níž:
co je naměřeno, co z toho plyne a co se má konkrétně udělat v `checker.py`.

---

## 0. Shrnutí

| | |
|---|---|
| Měrná tepelná ztráta **H** | **≈ 180 W/K** (rozsah 165–200) |
| na 167,8 m² vytápěné plochy | 1,07 W/m²K |
| Ztráta při −15 °C a Ti 24,5 °C | **7,1 kW** |
| totéž při normových 20 °C | 6,3 kW |
| Potřeba tepla, topná sezóna | ~11 MWh (z toho krb ~1,9 MWh v 2025/26) |
| Elektřina TČ, sezóna 2025/26 | 2 607 kWh, SCOP 3,36 |

Tři věci k implementaci, seřazeno podle poměru přínos/riziko:

1. ~~**Ekvitermní křivka** místo pevných 32/37 °C~~ ✅ nasazeno 1. 12. 2026, čeká na týden měření
2. ~~**Setpoint garáže 23,5 → 7 °C**~~ ✅ hotovo 1. 12. 2026
3. **Zápis stavu krbu do `control_state`** → bez něj se nedá měřit nic dalšího

---

## 1. Čím se měřilo

| veličina | zdroj | poznámka |
|---|---|---|
| příkon TČ | InfluxDB `hp.power` | **je to Tuya měřič**, ne registr čerpadla — ověřeno níž |
| venkovní teplota | `hp.ambientTemperature` | vlastní čidlo TČ |
| teplota vody | `hp.waterOutletTemperature` / `waterInletTemperature` | |
| teploty místností | `invertor.sensor`, pole `sensorId` | 9 čidel, hodinové průměry |
| ventily rozdělovače | `invertor.control_state.manifold_*` | **až od 14. 10. 2026** |
| spotřeba domu / síť / FVE | `invertor.invertor_daily` | ⚠ taguje se `devNumber` = `first`/`second`, **nutno sečíst oba** |
| odběr ze sítě, 2019–2026 | `elektromer/data.csv` | ruční odečty fakturačního měřidla, VT/NT — jediná nezávislá a fakturačně platná řada, viz `elektromer/README.md` |

⚠ `gridPowerIn` se zapisuje teprve od října 2026. Srovnání odběru ze sítě
s loňskem **nejde** a nikdo ať ho nedělá.

### `hp.power` je Tuya měřič — ověřeno

Zařízení „TČ switch" (`bf2f6c60f5d1b15d9c6urw`) je měřicí zásuvka. Odečet
1. 12. 2026 ve 14:34:43 proti InfluxDB ve stejné sekundě:

```
Tuya DPS 19/18/20:  1441,1 W   6,18 A   233,3 V
hp.power/current/voltage: 1441.1   6.18   233.3
```

Shoda na desetinu. Elektrická data tedy stojí na skutečném měřiči, ne na
registru výrobce — a **nabíjení elektromobilu je tím pádem z čísel TČ venku**,
sedí jen do „spotřeby domu".

Nevyužité: **DPS 17**, nikde se nezapisuje. Viz ticket T3.

⚠ **Není to kumulativní počítadlo**, jak tu stálo původně. Měřeno 4. 12. 2026:
`251` (1. 12. 14:34) → `130` (18:16) → `104` (18:23). Dvakrát klesl, a odometr
klesnout nemůže. Navíc šest minut po sobě stál na `104`, přitom čerpadlo bralo
140,5 W — a `19` i `18` stály taky, čili ta zásuvka na `status()` vrací
**naposledy odeslané** hodnoty, ne čerstvé čtení. Co `17` opravdu znamená
(přírůstek od posledního hlášení? registr, co se při čtení nuluje?) se z
jednoho odpoledne určit nedá; pozná se to až na denním záznamu podle tvaru:
monotónní rampa = odometr, pilovitý tvar = přírůstek.

---

## 2. Tepelná ztráta

Metoda: energetická bilance přes topnou sezónu. `Q_TC + zisky = H · ΔT`,
kde `Q_TC` je dodané teplo (příkon × COP) a ΔT rozdíl vnitřní a venkovní
teploty, obojí plošně vážené přes místnosti s čidlem.

COP je **modelovaný**, ne měřený — Carnotův s účinností 0,45, kondenzace 3 K
nad výstupní vodou, výpar 6 K pod venkovním vzduchem. Na okruhu není
průtokoměr, takže tohle je jediná nemeřená veličina v celém řetězci. ±0,05
v účinnosti = ±11 % ve výsledku.

**Počítá se jen ze dnů, kdy netopil krb** (viz kapitola 3) — jinak vyjde
ztráta nižší, než ve skutečnosti je:

```
2026/27, 18 topných dní bez ohně, Ta 4,6 °C, ΔT 19,2 K, Q_TC 2 592 W

zisky  600 W  ->  H = 166 W/K
zisky  900 W  ->  H = 182 W/K     <- střed
zisky 1200 W  ->  H = 198 W/K
```

### Kontrola z půdorysu

Vytápěná zóna 167,8 m² (Obývák+Kuchyň, Petr, Holky, Ložnice, Kluci, Koupelna,
chodby a drobné místnosti). Světlá výška 2,7 m. Obvod:

| | délka | |
|---|---|---|
| do venkovního vzduchu | 37,3 m | |
| **k ploše 45,9 m²** | **16,9 m** | **venkovní terasa** (majitel, 1. 12. 2026) |
| ke garáži | 11,7 m | temperovaná na 9–13 °C |

Terasa je **venku**, ne nevytápěný nárazník uvnitř obálky, takže těch 16,9 m
stěny se počítá jako plná venkovní stěna. Plocha 45,9 m² do vytápěné zóny
nevstupuje a 167,8 m² zůstává.

| okna | větrání | H |
|---|---|---|
| 25 m² | 0,40 ACH | 177 W/K |
| **32 m²** | **0,30 ACH** | **168 W/K** |
| 32 m² | 0,35 ACH | 175 W/K ← sedí na měření |
| 40 m² | 0,30 ACH | 175 W/K ← sedí na měření |

Konstrukce odpovídá dnešnímu standardu — nezateplený dům by měl ~480 W/K
a nešel by vytopit 32 °C vodou. Po opravě terasy sedí měřených 180 W/K na
**normální větrání kolem 0,3 ACH**, nikoli na zvýšené.

⚠ Dřívější verze tohohle dokumentu z toho vyvozovala, že krb zvedá výměnu
vzduchu, protože si bere spalovací vzduch z místnosti. Fyzikálně to platit
může, ale **k vysvětlení naměřených čísel to potřeba není** — mezeru zavřela
terasa. Neberte to jako zjištěné.

Rozpad ztráty (okna 32 m², 0,30 ACH):

```
větrání       46 W/K  ████████  28 %
okna          35 W/K  ██████    21 %
podlaha       29 W/K  █████     18 %
střecha       28 W/K  █████     17 %
stěny         25 W/K  ████      15 %
do garáže      4 W/K  █          2 %
```

❓ Plocha oken je odhad z rastru půdorysu. Terasová stěna skoro jistě nese
prosklené dveře, takže 32–40 m² je pravděpodobnější než původních 25.
Skutečné rozměry by rozpad zpřesnily; na celkovou ztrátu vliv nemají, ta je
změřená.

---

## 3. Krb — a co kvůli němu neplatí

Majitel přitápí krbem; jeho vlastní pravidlo: *„v podstatě vždy, když je
teplota v obýváku přes 25 °C, tak tam hoří dřevo."* To je použitelný detektor
a data ho potvrzují — podíl hodin nad 25 °C podle denní doby:

```
2025/26   00:66% 02:49% 04:32% 06:17% 08:12% 10:21% 12:26%
          14:43% 16:55% 18:61% 20:72% 22:75%
```

Minimum ráno, maximum večer. Žádný jiný jev v domě takový profil nemá.

| | hodin topné sezóny s ohněm | teplo z krbu |
|---|---|---|
| 2025/26 (říjen–duben) | **44 %** | ~1 863 kWh |
| 2026/27 (říjen–listopad) | **25 %** | ~112 kWh |

Odhad výkonu: ve dnech s ohněm chybí proti bilanci z čistých dní 446 W
v průměru za celý den. Za sezónu ~1,9 MWh tepla, což při 4 kWh/kg a
účinnosti kolem 50 % odpovídá zhruba 1,5–2 prm tvrdého dřeva. Číslo sedí.

### Dvě opravy dřívějších závěrů

**(a) Ztráta byla podstřelená.** První výpočet dal 150 W/K, protože počítal
jen teplo z čerpadla. Krb topil 44 % hodin a do bilance nevstupoval.
Správně je **~180 W/K**.

**(b) „Noční regrese" je z větší části krb, ne rozvrh.** Dřívější závěr zněl,
že `85000df` (noční profil, 30. 9. 2026) zvedl spotřebu TČ o 49 %. Data
o krbu to překreslují:

```
                          noc 22-06   den 10-15   hodin s ohněm
říjen+listopad 2025          32 W       999 W         44 %
říjen+listopad 2026         749 W       851 W         25 %
```

Loni v noci netopilo čerpadlo, **protože topil krb**. Letos se topí dřevem
zhruba o polovinu méně a čerpadlo tu práci převzalo. Nárůst příkonu TČ je
tedy převážně **náhrada paliva**, ne regrese řízení. Celková spotřeba domu
se mezi oběma podzimy skoro nezměnila (2 148 vs 2 216 kWh).

To neznamená, že na nočním profilu není co zlepšit — ale argument „loni to
takhle fungovalo" neplatí a nesmí se jím nic odůvodňovat.

---

## 4. Tickety

### T1 — Ekvitermní křivka místo pevných 32/37 °C ✅ NASAZENO 1. 12. 2026

**Proč.** `checkHeatingSchedule` zapisuje do PG1[4] pevných 32 °C (noc /
day-quiet) nebo 37 °C (day-full) bez ohledu na venkovní teplotu. Návrhový
stav ale prakticky nenastává:

```
rozložení venkovní teploty, topná sezóna 2025/26 (4 455 h)
 -15 C:    1 h
 -10 C:   78 h
  -5 C:  375 h
   0 C: ███████████████ 1578 h
  +5 C: █████████████   1357 h
 +10 C: █████████        932 h
```

Medián +3 °C. Většinu sezóny je voda o 4–8 K teplejší, než je potřeba, a
každých 5 K navíc stojí 12–15 % COP.

**Co udělat.** Základní cíl odvodit z venkovní teploty (`hp.ambientTemperature`,
už se čte). Křivka pro H = 180 W/K, Ti = 24,5 °C, ~140 m² aktivní podlahy:

| venku | −15 | −10 | −5 | 0 | +5 | +10 |
|---|---|---|---|---|---|---|
| PG1[4] | 33 | 32 | 31 | 30 | 29 | 28 |

tedy `cíl = 30 − 0,22 · Ta`, ořez na 27–34 °C. Solar boost (50 °C) i
nabíjení desky při přebytku zůstávají **vrstvou nad** křivkou, ne místo ní.

⚠ **Kvantovat po 1 K a s hysterezí.** `__setHeatingTarget` zapisuje při
změně; plynulá křivka by z toho udělala zápis každých pár minut. EEPROM
v zářijové sérii výpadků odnesla přesně tohle.

**Odhad.** Přepočteno hodinu po hodině na reálných datech:
- sezóna 2025/26: −121 kWh (5 %)
- říjen+listopad 2026: −81 kWh (9 %)

ℹ Oprava terasy (kap. 2) křivkou **nehýbe**. Křivka se odvozuje z *naměřené*
H a z plochy podlahy, ne z modelu obálky; terasa přerovnala jen to, kde
uvnitř modelu ztráta sedí. Potřebná teplota vody při dané venkovní teplotě
zůstává stejná.

Vedlejší přínos: nižší voda = ventily zůstanou otevřené déle místo cyklování
(teď čerpadlo běží 53 % času). Delší klidný běh na nižší frekvenci je pro
kompresor lepší než časté starty.

**Jak ověřit.** Nasazeno samotné, běží od 1. 12. 2026. Za týden porovnat
`hp.power` proti `hp.ambientTemperature` ve stejném pásmu venkovní teploty
jako týden předtím. Nenasazovat spolu s T4, jinak se ty dva efekty nedají
rozplést.

### Co se při implementaci ukázalo

Tři věci, na kterých to stálo víc než na samotné křivce:

**Venkovní čidlo je čidlo čerpadla a při nečinnosti hlásí tepleji.** Za 356
listopadových hodin, kdy kompresor část hodiny běžel a část stál, byl údaj
při stání medián **+1,4 K** nad údajem za běhu (p90 +3,9 K) — bez ventilátoru
si jednotka ohřeje vzduch ve skříni. Netlumeně by to snižovalo cíl přesně ve
chvíli, kdy se čerpadlo chystá nastartovat. Proto tlumení s časovou
konstantou 3 h, které stejně chce i setrvačnost domu: ekvitermní křivka má
sledovat počasí, ne poslední poryv větru. Čte se lokálně (DPS 103, stejný
registr jako `hp_monitor.py`) s vlastním throttlem — noční profil se
nevyhodnocuje přes `HEATING_SCHED_INTERVAL`, takže bez něj by to byl Tuya
dotaz každou sekundu.

**Pásmo necitlivosti se musí měřit od zaokrouhlovací hranice, ne od
zaokrouhlené hodnoty.** První verze to měla od hodnoty a dělala přesně to,
čemu měla zabránit: křivka sedící na .5 je od svého vlastního cíle přesně
0,5, takže ji jakýkoli závan větru překlopil sem a tam — test napočítal
**21 přepnutí** za simulovaný den. Od hranice je pásmo 1,1 K křivky = 5 K
venkovního vzduchu.

**Zápisů je míň než dřív.** Přehráno přes skutečná hodinová data:

```
2025/26 (201 dní)   178 zápisů do PG1[4]  =  0,89 za den
2026/27 (61 dní)     41 zápisů            =  0,67 za den
```

Stará verze zapisovala při každé změně režimu, tedy 3–4× denně. EEPROM na
tom tedy vydělá, ne prodělá.

Rozložení cílů za sezónu 2025/26 — pro srovnání, dřív to bylo pevných 32:

```
27 C:  138 h    28 C: 1564 h    29 C: 1362 h
30 C: 1425 h    31 C:  292 h    32 C:   32 h
```

**Bezpečnostní meze.** `day_full` = křivka + 5 K, **zastropováno na starých
37 °C**, takže nic nemůže vyjet tepleji než dnes. Bez venkovního údaje padá
celá věc zpátky na pevných 32 a napíše to do logu jako
`[bez venkovni teploty]`. Solar boost (50 °C) se nemění.

---

### T2 — Setpoint garáže 23,5 → 7 °C ✅ HOTOVO 1. 12. 2026

**Proč.** Garáž má cíl **23,5 °C** a měří 9–13 °C, takže **permanentně volá
po teple**. Drží ji zavřenou jedině surplus branka (`__gateGarage`). Ta
funguje a selhává do zavřeno, ale je to pojistka, ne nastavení — a jakákoli
budoucí změna v brance hned narazí na 27,8 m² neizolovaného prostoru, který
chce o 11 K víc, než má.

**Co udělat.** `target_garaz` na 10–12 °C (ochrana proti zámrzu + dílna).

**Hotovo 1. 12. 2026**, `heating_garaz` z 23,5 na **7,0 °C** — na majitelovu
výslovnou žádost: *„do garáže topit nemusím, není na to energie."* Sedm je
`minimalTemperature` z `config.ini`, tedy protizámrzová mez, kterou systém sám
definuje. Garáž v listopadu klesla nejníž na 5,3 °C (průměr 11,7), takže
výjimečně zavolá — a i pak ji surplus branka pustí jen při skutečném přebytku.

**Odhad.** Garáž brala 3,3 % odběru rozdělovače. Hlavní přínos ale není
úspora, je to odstranění natažené kuše: cíl 23,5 °C proti 27,8 m²
neizolovaného prostoru stál a padal na jediné brance.

---

### T3 — Zapisovat stav krbu, počítadlo kWh a měřič auta

**Proč.** Krb je po čerpadle druhý největší zdroj tepla v domě a nikde se
nezapisuje. Bez něj se nedá spočítat ztráta (viz kapitola 3), nedá se
vyhodnotit žádná další úprava a každá analýza se musí dělat přes
rekonstrukci z teploty obýváku.

**Co udělat.**
1. Do `state_recorder.py` přidat `fire_active` = `temp_sensor_10178502 > 25,0`
   s hysterezí (zapnout nad 25,0, vypnout pod 24,6), vedle ostatních polí
   `control_state`.
2. Zapisovat **DPS 17** z „TČ switch" — ale **ne jako kontrolu proti
   integraci `hp.power`**, a hlavně ne s tím, že „přežije výpadek démona".
   Oboje platilo jen pod domněnkou, že je to odometr, a ta je vyvrácená (viz
   kapitola 1). Zapisovat ho má smysl proto, aby se z denního tvaru poznalo,
   co ten registr vlastně je; teprve pak se dá rozhodnout, k čemu je.
3. **Měřič elektromobilu — hotovo 5. 12. 2026, a ani jedna z obou dřív
   navržených cest se nepoužila.** Tady stálo, že podle výkonu bude potřeba
   buď Tuya měřicí zásuvka (do 3,7 kW), nebo DIN elektroměr na RS485 s
   recyklovaným řetězcem z `gridmeter/` (7,4 a 11 kW, protože na zásuvku je
   to moc). **Neplatí ani jedno: wallbox se měří sám.** Feyree 11 kW,
   lokální Tuya protokol 3.5, a v privátním rozsahu DPS nese napětí a proud
   po fázích, okamžitý výkon i energii — viz `CLAUDE.md`, sekce collector
   daemons.
   Zapisuje `web/wallbox_poller.py` (`wallbox_poller.service` na hostu), do
   InfluxDB **jen když auto skutečně bere proud**: měření `wallbox` po
   vzorcích a `wallbox_session` jeden bod na nabití. Denní podíl auta je pak
   `SELECT sum(energy_wh) / 1000 FROM wallbox_session`, takže „ostatní" v denní
   bilanci konečně něco znamená.
   - ⚠ **Dělitele v `DERIVED` jsou provizorní** — privátní rozsah 101–125
     není v cloud schématu a zdroje se neshodují (proudy po desetinách vs po
     stotinách). Proto se zapisuje i každé DPS surově jako `dp_<n>`; pravda
     je tam, derivované hodnoty jsou jednořádková oprava. **První skutečné
     nabití to rozhodne** — do té doby na těch číslech nestavět fakturu.
   - Řetězec z `gridmeter/` zůstává záložní cestou, kdyby se DPS ukázaly jako
     nepoužitelné. Při 3×16 A je nezávislý elektroměr i tak legitimní
     kontrola, ale pořizovat ho dopředu už důvod není.

**Jak ověřit.** Po týdnu musí `fire_active` sedět na večerní špičku
20:00–00:00 a ráno být nula. U auta musí součet jeho měřiče a TČ sedět
na „spotřebu domu" minus zbytek.

---

### T4 — Denní okno a priorita proti elektromobilu

**Proč.** Dvě nezávislá měření:

```
baterie v 07:00:  27.11. 9 %   28.11. 8 %   29.11. 8 %   30.11. 8 %   01.12. 8 %
ze sítě:          říjen 183 kWh      listopad 783 kWh
```

Baterie dojíždí na dno každé ráno. Čerpadlo z ní v noci bere 749 W, a venku
je ve 4:00 o 3,2 K chladněji než ve 13:00 — tedy **−9 % COP** oproti dennímu
provozu. Teplo vyrobené v noci je dvakrát dražší: horší COP a kupuje se
z baterie, kterou v listopadu nestihne dobít slunce.

**Nově přibyl elektromobil.** Nabíjecí den přidá 25–40 kWh, což je víc než
celý zbytek domu (14–22 kWh/den) a víc než čerpadlo (20 kWh/den):

```
den            dům    TC  ostatní  ze sítě
2026-11-25    43,8  22,6     21,2     16,7
2026-11-26    49,3  27,4     21,9     40,6
2026-11-27    65,4  24,3     41,2     61,1   <-- ?
2026-11-28    83,1  22,6     60,4     77,0   <-- ?
2026-11-29    64,4  19,0     45,4     57,1   <-- nabíjení
2026-11-30    50,8  20,3     30,5     45,2   <-- nabíjení
```

❓ 27. a 28. 11. mají stejný podpis, ale majitel uvádí jen neděli a pondělí.
Potřeba ověřit, co to bylo — 28. 11. byl zároveň den výpadku sítě. **Vlastní
měřič auta (T3) tuhle otázku do budoucna zavře**; tahle tabulka je
rekonstrukce z rozdílu, ne měření.

**Fyzikální strop.** Deska uklidí **5,3 kWh/K** (150 m², 70 mm potěru):
swing 1 K = 5 kWh = 2,5 h zimního provozu, 2 K = 11 kWh = 5 h. Při lednových
2,1 kW je 18 h noci 38 kWh, což by byl swing 7 K. **Čistě denní provoz
v zimě tedy nejde** a nikdo ať to nenavrhuje; cílem je posun těžiště, ne
noční nula.

**Co udělat.** Zatím **nic neimplementovat** — nejdřív T1 a T3, protože:
- loňský „noční" vzorec byl krb, takže empirický důkaz pro posun chybí
- v solárním okně jsou teď dva zákazníci (TČ a auto) a bez pravidla priority
  by si lezly do zelí
- `fire_active` i měřič auta z T3 jsou vstupy, které tahle úloha potřebuje —
  priorita přebytku se nedá psát proti spotřebě, která se jen odhaduje

Až budou, navrhnout pravidlo priority přebytku: **baterie → auto → deska →
garáž**, s tím, že deska se smí nabíjet nad křivku jen v okně, kdy je
přebytek i po nabití auta.

---

### T5 — Cíl TČ reagující na krb (experiment, nízká priorita)

**Proč.** Když hoří, dodává krb do obýváku ~0,9 kW a termostat obýváku
zavře své větve — ale čerpadlo dál drží vodu na cíli a ostatní místnosti
berou dál. Teoreticky se topí dvakrát.

**Co udělat.** Při `fire_active` snížit cíl o 2–3 K pod křivku.

**Odhad.** Na samotném COP vychází jen ~1 % (45 kWh za sezónu 2025/26).
Skutečná hodnota je v nedodaném teple, a to z dat **nejde spočítat** —
musí se změřit po nasazení. Proto experiment, ne doporučení.

---

## 5. Co nedělat

- **Nesnižovat setpoint koupelny.** Je 24,50 °C, což je přesně zadaná
  hranice majitele („na teplotě vzduchu v koupelně nezáleží, dokud je nad
  24,5"). Koupelna bere 31,6 % odběru rozdělovače na 6 % plochy, takže se
  nabízí — ale je to zadání, ne chyba. (Ranní slot, který to číslo nafukoval,
  byl odstraněn 30. 11. 2026.)
- **Nevypínat TČ v noci natvrdo.** Viz fyzikální strop v T4.
- **Nezateplovat stěny.** 17 W/K z 180, tedy 10 %. Peníze patří do větrání
  (36 %) a oken (16 %).
- **Nedávat zápis nastavení TČ na časovač.** Stejné pravidlo jako u měničů.

---

## 6. Měřicí mezery

| co chybí | co kvůli tomu nejde | řešení |
|---|---|---|
| kalorimetr na topné větvi | COP je modelovaný → ±11 % na všem | měřič tepla, pár tisíc |
| stav krbu | ztráta i vyhodnocení úprav | T3 |
| `control_state` před 14. 10. 2026 | srovnání sezón po místnostech | nic, jen čas |
| `gridPowerIn` před říjnem 2026 | srovnání odběru ze sítě s loňskem | nic, jen čas |
| měření spotřeby auta | „ostatní" v denní bilanci nic neznamená | T3, měřič je objednaný |
| měření spirály TUV | 2,5 kW schované v „ostatní" | už vedeno zvlášť |

Z toho **kalorimetr je ta jediná investice, která se vyplatí hned**. Je to
jediná nemeřená veličina v řetězci a visí na ní každé číslo v tomhle
dokumentu.

---

## 7. Metodika

Vytápěná plocha a přiřazení čidel (kuchyň nemá vlastní čidlo ani větev —
je otevřená do obýváku; chodby a drobné místnosti jedou na `vchod`):

```
obyvak   49,3 + 15,4 = 64,7 m²     koupelna  10,2 m²
petr               18,3 m²         vchod     5,5+4,5+7,6+13,1 = 30,7 m²
kacka              14,8 m²         ---------------------------------
loznice            14,6 m²         vytápěno          167,8 m²
kluci              14,5 m²         garáž 27,8 + pás 45,9 + okraje 9,2 = nevytápěno
```

Součet sedí na 250,7 m² z půdorysu.

Pasti, na které se dá narazit znovu:

- `invertor_daily` je tagovaný `devNumber` (`first`/`second`). Dotaz bez
  `GROUP BY devNumber` vrátí jen jeden střídač a podhodnotí dům o polovinu.
- `sensor.sensorId` je **integer field**, ne tag. `WHERE sensorId='10178502'`
  vrátí prázdno, `GROUP BY sensorId` vrátí jednu prázdnou sérii.
- `last(pole)` se v InfluxQL vyhodnocuje pro každé pole zvlášť a umí smíchat
  vzorky z různých epoch. Pro konzistentní snímek `SELECT * ... ORDER BY time
  DESC LIMIT 1`.
- Noční hodiny **nejsou** dobré okno pro bilanci: deska drží několik hodin
  provozu, takže noční dodávka TČ neodpovídá noční ztrátě.
