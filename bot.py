#!/usr/bin/env python3
"""
burhJ'nin Seçimleri -> Telegram bildirim botu

Her çalıştığında:
  1. 5 ligin yaklaşan maçlarını The Odds API /events ucundan çeker (kota harcamaz).
  2. Başlamasına PENCERE_DK dakikadan az kalan ve daha önce bakılmamış maçların
     Pinnacle oranlarını çeker (maç başına 1 kredi, Süper Lig'de 2.5 Üst için 2 kredi).
  3. Oranları 13 kuralla karşılaştırır; eşleşen varsa Telegram'a mesaj atar.
  4. Bakılan/bildirilen maçları state/durum.json'a yazar (aynı maç iki kez bildirilmez).

Ortam değişkenleri:
  ODDS_API_KEY        The Odds API anahtarı
  TELEGRAM_BOT_TOKEN  @BotFather'dan alınan token
  TELEGRAM_CHAT_ID    Mesajın gideceği sohbet/kanal id'si
  PENCERE_DK          (ops.) Kaç dakika kala bakılsın, varsayılan 75
  BOOKMAKER           (ops.) Oran kaynağı, varsayılan pinnacle

Kullanım:
  python bot.py          # normal çalışma
  python bot.py --test   # sadece Telegram'a deneme mesajı atar
"""
import html
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ODDS_API = "https://api.the-odds-api.com/v4"
TR = ZoneInfo("Europe/Istanbul")
STATE_FILE = Path(__file__).parent / "state" / "durum.json"
PENCERE_DK = int(os.getenv("PENCERE_DK", "75"))
BOOKMAKER = os.getenv("BOOKMAKER", "pinnacle")
SAKLAMA_GUN = 4  # durum dosyasında kayıtlar kaç gün tutulsun

# Sitedeki lig adı -> The Odds API sport key
LIGLER = {
    "2. Bundesliga": "soccer_germany_bundesliga2",
    "Championship": "soccer_efl_champ",
    "Liga Portugal": "soccer_portugal_primeira_liga",
    "Süper Lig": "soccer_turkey_super_league",
    "Serie A": "soccer_italy_serie_a",
}

# Sitedeki "Aktif Kurallar (13)" — (lig, market, bant alt, bant üst)
# Market kodları: MS1 = MS 1 (Ev), MS2 = MS 2 (Dep), U25 = 2.5 Üst
KURALLAR = [
    ("2. Bundesliga", "MS2", 2.45, 2.55),
    ("2. Bundesliga", "MS1", 3.15, 3.25),
    ("2. Bundesliga", "MS2", 3.25, 3.35),
    ("Championship", "MS2", 2.15, 2.25),
    ("Championship", "MS2", 3.05, 3.15),
    ("Liga Portugal", "MS1", 2.35, 2.45),
    ("Süper Lig", "MS1", 1.65, 1.75),
    ("Süper Lig", "MS1", 2.25, 2.35),
    ("Süper Lig", "MS2", 1.65, 1.75),
    ("Süper Lig", "U25", 1.55, 1.65),
    ("Serie A", "MS2", 1.75, 1.85),
    ("Serie A", "MS2", 2.85, 2.95),
    ("Serie A", "MS2", 3.25, 3.35),
]

MARKET_AD = {"MS1": "MS 1 (Ev)", "MS2": "MS 2 (Dep)", "U25": "2.5 Üst"}


# ---------------------------------------------------------------- yardımcılar

def log(*a):
    print(datetime.now(TR).strftime("%H:%M:%S"), *a, flush=True)


def env(ad):
    deger = os.getenv(ad, "").strip()
    if not deger:
        sys.exit(f"HATA: {ad} ortam değişkeni tanımlı değil.")
    return deger


def iso_z(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def bantta_mi(oran, alt, ust):
    """Bant alt sınırı dahil, üst sınırı hariç: 2.25 -> 2.25-2.35 bandına girer."""
    o = round(oran, 2)
    return alt - 1e-9 <= o < ust - 1e-9


# ---------------------------------------------------------------- durum

def durum_yukle():
    try:
        d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        d = {}
    d.setdefault("kontrol", {})
    d.setdefault("bildirim", {})
    sinir = datetime.now(timezone.utc) - timedelta(days=SAKLAMA_GUN)
    for k in ("kontrol", "bildirim"):
        d[k] = {i: t for i, t in d[k].items() if parse_iso(t) > sinir}
    return d


def durum_kaydet(d):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                          encoding="utf-8")


# ---------------------------------------------------------------- The Odds API

def odds_get(yol, **params):
    params["apiKey"] = ODDS_KEY
    r = requests.get(f"{ODDS_API}{yol}", params=params, timeout=30)
    kalan = r.headers.get("x-requests-remaining")
    if kalan is not None:
        log(f"   (kalan API kredisi: {kalan})")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def lig_anahtarlarini_dogrula():
    """/sports ucu kota harcamaz; yanlış yazılmış bir sport key varsa uyarır."""
    try:
        sporlar = odds_get("/sports", all="true") or []
    except requests.RequestException as e:
        log("Uyarı: lig listesi alınamadı:", e)
        return
    mevcut = {s["key"]: s.get("active", False) for s in sporlar}
    for lig, key in LIGLER.items():
        if key not in mevcut:
            log(f"UYARI: '{lig}' için '{key}' anahtarı The Odds API'de yok!")
        elif not mevcut[key]:
            log(f"Bilgi: '{lig}' şu an aktif değil (sezon arası olabilir).")


def yaklasan_maclar(sport, simdi):
    return odds_get(
        f"/sports/{sport}/events",
        dateFormat="iso",
        commenceTimeFrom=iso_z(simdi),
        commenceTimeTo=iso_z(simdi + timedelta(minutes=PENCERE_DK)),
    ) or []


def mac_oranlari(sport, mac):
    """{'MS1': 2.25, 'MS2': 3.1, 'U25': 1.6} gibi bir sözlük döndürür."""
    lig_kurallari = [k for k in KURALLAR if k[0] == mac["_lig"]]
    marketler = ["h2h"]
    if any(k[1] == "U25" for k in lig_kurallari):
        marketler.append("totals")

    veri = odds_get(
        f"/sports/{sport}/events/{mac['id']}/odds",
        bookmakers=BOOKMAKER,
        markets=",".join(marketler),
        oddsFormat="decimal",
        dateFormat="iso",
    )
    if not veri:
        return {}

    oranlar = {}
    for bm in veri.get("bookmakers", []):
        if bm.get("key") != BOOKMAKER:
            continue
        for m in bm.get("markets", []):
            for o in m.get("outcomes", []):
                if m["key"] == "h2h":
                    if o["name"] == veri["home_team"]:
                        oranlar["MS1"] = o["price"]
                    elif o["name"] == veri["away_team"]:
                        oranlar["MS2"] = o["price"]
                elif m["key"] == "totals":
                    if o["name"] == "Over" and abs(float(o.get("point", 0)) - 2.5) < 1e-6:
                        oranlar["U25"] = o["price"]
    return oranlar


def eslesen_kurallar(lig, oranlar):
    sonuc = []
    for k_lig, market, alt, ust in KURALLAR:
        if k_lig == lig and market in oranlar and bantta_mi(oranlar[market], alt, ust):
            sonuc.append((market, oranlar[market], alt, ust))
    return sonuc


# ---------------------------------------------------------------- Telegram

def telegram_gonder(metin):
    r = requests.post(
        f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
        json={"chat_id": TG_CHAT, "text": metin, "parse_mode": "HTML",
              "disable_web_page_preview": True},
        timeout=30,
    )
    if not r.ok:
        raise RuntimeError(f"Telegram hatası {r.status_code}: {r.text}")


def mesaj_olustur(mac, eslesmeler, simdi):
    baslangic = parse_iso(mac["commence_time"])
    kalan_dk = max(0, round((baslangic - simdi).total_seconds() / 60))
    ev, dep = html.escape(mac["home_team"]), html.escape(mac["away_team"])
    lig = html.escape(mac["_lig"])

    satirlar = [
        "⏰ <b>Maç yaklaşıyor — burhJ'nin Seçimleri</b>",
        "",
        f"⚽ <b>{ev}</b> vs <b>{dep}</b>",
        f"🏆 {lig}",
        f"🕗 {baslangic.astimezone(TR):%d.%m.%Y %H:%M} (TSİ) — {kalan_dk} dk sonra",
        "",
    ]
    for market, oran, alt, ust in eslesmeler:
        if market == "MS1":
            tercih = f"MS 1 • {ev}"
        elif market == "MS2":
            tercih = f"MS 2 • {dep}"
        else:
            tercih = "2.5 Üst"
        satirlar.append(f"🎯 {tercih} — <b>{oran:.2f}</b>")
        satirlar.append(f"   ⭐ {lig} • {MARKET_AD[market]} • {alt:.2f}-{ust:.2f}")
    return "\n".join(satirlar)


# ---------------------------------------------------------------- ana akış

def main():
    simdi = datetime.now(timezone.utc)
    durum = durum_yukle()
    lig_anahtarlarini_dogrula()

    hata_var = False
    for lig, sport in LIGLER.items():
        log(f"{lig}: önümüzdeki {PENCERE_DK} dk içindeki maçlar aranıyor...")
        try:
            maclar = yaklasan_maclar(sport, simdi)
        except requests.RequestException as e:
            log("  Maç listesi alınamadı:", e)
            hata_var = True
            continue

        for mac in maclar:
            mac["_lig"] = lig
            ad = f"{mac['home_team']} - {mac['away_team']}"
            if parse_iso(mac["commence_time"]) <= simdi:
                continue
            if mac["id"] in durum["kontrol"]:
                log(f"  {ad}: daha önce bakıldı, geçiliyor.")
                continue

            try:
                oranlar = mac_oranlari(sport, mac)
            except requests.RequestException as e:
                log(f"  {ad}: oran alınamadı:", e)
                hata_var = True
                continue

            if not oranlar:
                log(f"  {ad}: {BOOKMAKER} oranı yok.")
            eslesmeler = eslesen_kurallar(lig, oranlar)
            log(f"  {ad}: oranlar={oranlar} eşleşme={len(eslesmeler)}")

            if eslesmeler:
                try:
                    telegram_gonder(mesaj_olustur(mac, eslesmeler, simdi))
                except Exception as e:  # gönderilemezse bir sonraki turda tekrar dener
                    log(f"  {ad}: Telegram'a gönderilemedi:", e)
                    hata_var = True
                    continue
                durum["bildirim"][mac["id"]] = iso_z(simdi)
                log(f"  {ad}: ✅ bildirim gönderildi.")

            durum["kontrol"][mac["id"]] = iso_z(simdi)
            durum_kaydet(durum)

    durum_kaydet(durum)
    if hata_var:
        sys.exit(1)


if __name__ == "__main__":
    TG_TOKEN = env("TELEGRAM_BOT_TOKEN")
    TG_CHAT = env("TELEGRAM_CHAT_ID")
    if "--test" in sys.argv:
        telegram_gonder("✅ <b>Bildirim botu çalışıyor.</b>\n"
                        "burhJ'nin Seçimleri'ne uyan maçlar için ~1 saat kala mesaj gelecek.")
        log("Deneme mesajı gönderildi.")
        sys.exit(0)
    ODDS_KEY = env("ODDS_API_KEY")
    main()
