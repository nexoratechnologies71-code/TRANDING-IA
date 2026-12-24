"""Moteur de signaux Forex : collecte, calculs, suivi et alertes."""
import json, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

PAIRES = ["EUR/USD", "GBP/USD", "USD/JPY", "USD/CHF", "AUD/USD", "USD/CAD"]
# (nom, minutes, unité de confirmation), de la plus grande à la plus petite
UNITES = [("H1", 60, 240), ("M30", 30, 240), ("M15", 15, 60), ("M10", 10, 60), ("M5", 5, 30)]


def http(url, data=None, headers=None, methode=None):
    corps = json.dumps(data).encode() if data is not None else None
    h = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=corps, headers=h, method=methode)
    with urllib.request.urlopen(req, timeout=60) as r:
        texte = r.read()
    return json.loads(texte) if texte else None


def base(chemin, data=None, methode=None):
    cle = os.environ["SUPABASE_KEY"]
    h = {"apikey": cle, "Prefer": "return=minimal"}
    if cle.startswith("eyJ"):
        h["Authorization"] = "Bearer " + cle
    return http(os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1/" + chemin, data, h, methode)


def telegram(message):
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN']}/sendMessage"
    http(url, {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": message})


def bougies_m5(cle):
    q = urllib.parse.urlencode({"symbol": ",".join(PAIRES), "interval": "5min",
                                "outputsize": 5000, "timezone": "UTC", "apikey": cle})
    d = http("https://api.twelvedata.com/time_series?" + q)
    if d.get("status") == "error":
        sys.exit(f"Erreur Twelve Data : {d.get('code')}")
    limite = datetime.now(timezone.utc) - timedelta(minutes=5)
    resultat = {}
    for p in PAIRES:
        lignes = []
        for v in d.get(p, {}).get("values", []):
            t = datetime.strptime(v["datetime"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            if t <= limite:
                lignes.append((t, float(v["open"]), float(v["high"]), float(v["low"]), float(v["close"])))
        resultat[p] = sorted(lignes)
    return resultat


def regrouper(m5, minutes):
    """Construit une unité supérieure et ne garde que les bougies clôturées."""
    groupes = {}
    for t, o, h, l, c in m5:
        debut = int(t.timestamp()) // (minutes * 60) * minutes * 60
        g = groupes.get(debut)
        if g:
            g[2], g[3], g[4] = max(g[2], h), min(g[3], l), c
        else:
            groupes[debut] = [debut, o, h, l, c]
    fin = m5[-1][0].timestamp() + 300
    return [g for d, g in sorted(groupes.items()) if d + minutes * 60 <= fin]


def ema(x, n):
    r, k = [x[0]], 2 / (n + 1)
    for v in x[1:]:
        r.append(v * k + r[-1] * (1 - k))
    return r


def lisser(x, n):
    """Moyenne de Wilder (RSI, ATR, ADX)."""
    r = [sum(x[:n]) / n]
    for v in x[n:]:
        r.append((r[-1] * (n - 1) + v) / n)
    return r


def indicateurs(b):
    h, l, c = [x[2] for x in b], [x[3] for x in b], [x[4] for x in b]
    diff = [c[i] - c[i - 1] for i in range(1, len(c))]
    gain = lisser([max(d, 0) for d in diff], 14)[-1]
    perte = lisser([max(-d, 0) for d in diff], 14)[-1]
    rsi = 100 * gain / (gain + perte) if gain + perte else 50
    macd = [a - z for a, z in zip(ema(c, 12), ema(c, 26))]
    k_brut = []
    for i in range(len(c) - 8, len(c)):
        bas, haut = min(l[i - 13:i + 1]), max(h[i - 13:i + 1])
        k_brut.append(100 * (c[i] - bas) / (haut - bas) if haut > bas else 50)
    k = [sum(k_brut[i - 2:i + 1]) / 3 for i in range(2, len(k_brut))]
    d = [sum(k[i - 2:i + 1]) / 3 for i in range(2, len(k))]
    tr, plus, moins = [], [], []
    for i in range(1, len(c)):
        tr.append(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])))
        up, down = h[i] - h[i - 1], l[i - 1] - l[i]
        plus.append(up if up > down and up > 0 else 0)
        moins.append(down if down > up and down > 0 else 0)
    atr, p, m = lisser(tr, 14), lisser(plus, 14), lisser(moins, 14)
    dx = [100 * abs(a - z) / (a + z) if a + z else 0 for a, z in zip(p, m)]
    return {"rsi": rsi, "macd": macd[-1], "signal": ema(macd, 9)[-1],
            "k": k[-2:], "d": d[-2:], "atr": atr[-1], "adx": lisser(dx, 14)[-1]}

            def tendance(b, longue=200):
    c = [x[4] for x in b]
    if len(c) < longue:
        return 0
    e20, e50, el = ema(c, 20)[-1], ema(c, 50)[-1], ema(c, longue)[-1]
    if e20 > e50 and c[-1] > el:
        return 1
    if e20 < e50 and c[-1] < el:
        return -1
    return 0


def score(b, sup, sens):
    """sens = 1 pour un achat, -1 pour une vente."""
    i = indicateurs(b)
    if i["adx"] < 20:
        return 0, i["atr"]
    total = 30 if tendance(b) == sens else 0
    longue = 50 if sup[1] == 240 else 200  # H4 : historique trop court pour l'EMA200
    total += 20 if tendance(sup[2], longue) == sens else 0
    croise = (i["k"][0] - i["d"][0]) * sens <= 0 < (i["k"][1] - i["d"][1]) * sens
    rsi_ok = 50 <= i["rsi"] <= 70 if sens == 1 else 30 <= i["rsi"] <= 50
    total += 20 if rsi_ok + ((i["macd"] - i["signal"]) * sens > 0) + croise >= 2 else 0
    _, o, h, l, c = b[-1]
    _, po, _, _, pc = b[-2]
    avant = b[-53:-3]
    niveau = min(x[3] for x in avant) if sens == 1 else max(x[2] for x in avant)
    extreme = l if sens == 1 else h
    if abs(extreme - niveau) <= 0.5 * i["atr"] and (c - o) * sens > 0:
        total += 20
    corps = abs(c - o)
    englobante = (c - o) * sens > 0 > (pc - po) * sens and (c - po) * sens >= 0 >= (o - pc) * sens
    meche = min(o, c) - l if sens == 1 else h - max(o, c)
    opposee = h - max(o, c) if sens == 1 else min(o, c) - l
    if englobante or (corps > 0 and meche >= 2 * corps and opposee <= corps):
        total += 10
    return total, i["atr"]


def suivre(signal, m5):
    """Clôture un signal ; si stop et objectif sont touchés ensemble, c'est une perte."""
    ouverture = datetime.fromisoformat(signal["cree_le"].replace("Z", "+00:00"))
    achat = signal["sens"] == "ACHAT"
    for t, _, h, l, _ in m5:
        if t < ouverture:
            continue
        if (l <= signal["sl"]) if achat else (h >= signal["sl"]):
            return "perdu"
        if (h >= signal["tp"]) if achat else (l <= signal["tp"]):
            return "gagne"
    return None


def chercher(paire, m5, maintenant):
    local = maintenant + timedelta(hours=2)  # heure de Mbujimayi
    cache = {}
    def serie(minutes):
        if minutes not in cache:
            cache[minutes] = regrouper(m5, minutes)
        return cache[minutes]
    prix = m5[-1][4]
    for nom, minutes, confirmation in UNITES:
        if nom == "M5" and not 14 <= local.hour < 20:
            continue
        b = serie(minutes)
        if len(b) < 200 or maintenant.timestamp() - (b[-1][0] + minutes * 60) > 660:
            continue
        sup = (minutes, confirmation, serie(confirmation))
        for sens in (1, -1):
            points, atr = score(b, sup, sens)
            if points >= 70 and abs(prix - b[-1][4]) <= 0.3 * atr:
                return {"paire": paire, "unite": nom, "sens": "ACHAT" if sens == 1 else "VENTE",
                        "score": points, "entree": prix, "sl": round(prix - sens * 1.5 * atr, 5),
                        "tp": round(prix + sens * 3 * atr, 5),
                        "cree_le": (m5[-1][0] + timedelta(minutes=5)).isoformat()}
    return None


def main():
    time.sleep(20)
    donnees = bougies_m5(os.environ["TWELVE_DATA_KEY"])
    maintenant = datetime.now(timezone.utc)
    ouverts = base("signaux?resultat=is.null&select=*", methode="GET") or []
    en_pause = base("pauses?jusqua=gt." + maintenant.strftime("%Y-%m-%dT%H:%M:%SZ") + "&select=id", methode="GET")
    for paire, m5 in donnees.items():
        if not m5:
            print(paire, ": aucune donnée")
            continue
        actif = next((s for s in ouverts if s["paire"] == paire), None)
        if actif:
            res = suivre(actif, m5)
            if res:
                base(f"signaux?id=eq.{actif['id']}", {"resultat": res}, "PATCH")
                telegram(f"{paire} {actif['unite']} : {res.upper()}")
        elif not en_pause:
            s = chercher(paire, m5, maintenant)
            if s:
                base("signaux", s, "POST")
                telegram(f"{s['sens']} {paire} ({s['unite']}) score {s['score']}\n"
                         f"Entrée {s['entree']}\nStop {s['sl']}\nObjectif {s['tp']}")
        print(paire, ": vérifiée")  # aucun prix dans les journaux publics


if __name__ == "__main__":
    main()
