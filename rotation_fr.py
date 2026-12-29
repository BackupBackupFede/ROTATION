"""
rotation_fr.py - Rotation sectorielle FR (Euronext Paris + Growth, industries ICB)
============================================================
Lancé chaque soir (GitHub Actions) ; lecture hebdomadaire.
Usage local : python rotation_fr.py

Question : quel secteur est en train de MONTER dans le classement, et quel leader
s'essouffle ? Pas « qui est premier » : le premier a déjà tourné.

Input  : universe_fr.csv    colonnes ticker (Yahoo), name, sector
Output : rotation_fr.md     rapport lisible (s'affiche tel quel sur GitHub)
         history_fr.csv     historique hebdo par secteur (reconstruit à chaque run)
         journal_fr.csv     signaux détectés, ajoutés au fil de l'eau, jamais réécrits
         alert_fr.txt       créé UNIQUEMENT si un signal apparaît ce soir
                             (indicateur interne, sans notification)

Méthode (à parts égales : une rotation naissante se voit dans les titres moyens
avant les poids lourds de l'indice) :
  RS        indice sectoriel équipondéré / univers équipondéré
  Rang      classement des secteurs sur la variation du RS en 13 semaines
  Largeur   % des titres du secteur au-dessus de leur MM50

Statuts :
  ROTATION ENTRANTE   3 semaines sur 4 : rang gagné >= 3 places en 8 sem., venait de
                      la moitié basse, RS au-dessus de sa moyenne 26 sem. et en hausse
                      sur 13 sem., largeur +15 pts en 8 sem. et au-dessus du marché
  À SURVEILLER        mêmes conditions cette semaine, pas encore confirmées
  LEADER ESSOUFFLÉ    3 semaines sur 4 : top 3 il y a 8 sem., a perdu >= 3 places,
                      largeur -15 pts en 8 sem.
  LEADER              top 3 actuel

Attention : seuils = choix de conception, NON calibrés (pas de backtest). Univers
non point-in-time (survivants seulement). Travail d'analyse, pas un conseil.
"""

import os
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd

# ======================
# CONFIG
# ======================
ROOT = os.path.dirname(os.path.abspath(__file__))

MARKET         = "FR"
TITLE          = "Euronext Paris + Growth, industries ICB"
UNIVERSE_CSV   = os.path.join(ROOT, "universe_fr.csv")
REPORT_MD      = os.path.join(ROOT, "rotation_fr.md")
HISTORY_CSV    = os.path.join(ROOT, "history_fr.csv")
JOURNAL_CSV    = os.path.join(ROOT, "journal_fr.csv")
ALERT_TXT      = os.path.join(ROOT, "alert_fr.txt")

CURRENCY       = "€"
MIN_TURNOVER   = 300_000   # échanges quotidiens médians (60 séances), en €
SMALL_WINDOW   = 20        # petites valeurs : même seuil, mais sur les 20 dernières séances (liste à part)
MARKET_TZ      = "Europe/Paris"
SESSION_READY  = (18, 0)   # clôture 17 h 35 + marge : avant, la séance du jour est ignorée
MIN_PER_SECTOR = 5          # un secteur de moins de titres liquides est ignoré

SECTOR_FR = {
    "Technology": "Technologie",
    "Telecommunications": "Télécoms",
    "Health Care": "Santé",
    "Financials": "Finance",
    "Real Estate": "Immobilier",
    "Consumer Discretionary": "Conso. discrétionnaire",
    "Consumer Staples": "Conso. de base",
    "Industrials": "Industrie",
    "Basic Materials": "Matériaux de base",
    "Energy": "Énergie",
    "Utilities": "Services publics",
}

PERIOD          = "2y"     # 2 ans de cours → ~1 an d'historique de signaux exploitable
MOM_WEEKS       = 13       # momentum du RS (1 trimestre)
RS_MA_WEEKS     = 26       # moyenne longue du RS
LOOKBACK_WEEKS  = 8        # fenêtre de comparaison du rang et de la largeur
MIN_RANK_GAIN   = 3        # places gagnées (ou perdues pour un leader)
BREADTH_DELTA   = 15.0     # points de % de titres > MM50
PERSIST         = (3, 4)   # 3 semaines sur 4
MAX_WEEKLY_MOVE = 0.5      # rendement hebdo écrêté à ±50 % (données aberrantes)
MAX_STALE_DAYS  = 5        # garde : refus d'imprimer si les cours sont périmés
MIN_SESSION     = 0.5      # garde : part des titres liquides cotés pour garder une séance
MIN_COVERAGE    = 0.80     # garde : au moins 80 % des tickers téléchargés

STATUS_IN    = "ROTATION ENTRANTE"
STATUS_WATCH = "À SURVEILLER"
STATUS_OUT   = "LEADER ESSOUFFLÉ"
STATUS_LEAD  = "LEADER"



# ======================
# DONNÉES
# ======================
def load_universe(path):
    df = pd.read_csv(path, encoding="utf-8-sig")
    df["ticker"] = df["ticker"].astype(str).str.strip()
    df = df.dropna(subset=["sector"])
    df = df[df["ticker"].ne("") & df["ticker"].ne("nan")]
    if "name" not in df.columns:
        df["name"] = df["ticker"]
    return df.drop_duplicates("ticker")[["ticker", "name", "sector"]]


def download_prices(tickers, chunk=150, passes=3):
    """Téléchargement par paquets avec reprises : Yahoo limite fortement le débit
    depuis les serveurs GitHub, un seul appel de 1 000 tickers échoue souvent."""
    import time
    import yfinance as yf

    def _dl(tks):
        try:
            data = yf.download(tks, period=PERIOD, interval="1d", auto_adjust=True,
                               progress=False, threads=False, group_by="column")
        except Exception as e:  # rate limit, réseau...
            print(f"    paquet en erreur : {type(e).__name__}: {e}")
            return pd.DataFrame()
        if data is None or data.empty:
            return pd.DataFrame()
        if isinstance(data.columns, pd.MultiIndex):
            return pd.concat({"Close": data["Close"], "Volume": data["Volume"]}, axis=1)
        return pd.concat({"Close": data[["Close"]].set_axis(tks, axis=1),
                          "Volume": data[["Volume"]].set_axis(tks, axis=1)}, axis=1)

    frames, todo = [], list(tickers)
    for p in range(1, passes + 1):
        if not todo:
            break
        print(f"  Passe {p} : {len(todo)} tickers")
        for i in range(0, len(todo), chunk):
            part = _dl(todo[i:i + chunk])
            if not part.empty:
                ok = part["Close"].dropna(axis=1, how="all").columns
                frames.append(part.loc[:, part.columns.get_level_values(1).isin(ok)])
            time.sleep(2 * p)
        got = set().union(*(f.columns.get_level_values(1) for f in frames)) if frames else set()
        todo = [t for t in tickers if t not in got]

    if not frames:
        return pd.DataFrame(), pd.DataFrame()
    px = pd.concat(frames, axis=1)
    px = px.loc[:, ~px.columns.duplicated()]
    px.index = pd.to_datetime(px.index)
    if px.index.tz is not None:
        px.index = px.index.tz_localize(None)
    px = px.sort_index()
    return px["Close"], px["Volume"]


def drop_open_session(close, volume, now=None):
    """Retire la séance du jour tant que le marché n'est pas clos : Yahoo y sert le cours
    en direct, qui serait pris pour une clôture."""
    now = now if now is not None else pd.Timestamp.now(tz=MARKET_TZ)
    today = now.tz_localize(None).normalize()
    if (now.hour, now.minute) < SESSION_READY and close.index.max() >= today:
        print(f"Séance du {today:%d/%m} en cours : ignorée")
        keep = close.index < today
        close, volume = close[keep], volume[keep]
    return close, volume


# ======================
# CALCUL
# ======================
def compute_history(close, sectors, liquid):
    """close : cours quotidiens (dates x tickers). sectors : Series ticker → secteur.
    liquid : booléens (dates x tickers), liquidité connue à chaque date.
    Retourne un DataFrame long, une ligne par (semaine, secteur)."""
    sectors = sectors[sectors.index.isin(close.columns)]
    close = close[sectors.index]
    liquid = liquid.reindex(index=close.index, columns=close.columns, fill_value=False)

    # --- Hebdo : clôture du dernier jour de cotation de la semaine ---
    last = close.index.max()

    def _weekly(df, how):
        out = getattr(df.resample("W-FRI"), how)()
        out.index = out.index.where(out.index <= last, last)  # semaine en cours : date réelle
        return out

    wk = _weekly(close, "last")
    wk_liq = _weekly(liquid.astype(float), "last") == 1
    wret = wk.pct_change(fill_method=None).clip(-MAX_WEEKLY_MOVE, MAX_WEEKLY_MOVE)
    wret = wret.where(wk_liq.shift(1, fill_value=False))   # composition connue en début de semaine

    # --- Largeur : % > MM50 (quotidien, relevé en fin de semaine) ---
    ma50 = close.rolling(50, min_periods=40).mean()
    above50 = (close > ma50).astype(float).where(close.notna() & ma50.notna())
    wk_above = _weekly(above50.astype(float).where(liquid), "last")

    # --- Plus hauts 52 sem. atteints dans la semaine (affiché, non filtrant) ---
    hi252 = close.rolling(252, min_periods=200).max()
    at_high = (close >= hi252).astype(float).where(hi252.notna() & close.notna())
    wk_high = _weekly(at_high.astype(float).where(liquid), "max")

    univ_ret = wret.mean(axis=1)
    univ_idx = (1 + univ_ret.fillna(0)).cumprod()
    univ_breadth = wk_above.mean(axis=1) * 100

    frames = []
    for sec, tks in sectors.groupby(sectors).groups.items():
        tks = list(tks)
        idx = (1 + wret[tks].mean(axis=1).fillna(0)).cumprod()
        n_liq = (wk[tks].notna() & wk_liq[tks]).sum(axis=1)
        rs = (idx / univ_idx).where(univ_ret.notna())
        mom = (rs / rs.shift(MOM_WEEKS) - 1).where(n_liq >= MIN_PER_SECTOR)   # trop peu de titres : pas classé
        frames.append(pd.DataFrame({
            "week": wk.index,
            "sector": sec,
            "n": n_liq.values,
            "rs": rs.values,
            "rs_mom13": mom.values * 100,
            "rs_above_ma26": (rs > rs.rolling(RS_MA_WEEKS).mean()).values,
            "breadth": (wk_above[tks].mean(axis=1) * 100).values,
            "pct_52w_high": (wk_high[tks].mean(axis=1) * 100).values,
            "univ_breadth": univ_breadth.values,
        }))
    h = pd.concat(frames, ignore_index=True)

    # --- Rang hebdo (1 = meilleur momentum de RS) ---
    h["rank"] = h.groupby("week")["rs_mom13"].rank(ascending=False, method="min")
    h["n_sectors"] = h.groupby("week")["rs_mom13"].transform("count")
    h = h.sort_values(["sector", "week"]).reset_index(drop=True)
    g = h.groupby("sector")
    h["rank_8w_ago"] = g["rank"].shift(LOOKBACK_WEEKS)
    h["rank_gain_8w"] = h["rank_8w_ago"] - h["rank"]
    h["breadth_d8w"] = h["breadth"] - g["breadth"].shift(LOOKBACK_WEEKS)

    valid = h["rank_8w_ago"].notna() & h["breadth_d8w"].notna() & h["rs_mom13"].notna()
    h["cond_in"] = valid & (
        (h["rank_gain_8w"] >= MIN_RANK_GAIN)
        & (h["rank_8w_ago"] > h["n_sectors"] / 2)
        & (h["rs_mom13"] > 0)
        & h["rs_above_ma26"]
        & (h["breadth_d8w"] >= BREADTH_DELTA)
        & (h["breadth"] > h["univ_breadth"])
    )
    h["cond_out"] = valid & (
        (h["rank_8w_ago"] <= 3)
        & (h["rank_gain_8w"] <= -MIN_RANK_GAIN)
        & (h["breadth_d8w"] <= -BREADTH_DELTA)
    )
    k, n = PERSIST
    g = h.groupby("sector")
    h["in_confirmed"] = g["cond_in"].transform(lambda s: s.astype(int).rolling(n).sum() >= k)
    h["out_confirmed"] = g["cond_out"].transform(lambda s: s.astype(int).rolling(n).sum() >= k)

    def _status(r):
        if r.in_confirmed:
            return STATUS_IN
        if r.out_confirmed:
            return STATUS_OUT
        if r.cond_in:
            return STATUS_WATCH
        if r["rank"] <= 3:
            return STATUS_LEAD
        return ""
    h["status"] = h.apply(_status, axis=1)

    # Début d'épisode : statut fort nouveau, et absent des 8 semaines précédentes
    # (évite de ré-alerter quand un signal clignote d'une semaine à l'autre)
    strong = h["status"].where(h["status"].isin([STATUS_IN, STATUS_OUT]), "")
    h["new_signal"] = False
    for sec, idx in h.groupby("sector").groups.items():
        st = strong.loc[idx].tolist()
        for i, v in enumerate(st):
            if v and v not in st[max(0, i - LOOKBACK_WEEKS):i]:
                h.loc[idx[i], "new_signal"] = True
    h = h[h["rs_mom13"].notna()].copy()
    return h.sort_values(["week", "rank"]).reset_index(drop=True)


# ======================
# RAPPORT
# ======================
def _fmt(x, nd=0, sign=False):
    if pd.isna(x):
        return "—"
    s = f"{x:+.{nd}f}" if sign else f"{x:.{nd}f}"
    return s.replace(".", ",").replace("-", "−")


TOP_STOCKS = 15   # titres listés d'office pour un secteur en signal
MONTH_DAYS = 21   # 1 mois de séances, pour le rang de court terme
RANK_MOVE  = 0.2  # écart 3 m → 1 m (part de l'effectif du secteur, min. 2 places) pour ▲ / ▼

def stock_table(close, sectors, names):
    """Une ligne par titre : force relative 13 sem., rang dans le secteur sur 3 mois
    et sur 1 mois, tendance, distance au plus haut."""
    def _perf(n):
        return close.iloc[-1] / close.iloc[-1 - n] - 1 if len(close) > n else close.iloc[-1] * np.nan
    perf = _perf(MOM_WEEKS * 5)
    perf1m = _perf(MONTH_DAYS)
    rel = (perf - perf.median()) * 100
    ma50 = close.rolling(50, min_periods=50).mean().iloc[-1]
    ma200 = close.rolling(200, min_periods=150).mean().iloc[-1]
    hi252 = close.rolling(252, min_periods=200).max().iloc[-1]
    last = close.iloc[-1]
    t = pd.DataFrame({
        "sector": sectors,
        "name": names.reindex(sectors.index),
        "rel13": rel.reindex(sectors.index),
        "perf1m": perf1m.reindex(sectors.index),
        "above50": (last > ma50).reindex(sectors.index),
        "trend": ((last > ma50) & (ma50 > ma200)).reindex(sectors.index),
        "from_high": ((last / hi252 - 1) * 100).reindex(sectors.index),
    })
    t.index.name = "ticker"
    # Rang dans le secteur (1 = le plus fort) : un titre dont le rang 1 mois est bien
    # meilleur que son rang 3 mois accélère ; l'inverse, il s'essouffle.
    by_sec = t.groupby("sector")
    t["rank3m"] = by_sec["rel13"].rank(ascending=False, method="min")
    t["rank1m"] = by_sec["perf1m"].rank(ascending=False, method="min")
    t["move_min"] = (by_sec["rel13"].transform("count") * RANK_MOVE).round().clip(lower=2)
    return t.sort_values("rel13", ascending=False)


def _stock_rows(df):
    rows = ["| Ticker | Société | Perf. 13 sem. vs marché | Rang secteur 3 m → 1 m | > MM50 | MM50 > MM200 | Vs plus haut 52 s. |",
            "|---|---|---:|:---:|:---:|:---:|---:|"]
    for tk, r in df.iterrows():
        moved = r.rank3m - r.rank1m   # > 0 : places gagnées sur le dernier mois
        arrow = "" if pd.isna(moved) or abs(moved) < r.move_min else (" ▲" if moved > 0 else " ▼")
        rows.append(f"| {tk} | {str(r['name'])[:32]} | {_fmt(r.rel13, 1, True)} pts "
                    f"| {_fmt(r.rank3m)} → {_fmt(r.rank1m)}{arrow} "
                    f"| {'✓' if r.above50 else '·'} | {'✓' if r.trend else '·'} | {_fmt(r.from_high, 0, True)} % |")
    return rows


def small_caps_table(close, volume, uni, market):
    """Titres sous le seuil de liquidité sur 60 séances mais au-dessus sur les 20 dernières :
    trop peu échangés pour compter dans les secteurs, mais les échanges accélèrent.
    market : tickers liquides, dont la médiane sert de référence de performance."""
    value = close * volume
    t60, t20 = value.tail(60).median(), value.tail(SMALL_WINDOW).median()
    tks = t60.index[(t60 < MIN_TURNOVER) & (t20 >= MIN_TURNOVER)]
    perf = close.iloc[-1] / close.iloc[-1 - MOM_WEEKS * 5] - 1
    ma50 = close[tks].rolling(50, min_periods=50).mean().iloc[-1]
    hi252 = close[tks].rolling(252, min_periods=200).max().iloc[-1]
    info = uni.set_index("ticker")
    return pd.DataFrame({
        "name": info["name"].reindex(tks),
        "sector": info["sector"].reindex(tks),
        "rel13": (perf[tks] - perf[market].median()) * 100,
        "t60": t60[tks],
        "t20": t20[tks],
        "above50": close[tks].iloc[-1] > ma50,
        "from_high": (close[tks].iloc[-1] / hi252 - 1) * 100,
    }).sort_values("rel13", ascending=False)


def _small_rows(df):
    rows = ["| Ticker | Société | Secteur | Perf. 13 sem. vs marché | Échanges/jour 60 j → 20 j | > MM50 | Vs plus haut 52 s. |",
            "|---|---|---|---:|---:|:---:|---:|"]
    for tk, r in df.iterrows():
        rows.append(f"| {tk} | {str(r['name'])[:32]} | {SECTOR_FR.get(r.sector, r.sector)} | {_fmt(r.rel13, 1, True)} pts "
                    f"| {_fmt(r.t60 / 1000)} → {_fmt(r.t20 / 1000)} k{CURRENCY} "
                    f"| {'✓' if r.above50 else '·'} | {_fmt(r.from_high, 0, True)} % |")
    return rows


def build_report(h, last_date, stocks, small_caps):
    weeks = sorted(h["week"].unique())
    cur_w = weeks[-1]
    cur = h[h["week"] == cur_w].sort_values("rank")

    # Nouveaux signaux = statut fort qui n'existait pas la semaine précédente
    new = [(r.status, r.sector) for _, r in cur[cur["new_signal"]].iterrows()]

    L = [f"# Rotation sectorielle {MARKET} — {pd.Timestamp(cur_w):%d/%m/%Y}", ""]
    L += [f"Classement des {cur.shape[0]} secteurs — {TITLE} — **à parts égales**, sur la "
          "variation de leur force relative en 13 semaines. **Ce qui compte : qui monte**, "
          "pas qui est premier.", ""]

    L += ["## Cette semaine", ""]
    if new:
        for st, sec in new:
            L.append(f"- **{st}** : {SECTOR_FR.get(sec, sec)}")
    else:
        L.append("- Aucun nouveau signal. C'est le cas normal la plupart des semaines.")
    watch = cur[cur["status"] == STATUS_WATCH]
    if len(watch):
        L.append("- À surveiller (conditions réunies, pas encore 3 semaines sur 4) : "
                 + ", ".join(SECTOR_FR.get(s, s) for s in watch["sector"]))
    L += ["", f"Largeur du marché : **{_fmt(cur['univ_breadth'].iloc[0])} %** des titres au-dessus de leur MM50.", ""]

    L += ["## Classement", "",
          "| Rang | Il y a 8 sem. | Secteur | RS 13 sem. | % > MM50 | Δ 8 sem. | % plus haut 52 s. | Statut |",
          "|---:|---:|---|---:|---:|---:|---:|---|"]
    for _, r in cur.iterrows():
        gain = r.rank_gain_8w
        arrow = "" if pd.isna(gain) or gain == 0 else (" ▲" if gain > 0 else " ▼")
        L.append(
            f"| {int(r['rank'])} | {_fmt(r.rank_8w_ago)}{arrow} | {SECTOR_FR.get(r.sector, r.sector)} "
            f"| {_fmt(r.rs_mom13, 1, True)} % | {_fmt(r.breadth)} % | {_fmt(r.breadth_d8w, 0, True)} pts "
            f"| {_fmt(r.pct_52w_high)} % | {('**' + r.status + '**') if r.status in (STATUS_IN, STATUS_OUT) else r.status} |"
        )

    # Journal des signaux confirmés sur l'historique disponible (début de chaque épisode)
    L += ["", "## Signaux des 12 derniers mois", "",
          "_Première semaine de chaque épisode confirmé. Sert à juger si le signal a eu du sens a posteriori._", ""]
    ev = h[h["new_signal"]]
    ev = ev[ev["week"] >= pd.Timestamp(cur_w) - pd.Timedelta(weeks=52)].sort_values("week", ascending=False)
    if len(ev):
        L += ["| Semaine | Secteur | Signal | Rang alors | Rang aujourd'hui |", "|---|---|---|---:|---:|"]
        now_rank = cur.set_index("sector")["rank"]
        for _, r in ev.iterrows():
            L.append(f"| {pd.Timestamp(r.week):%d/%m/%Y} | {SECTOR_FR.get(r.sector, r.sector)} | {r.status} "
                     f"| {int(r['rank'])} | {_fmt(now_rank.get(r.sector))} |")
    else:
        L.append("Aucun épisode confirmé.")

    # --- Actions des secteurs en signal ---
    sig = cur[cur["status"].isin([STATUS_IN, STATUS_WATCH, STATUS_OUT])]
    if len(sig):
        L += ["", "## Les actions des secteurs en signal", ""]
        for _, r in sig.iterrows():
            st = stocks[stocks["sector"] == r.sector]
            if r.status == STATUS_OUT:
                sub = st.sort_values("rel13").head(TOP_STOCKS)
                hint = f"les {len(sub)} plus faibles — à surveiller si tu en détiens"
            else:
                sub = st.head(TOP_STOCKS)
                hint = f"les {len(sub)} plus forts sur 13 semaines"
            L += [f"### {SECTOR_FR.get(r.sector, r.sector)} — {r.status}", "",
                  f"_{len(st)} titres dans le secteur ; {hint}. "
                  f"{int(st['above50'].sum())} sur {len(st)} au-dessus de leur MM50._", ""]
            L += _stock_rows(sub) + [""]

    # --- Petites valeurs : hors secteurs, hors signaux ---
    L += ["", "## Petites valeurs dont les échanges accélèrent", "",
          f"_Moins de {MIN_TURNOVER // 1000} k{CURRENCY} échangés par jour sur 60 séances (médiane), mais au moins autant sur les "
          f"{SMALL_WINDOW} dernières. Liste à part : ces titres ne comptent ni dans le classement des secteurs ni dans "
          "les signaux. Des échanges en hausse peuvent accompagner une baisse : regarder la performance._", ""]
    L += _small_rows(small_caps) if len(small_caps) else ["Aucun titre."]

    # --- Toutes les actions, secteur par secteur (repliées) ---
    L += ["", "## Toutes les actions par secteur", "",
          "_Cliquer sur un secteur pour déplier. Tri par performance 13 semaines contre la médiane du marché._", "",
          "_Rang secteur 3 m → 1 m : place du titre dans son secteur sur 13 semaines, puis sur le dernier mois "
          "(21 séances). ▲ il accélère, ▼ il ralentit (écart d'au moins 20 % de l'effectif du secteur)._", ""]
    for _, r in cur.iterrows():
        st = stocks[stocks["sector"] == r.sector]
        L += ["<details>",
              f"<summary><b>{int(r['rank'])}. {SECTOR_FR.get(r.sector, r.sector)}</b> — {len(st)} titres"
              + (f" — {r.status}" if r.status else "") + "</summary>", ""]
        L += _stock_rows(st) + ["", "</details>", ""]

    L += ["", "## À lire avant d'agir", "",
          "- **Seuils non calibrés.** Aucun backtest : ce sont des choix de conception.",
          "- **Univers d'aujourd'hui** appliqué au passé (survivants seulement) : l'historique est flatteur.",
          "- **Un secteur en rotation n'est pas un achat.** C'est un endroit où chercher : croiser avec "
          "les screeners et setups du marché.",
          "", "---",
          f"*Dernière séance : {last_date:%d/%m/%Y}. Généré le {datetime.now(timezone.utc):%d/%m/%Y %H:%M} UTC. "
          "Travail d'analyse quantitative, sans valeur de conseil en investissement.*", ""]
    return "\n".join(L), new


# ======================
# MAIN
# ======================
def main():
    print(f"ROTATION {MARKET} — rotation sectorielle")
    uni = load_universe(UNIVERSE_CSV)
    tickers = uni["ticker"].tolist()
    print(f"Univers : {len(tickers)} tickers")

    close, volume = download_prices(tickers)
    if close.empty:
        sys.exit("ÉCHEC : aucun cours téléchargé (Yahoo inaccessible ou limite de débit).")
    close, volume = drop_open_session(close, volume)
    # Jours fantômes : Yahoo sert parfois une ligne où presque tous les titres sont vides
    # (jour férié, séance pas encore publiée). Mesuré sur les titres liquides seulement :
    # les illiquides n'ont souvent aucun cours le jour même.
    recent = (close * volume).tail(60).median()
    core = recent[recent >= MIN_TURNOVER].index
    if core.empty:
        sys.exit("ÉCHEC : aucun titre liquide, rapport non généré.")
    filled, filled_core = close.notna().mean(axis=1), close[core].notna().mean(axis=1)
    for d in close.index[-3:]:
        print(f"Remplissage {d:%d/%m} : tous {filled[d]:.0%}, liquides {filled_core[d]:.0%}")
    dense = filled_core >= MIN_SESSION
    if (~dense).any():
        print(f"Séances ignorées (moins de {MIN_SESSION:.0%} des titres liquides cotés) : "
              f"{', '.join(d.strftime('%d/%m') for d in close.index[~dense][-5:])}")
    close, volume = close[dense].ffill(limit=3), volume[dense]
    coverage = close.shape[1] / len(tickers)
    last_date = close.index.max()
    stale = (pd.Timestamp.now().normalize() - last_date.normalize()).days
    print(f"Téléchargés : {close.shape[1]} ({coverage:.0%}) — dernière séance {last_date:%d/%m/%Y}")
    if coverage < MIN_COVERAGE:
        sys.exit(f"ÉCHEC : couverture {coverage:.0%} < {MIN_COVERAGE:.0%}, rapport non généré.")
    if stale > MAX_STALE_DAYS:
        sys.exit(f"ÉCHEC : cours vieux de {stale} jours, rapport non généré.")

    # Liquidité : les titres trop peu échangés ajoutent du bruit sans information
    turnover = (close * volume).tail(60).median()
    liquid_hist = (close * volume).rolling(60, min_periods=20).median() >= MIN_TURNOVER
    full = close
    liquid = turnover[turnover >= MIN_TURNOVER].index
    close = close[liquid]
    sectors = uni.set_index("ticker")["sector"]
    sectors = sectors[sectors.index.isin(liquid)]
    counts = sectors.value_counts()
    small = counts[counts < MIN_PER_SECTOR]
    sectors = sectors[~sectors.isin(small.index)]
    print(f"Liquides (>= {MIN_TURNOVER:,.0f} {CURRENCY}/jour) : {len(liquid)} — "
          f"secteurs retenus : {sectors.nunique()}"
          + (f" (exclus, < {MIN_PER_SECTOR} titres : {', '.join(small.index)})" if len(small) else ""))

    # Historique : liquidité réévaluée à chaque date, dans les secteurs retenus aujourd'hui
    hist = uni.set_index("ticker")["sector"]
    hist = hist[hist.isin(sectors.unique()) & hist.index.isin(full.columns[liquid_hist.any()])]
    h = compute_history(full, hist, liquid_hist)
    stocks = stock_table(close, sectors, uni.set_index("ticker")["name"])
    small_caps = small_caps_table(full, volume, uni, liquid)
    print(f"Petites valeurs dont les échanges accélèrent : {len(small_caps)}")
    report, new = build_report(h, last_date, stocks, small_caps)

    # Lancé chaque soir : on n'alerte que si le signal n'était pas déjà là hier
    already = set()
    if os.path.exists(HISTORY_CSV):
        try:
            old = pd.read_csv(HISTORY_CSV, encoding="utf-8-sig")
            old = old[old["week"] == old["week"].max()]
            already = set(zip(old["status"].fillna(""), old["sector"]))
        except Exception:
            pass
    new = [x for x in new if x not in already]

    cols = ["week", "sector", "n", "rank", "rank_8w_ago", "rank_gain_8w", "rs", "rs_mom13",
            "breadth", "breadth_d8w", "pct_52w_high", "univ_breadth", "status"]
    out = h[cols].copy()
    for c in cols[2:-1]:
        out[c] = pd.to_numeric(out[c], errors="coerce").round(2)
    out.to_csv(HISTORY_CSV, index=False, encoding="utf-8-sig", date_format="%Y-%m-%d")
    with open(REPORT_MD, "w", encoding="utf-8") as f:
        f.write(report)

    # Journal : uniquement des ajouts, jamais recalculé
    if new:
        ranks = h[h["week"] == h["week"].max()].set_index("sector")["rank"]
        pd.DataFrame([{"run_utc": f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M}", "session": f"{last_date:%Y-%m-%d}",
                       "sector": sec, "status": st, "rank": int(ranks[sec])} for st, sec in new]).to_csv(
            JOURNAL_CSV, mode="a", header=not os.path.exists(JOURNAL_CSV), index=False, encoding="utf-8")

    if os.path.exists(ALERT_TXT):
        os.remove(ALERT_TXT)
    if new:
        title = f"Rotation {MARKET} : " + " · ".join(f"{SECTOR_FR.get(s, s)} {st.lower()}" for st, s in new)
        cur = h[h["week"] == h["week"].max()].sort_values("rank")
        lines = [title, ""]
        for _, r in cur.iterrows():
            gain = r.rank_gain_8w
            move = "" if pd.isna(gain) or gain == 0 else f" ({'+' if gain > 0 else ''}{int(gain)})"
            lines.append(f"{int(r['rank'])}. {SECTOR_FR.get(r.sector, r.sector)}{move}"
                         + (f" — {r.status}" if r.status else ""))
        with open(ALERT_TXT, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(f"ALERTE : {title}")
    else:
        print("Aucune nouvelle alerte.")
    print(f"[EXPORT] {REPORT_MD}\n[EXPORT] {HISTORY_CSV}")


if __name__ == "__main__":
    main()
