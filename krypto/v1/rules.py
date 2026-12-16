"""v1's regler som rene funktioner: bruges både live og i backtesten, så de er præcis ens."""
import math

COINS = ("BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK", "LTC", "BCH", "DOT", "SUI",
         # 16/12: tilføjet efter backtest af 28 kandidater (hver: PF >= 1,3, plus i begge halvdele, fald < 25 %)
         "SEI", "UNI", "ENA", "RUNE", "WLD", "AAVE", "STX", "BNB")
# Kandidater (store, ikke-meme): handles IKKE live; backtestes for sig, før de evt. flyttes til COINS
CANDIDATES = ("TRX", "TON", "NEAR", "APT", "ARB", "OP", "ATOM", "FIL", "ETC", "INJ", "TIA", "HBAR", "XLM", "ICP",
              "LDO", "CRV", "TAO", "ONDO", "HYPE", "POL")
# Backtest 8/12 (2,2 år, 12 mønter): de langsomme par + stop 3,5 x ATR gav PF 1,28 og plus i begge halvdele;
# de hurtige par (8/32, 16/64, 32/128) med stop 2,5 x ATR gav PF 1,07 og et stort fald. Langsomt vandt.
PAIRS = ((16, 64), (32, 128), (64, 256))    # EMA-par på 4t-lys: ca. 3-11, 5-21 og 11-43 døgn
MIN_BARS = 400
ATR_N = 20
STOP_ATR = 3.5
RISK_PCT = 0.75
MAX_POS_PCT = 20.0
MAX_GROSS_PCT = 150.0
MAX_NET_PCT = 80.0
MAX_SAME_DIR = 20                           # ejeren 16/12: hævet fra 6 til 20, så flere mønter kan handles samtidig
PERP_COST = 0.045 + 0.05                    # % pr. side: taker-gebyr + slippage
SPOT_COST = 0.10 + 0.05
COOL_BARS = 2                               # ny handel samme mønt/retning tidligst 2 lys efter stop
JUMP_ATR = 3.0                              # Skeptikeren: et lys over 3 x ATR = vent ét lys
CROWD_APR = 100.0                           # Skeptikeren: long når longs betaler over 100 % om året = trængsel
CARRY_IN_APR, CARRY_NOW_APR, CARRY_OUT_APR = 20.0, 15.0, 3.0
CARRY_POS_PCT, CARRY_MAX, CARRY_DAYS = 25.0, 2, 30
CARRY_MIN_VOL = 50e6
DAY_LOSS_PCT, DD_STOP_PCT = 3.0, 10.0


def ema(xs, n):
    k = 2 / (n + 1)
    out, e = [], xs[0]
    for x in xs:
        e = x * k + e * (1 - k)
        out.append(e)
    return out


def atr(rows, n=ATR_N):
    trs = []
    for i in range(1, len(rows)):
        _, lo, hi, _, _, _ = rows[i]
        pc = rows[i - 1][4]
        trs.append(max(hi - lo, abs(hi - pc), abs(lo - pc)))
    if not trs:
        return 0.0
    w = trs[-n:]
    return sum(w) / len(w)


def trend_score(closes):
    """Gennemsnit af fortegnet på 3 EMA-par: +1 = alle op, -1 = alle ned."""
    s = 0
    for f, sl in PAIRS:
        a, b = ema(closes, f)[-1], ema(closes, sl)[-1]
        s += 1 if a > b else -1 if a < b else 0
    return s / len(PAIRS)


def trend_entry(rows):
    """rows = lukkede 4t-lys. -> ("long"|"short"|None, atr, tekst)."""
    if len(rows) < MIN_BARS:
        return None, 0.0, "for få lys"
    c = [r[4] for r in rows]
    sc = trend_score(c)
    a = atr(rows)
    if sc >= 1:
        return "long", a, "alle tre trendmål peger op (ca. 3-11, 5-21 og 11-43 døgn)"
    if sc <= -1:
        return "short", a, "alle tre trendmål peger ned (ca. 3-11, 5-21 og 11-43 døgn)"
    return None, a, f"blandet trend ({sc:+.2f})"


def trend_exit_signal(rows, side):
    """Exit når flertallet af trendmålene er vendt (hysterese: indgang kræver 3 af 3, exit 2 af 3)."""
    sc = trend_score([r[4] for r in rows])
    if side == "long" and sc < 0:
        return f"trenden vendte (score {sc:+.2f})"
    if side == "short" and sc > 0:
        return f"trenden vendte (score {sc:+.2f})"
    return None


def chandelier(best, a, side):
    return best - STOP_ATR * a if side == "long" else best + STOP_ATR * a


def trend_size(eq, price, a, mult):
    """Notional så et stop på 3,5 x ATR koster 0,75 % af kassen (x størrelse), højst 20 % af kassen."""
    if a <= 0 or price <= 0:
        return 0.0
    stop_pct = STOP_ATR * a / price
    return min(eq * RISK_PCT / 100 / stop_pct * mult, eq * MAX_POS_PCT / 100)


def apr(hourly):
    return hourly * 24 * 365 * 100


def skeptic(rows, side, funding_hourly, now_s, interval_s=14400):
    """-> ("godkendt"|"vent"|"afvist", grund)."""
    if not rows:
        return "afvist", "ingen data"
    age = now_s - (rows[-1][0] + interval_s)
    if age > interval_s + 900:
        return "afvist", f"data er {age / 3600:.1f} t gamle"
    a = atr(rows[:-1]) or atr(rows)
    last = rows[-1]
    if a > 0 and (last[2] - last[1]) > JUMP_ATR * a:
        return "vent", f"sidste lys spændte {(last[2] - last[1]) / a:.1f} x ATR: venter ét lys"
    f = apr(funding_hourly or 0)
    if side == "long" and f > CROWD_APR:
        return "afvist", f"longs betaler {f:.0f} % om året: for trængt"
    if side == "short" and f < -CROWD_APR:
        return "afvist", f"shorts betaler {-f:.0f} % om året: for trængt"
    return "godkendt", "data friske, intet hop, funding normal"


def pf(rs):
    gw = sum(r for r in rs if r > 0)
    gl = -sum(r for r in rs if r < 0)
    return gw / gl if gl > 0 else (99.0 if gw > 0 else 0.0)


def max_dd(curve):
    peak, dd = -math.inf, 0.0
    for x in curve:
        peak = max(peak, x)
        if peak > 0:
            dd = max(dd, (peak - x) / peak * 100)
    return dd
