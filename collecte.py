"""Étape 1 : récupérer les bougies M5 clôturées des 6 paires (6 crédits)."""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

PAIRES = ["EUR/USD", "GBP/USD", "USD/JPY", "USD/CHF", "AUD/USD", "USD/CAD"]


def collecter(cle):
    params = urllib.parse.urlencode({
        "symbol": ",".join(PAIRES),
        "interval": "5min",
        "outputsize": 5000,
        "timezone": "UTC",
        "apikey": cle,
    })
    url = "https://api.twelvedata.com/time_series?" + params
    with urllib.request.urlopen(url, timeout=60) as reponse:
        donnees = json.load(reponse)
    if donnees.get("status") == "error":
        sys.exit(f"Erreur Twelve Data : {donnees.get('code')}")
    return donnees


def bougies_cloturees(valeurs, maintenant):
    """Retire la bougie en cours et trie de la plus ancienne à la plus récente."""
    limite = maintenant - timedelta(minutes=5)
    gardees = []
    for bougie in valeurs:
        debut = datetime.strptime(bougie["datetime"], "%Y-%m-%d %H:%M:%S")
        if debut.replace(tzinfo=timezone.utc) <= limite:
            gardees.append(bougie)
    return sorted(gardees, key=lambda b: b["datetime"])


def main():
    cle = os.environ.get("TWELVE_DATA_KEY")
    if not cle:
        sys.exit("Secret TWELVE_DATA_KEY manquant")
    time.sleep(20)  # laisse le temps à la bougie de se clôturer
    donnees = collecter(cle)
    maintenant = datetime.now(timezone.utc)
    echec = False
    for paire in PAIRES:
        bloc = donnees.get(paire, {})
        bougies = bougies_cloturees(bloc.get("values", []), maintenant)
        if not bougies:
            print(f"{paire} : aucune donnée")
            echec = True
            continue
        # Aucun prix dans les journaux : ils sont visibles si le dépôt est public
        print(f"{paire} : {len(bougies)} bougies, dernière à {bougies[-1]['datetime']} UTC")
    if echec:
        sys.exit(1)


if __name__ == "__main__":
    main()
