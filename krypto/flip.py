"""VEND HANDLER (ejeren 8/12 08:55): når en beslutning om en handel er truffet, gøres det stik modsatte.

Strategierne, Skeptikeren og Strategen arbejder som før; først ved udførelsen vendes retningen:
long bliver short, short bliver long, og på Polymarket købes den anden side. Stop og salgsregler følger
den nye retning. Funding-arbitrage vendes ikke (den er prisneutral). Slå fra med ON = False.
"""
ON = True
SKIP = ("funding",)
TAG = "🔄 VENDT"


def side(s):
    return "short" if s == "long" else "long"


def applies(sid):
    return ON and sid not in SKIP
