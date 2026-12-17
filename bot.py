#!/usr/bin/env python3
"""
burhJ'nin Seçimleri -> Telegram bildirim botu (iki aşamalı)

AŞAMA 1 — Ön kontrol (maça ~ON_KONTROL_SAAT saat kala):
  Maçın Pinnacle oranını çeker, 13 kuralla karşılaştırır. Eşleşirse
  "yeni seçim" mesajı atar ve o anki oranı kaydeder. Backtest verisi
  (football-data PSH/PSA, P>2.5) kapanıştan 1-2 gün önceki oranlar olduğu
  için kontrol bu zamana denk getirildi.

AŞAMA 2 — Hatırlatma (maça ~PENCERE_DK dakika kala):
  Seçilen maçların güncel oranını tekrar çeker ve
  "seçim anı oranı -> şimdiki oran" karşılaştırmasıyla hatırlatma atar.

Kredi: /events ucu ücretsizdir. Her maçın oranı ön kontrolde bir kez çekilir
(1 kredi, Süper Lig'de 2). Sadece seçilen maçlar için hatırlatmada bir kez daha.

Ortam değişkenleri:
  ODDS_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID  (zorunlu)
  ON_KONTROL_SAAT  (ops.) Ön kontrol kaç saat kala, varsayılan 36
  PENCERE_DK       (ops.) Hatırlatma kaç dakika kala, varsayılan 75
  BOOKMAKER        (ops.) Oran kaynağı, varsayılan pinnacle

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
ON_KONTROL_SAAT = float(os.getenv("ON_KONTROL_SAAT", "36"))
PENCERE_DK = int(os.getenv("PENCERE_DK", "75"))
BOOKMAKER = os.getenv("BOOKMAKER", "pinnacle")
SAKLAMA_GUN = 4  # kontrol kayıtları kaç gün tutulsun
CANLILIK_GUN = 30  # bu kadar günde bir "hâlâ buradayım" commit'i (GitHub 60 gün kuralı)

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


def kalan_sure_metni(baslangic, simdi):
    dk = max(0, round((baslangic - simdi).total_seconds() / 60))
    if dk < 120:
        return f"{dk} dk sonra"
    saat, dk = divmod(dk, 60)
    return f"{saat} sa {dk} dk sonra"


# ---------------------------------------------------------------- durum

def durum_yukle():
    try:
        d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        d = {}
    d.setdefault("kontrol", {})    # event_id -> ön kontrol zamanı
    d.setdefault("secimler", {})   # event_id -> seçim bilgisi
    d.pop("bildirim", None)        # eski sürümden kalan alan
    simdi = datetime.now(timezone.utc)
    sinir = simdi - timedelta(days=SAKLAMA_GUN)
    d["kontrol"] = {i: t for i, t in d["kontrol"].items() if parse_iso(t) > sinir}
    d["secimler"] = {i: s for i, s in d["secimler"].items()
                     if parse_iso(s["baslangic"]) > simdi - timedelta(days=1)}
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


def yaklasan_maclar(sport, simdi, bitis):
    return odds_get(
        f"/sports/{sport}/events",
        dateFormat="iso",
        commenceTimeFrom=iso_z(simdi),
        commenceTimeTo=iso_z(bitis),
    ) or []


def mac_oranlari(lig, sport, event_id):
    """{'MS1': 2.25, 'MS2': 3.1, 'U25': 1.6} gibi bir sözlük döndürür."""
    marketler = ["h2h"]
    if any(k[0] == lig and k[1] == "U25" for k in KURALLAR):
        marketler.append("totals")

    veri = odds_get(
        f"/sports/{sport}/events/{event_id}/odds",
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
            sonuc.append({"market": market, "oran": oranlar[market], "alt": alt, "ust": ust})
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


def tercih_metni(market, ev, dep):
    if market == "MS1":
        return f"MS 1 • {ev}"
    if market == "MS2":
        return f"MS 2 • {dep}"
    return "2.5 Üst"


def mac_basligi(secim, simdi):
    baslangic = parse_iso(secim["baslangic"])
    ev, dep = html.escape(secim["ev"]), html.escape(secim["dep"])
    return [
        f"⚽ <b>{ev}</b> vs <b>{dep}</b>",
        f"🏆 {html.escape(secim['lig'])}",
        f"🕗 {baslangic.astimezone(TR):%d.%m.%Y %H:%M} (TSİ) — {kalan_sure_metni(baslangic, simdi)}",
        "",
    ]


def secim_mesaji(secim, simdi):
    ev, dep = html.escape(secim["ev"]), html.escape(secim["dep"])
    lig = html.escape(secim["lig"])
    satirlar = ["⭐ <b>Yeni seçim — burhJ'nin Seçimleri</b>", ""] + mac_basligi(secim, simdi)
    for e in secim["eslesmeler"]:
        satirlar.append(f"🎯 {tercih_metni(e['market'], ev, dep)} — <b>{e['oran']:.2f}</b>")
        satirlar.append(f"   ⭐ {lig} • {MARKET_AD[e['market']]} • {e['alt']:.2f}-{e['ust']:.2f}")
    satirlar += ["", f"🔔 Maça ~1 saat kala güncel oranla tekrar hatırlatacağım."]
    return "\n".join(satirlar)


def hatirlatma_mesaji(secim, guncel, simdi):
    ev, dep = html.escape(secim["ev"]), html.escape(secim["dep"])
    satirlar = ["⏰ <b>Maç yaklaşıyor — burhJ'nin Seçimleri</b>", ""] + mac_basligi(secim, simdi)
    for e in secim["eslesmeler"]:
        satirlar.append(f"🎯 <b>{tercih_metni(e['market'], ev, dep)}</b>")
        yeni = guncel.get(e["market"]) if guncel else None
        if yeni is None:
            satirlar.append(f"   Seçim anı: {e['oran']:.2f} → Şimdi: alınamadı")
        else:
            fark = (yeni - e["oran"]) / e["oran"] * 100
            ok = "▲" if fark > 0.05 else ("▼" if fark < -0.05 else "＝")
            satirlar.append(f"   Seçim anı: {e['oran']:.2f} → Şimdi: <b>{yeni:.2f}</b> ({ok} {fark:+.1f}%)")
            if bantta_mi(yeni, e["alt"], e["ust"]):
                satirlar.append(f"   ✅ Hâlâ bantta ({e['alt']:.2f}-{e['ust']:.2f})")
            else:
                satirlar.append(f"   ⚠️ Bant dışına çıktı ({e['alt']:.2f}-{e['ust']:.2f})")
    return "\n".join(satirlar)


# ---------------------------------------------------------------- aşamalar

def asama1_on_kontrol(durum, simdi):
    """Önümüzdeki ON_KONTROL_SAAT saatteki, henüz bakılmamış maçları kontrol eder."""
    hata = False
    bitis = simdi + timedelta(hours=ON_KONTROL_SAAT)
    for lig, sport in LIGLER.items():
        log(f"[Ön kontrol] {lig}: önümüzdeki {ON_KONTROL_SAAT:g} saatteki maçlar...")
        try:
            maclar = yaklasan_maclar(sport, simdi, bitis)
        except requests.RequestException as e:
            log("  Maç listesi alınamadı:", e)
            hata = True
            continue

        for mac in maclar:
            ad = f"{mac['home_team']} - {mac['away_team']}"
            if parse_iso(mac["commence_time"]) <= simdi or mac["id"] in durum["kontrol"]:
                continue
            try:
                oranlar = mac_oranlari(lig, sport, mac["id"])
            except requests.RequestException as e:
                log(f"  {ad}: oran alınamadı:", e)
                hata = True
                continue

            eslesmeler = eslesen_kurallar(lig, oranlar)
            log(f"  {ad}: oranlar={oranlar or 'yok'} eşleşme={len(eslesmeler)}")

            if eslesmeler:
                secim = {
                    "lig": lig, "sport": sport,
                    "ev": mac["home_team"], "dep": mac["away_team"],
                    "baslangic": mac["commence_time"],
                    "eslesmeler": eslesmeler,
                    "secim_zamani": iso_z(simdi),
                    "hatirlatildi": False,
                }
                try:
                    telegram_gonder(secim_mesaji(secim, simdi))
                except Exception as e:  # gönderilemezse sonraki turda yeniden dener
                    log(f"  {ad}: Telegram'a gönderilemedi:", e)
                    hata = True
                    continue
                durum["secimler"][mac["id"]] = secim
                log(f"  {ad}: ⭐ seçim bildirimi gönderildi.")

            durum["kontrol"][mac["id"]] = iso_z(simdi)
            durum_kaydet(durum)
    return hata


def asama2_hatirlatma(durum, simdi):
    """Seçilmiş ve başlamasına PENCERE_DK'dan az kalmış maçlara hatırlatma atar."""
    hata = False
    for event_id, secim in durum["secimler"].items():
        baslangic = parse_iso(secim["baslangic"])
        ad = f"{secim['ev']} - {secim['dep']}"
        if secim.get("hatirlatildi") or baslangic <= simdi:
            continue
        if baslangic - simdi > timedelta(minutes=PENCERE_DK):
            continue

        try:
            guncel = mac_oranlari(secim["lig"], secim["sport"], event_id)
        except requests.RequestException as e:
            log(f"  {ad}: güncel oran alınamadı:", e)
            guncel = {}

        try:
            telegram_gonder(hatirlatma_mesaji(secim, guncel, simdi))
        except Exception as e:
            log(f"  {ad}: hatırlatma gönderilemedi:", e)
            hata = True
            continue
        secim["hatirlatildi"] = True
        secim["hatirlatma_oranlari"] = guncel
        durum_kaydet(durum)
        log(f"  {ad}: ⏰ hatırlatma gönderildi. Güncel: {guncel or 'yok'}")
    return hata


def canlilik_kaydi(durum, simdi):
    """GitHub 60 gün hareketsiz public depolarda zamanlanmış görevleri kapatır.
    Ayda bir durum dosyasına tarih yazarak commit oluşmasını sağlar."""
    son = durum.get("son_canlilik")
    if not son or simdi - parse_iso(son) > timedelta(days=CANLILIK_GUN):
        durum["son_canlilik"] = iso_z(simdi)
        log("Canlılık kaydı güncellendi (60 gün sınırına karşı).")


def main():
    simdi = datetime.now(timezone.utc)
    durum = durum_yukle()
    canlilik_kaydi(durum, simdi)
    lig_anahtarlarini_dogrula()
    hata1 = asama1_on_kontrol(durum, simdi)
    hata2 = asama2_hatirlatma(durum, simdi)
    durum_kaydet(durum)
    if hata1 or hata2:
        sys.exit(1)


if __name__ == "__main__":
    TG_TOKEN = env("TELEGRAM_BOT_TOKEN")
    TG_CHAT = env("TELEGRAM_CHAT_ID")
    if "--test" in sys.argv:
        telegram_gonder("✅ <b>Bildirim botu çalışıyor.</b>\n"
                        f"Seçimler maça ~{ON_KONTROL_SAAT:g} saat kala bildirilecek, "
                        "~1 saat kala güncel oranla hatırlatılacak.")
        log("Deneme mesajı gönderildi.")
        sys.exit(0)
    ODDS_KEY = env("ODDS_API_KEY")
    main()
