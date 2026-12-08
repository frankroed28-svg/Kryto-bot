# v2: nat-bot til memecoins (papirpenge)

Starter med $120 papirpenge og handler friske Solana-memecoins i 8,5 time. Ingen wallet, ingen nøgler, ingen rigtige køb.

- **Resultat nu:** [data/STATUS.md](data/STATUS.md)
- **Start en ny nat:** ret datoen i [START](START) på branch `v2` og gem
- **Stop:** Actions → v2 nat-bot → Cancel workflow
- **Regler:** [config.json](config.json)

## De 10 agenter

| Vagter (0 er et veto) | Jægere (finder købet) |
|---|---|
| Lås: er likviditeten låst? | Volumen: 7x det normale? |
| Skjold: honeypot, mint/freeze, skat, kan folk sælge? | KOL Watch: ny omtale? |
| Holdere: hvor meget ejer top 10? | Hvaler: 3 store købere på 2 minutter? |
| Dev: har udvikleren stadig mønter? | Momentum: flere købere end sælgere? |
| Launch: insidere ved lanceringen? | Radar: tilbage over VWAP efter -35 %? |

Konsensus = 60 % vagter + 40 % bedste købssignal. Under 0,95 købes der ikke. Mangler sikkerhedsdata, købes der ikke.

## Forskelle fra opslaget på X

- **KOL Watch** ser som standard nye betalte boosts på DexScreener, ikke tweets. Med en xAI-nøgle i secret `XAI_API_KEY` søger Grok også på X. Det koster penge hos xAI, højst 60 kald pr. nat.
- **Hvaler** er store købere lige nu, ikke wallets med en bevist god historik.
- Opslaget viser ikke sine grænser for trailing stop, gevinst og holdetid. De er valgt her.
- Hver handel betaler 1,5 % pr. vej, netværksgebyr og sin egen kurspåvirkning. Et stop fyldes til den kurs, der er, når botten ser den. Forsvinder puljen, er hele beløbet tabt.

Test: `python -m pytest -q v2`
