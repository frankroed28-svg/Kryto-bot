# Chefens drejebog – daglig vurdering af Kryptobot v1

Ejeren har givet Claude det fulde ansvar for botten: "skab profit". Botten handler kun med papirpenge.
Hver dag kl. ca. 08:43 kører en planlagt opgave, der følger denne drejebog.

## 1. Hent tallene
- `data/state.json` → `v1` (kasse `eq`, top `peak`, `positions`, `closed`, `results`, `size`, `log`, `skeptic`,
  `halted`, `paused_until`), `hive.shadow`, `strateg.methods`.
- `backtest/v1.json` (backtest-port), `data/log.txt` (fejl: søg efter `FEJL`, `Hyperliquid svarer ikke`, `Traceback`).
- Kører botten? `last_tick` skal være under 10 minutter gammel.

## 2. Vurder
- Resultat i dag og siden start, i $ og i R. Antal lukkede handler pr. strategi, PF, største fald.
- Obduktionerne: er der et mønster (fx stop ramt kort efter indgang, trailing der giver for meget tilbage)?
- Forskning: Hive-skygge og laboratoriet (kun ikke-meme-metoder): n, sumR, PF.

## 3. Hvad må ændres – kun med belæg
Højst én regelændring om dagen, og kun når tallene peger klart. Hellere ingen ændring end en tilfældig.

| Håndtag | Belæg der kræves |
| --- | --- |
| Trend til fuld størrelse | Sker automatisk ved 30 live-handler og PF >= 1,3 (rør ikke) |
| Trend-parametre (stop, EMA-par) | Ny backtest via workflow `Backtest v1` med PF >= 1,3 og plus i begge halvdele, OG mindst 20 live-handler der peger samme vej |
| Ny strategi live (fx en lab-metode eller The Hive) | Mindst 30 skyggehandler, PF >= 1,3, plus i alt; start med 25 % størrelse og højst 10 % af kassen |
| Parkér en strategi | 20+ live-handler med PF < 0,8 |
| Carry-grænser | Funding-data der viser, at grænsen aldrig rammes eller altid taber |

## 4. Rør aldrig
- Papirpenge: ingen rigtige penge, nøgler eller wallets.
- Tabsgrænserne (-3 % på en dag, -10 % fra toppen) og risikoen pr. handel (højst 0,75 %).
- Start ikke en ny runde og nulstil ikke kassen. Det gør kun ejeren.
- Ingen memecoins, ingen Polymarket (tabte i runde 1-6).

## 5. Sådan ændres noget
Ny gren → commit med forklaring → PR → squash-merge → tjek efter 5 min, at `last_tick` bevæger sig og loggen
ikke viser `FEJL`. En ændring af `bot.py`'s rundelogik skal sætte `control.since` (ellers overskriver
`scripts/merge_control.py` sessionens state).

## 6. Rapport
Skriv dagens linje i `krypto/v1/JOURNAL.md` (dato, kasse, handler, vurdering, ændring eller "ingen ændring" og
hvorfor) i samme PR eller en lille PR for sig selv. Send ejeren en kort besked på dansk: tal først, så hvad du
gjorde og hvorfor. Højst 6 linjer.
