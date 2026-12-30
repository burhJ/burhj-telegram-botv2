#!/usr/bin/env python3
"""
burhJ'nin Seçimleri -> Telegram bildirim botu (iki aşamalı + bahis defteri)

AŞAMA 1 — Ön kontrol (maça ~ON_KONTROL_SAAT saat kala):
  Maçın Pinnacle oranını KURALLAR listesiyle karşılaştırır; eşleşirse "yeni seçim"
  mesajı atar ve o anki oranı kaydeder. (Backtest verisi football-data
  PSH/PSA, P>2.5 = kapanıştan 1-2 gün önceki oranlar.)

AŞAMA 2 — Hatırlatma (maça ~PENCERE_DK dakika kala):
  Güncel oranı tekrar çeker, "seçim anı -> şimdi" karşılaştırmasıyla hatırlatır.

BAHİS DEFTERİ (state/bahisler.csv):
  - Her seçim tabloya bir satır olarak eklenir.
  - Seçim mesajına Telegram'da YANIT olarak kendi aldığın oranı yazarsan
    (ör. "2.44", iki tercih varsa "2.44 1.58", oynamadıysan "x") kaydedilir.
  - Maç bitince sonuç The Odds API /scores ucundan çekilir, kâr/zarar
    hem senin oranınla hem Pinnacle oranıyla hesaplanır ve Telegram'a özet atılır.

Ortam değişkenleri:
  ODDS_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID  (zorunlu)
  ON_KONTROL_SAAT  (ops.) varsayılan 36
  PENCERE_DK       (ops.) varsayılan 75
  BAHIS_TL         (ops.) bahis başı tutar, varsayılan 100
  BOOKMAKER        (ops.) varsayılan pinnacle

Kullanım:
  python bot.py          # normal çalışma
  python bot.py --test   # sadece Telegram'a deneme mesajı atar
"""
import csv
import html
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ODDS_API = "https://api.the-odds-api.com/v4"
TR = ZoneInfo("Europe/Istanbul")
KLASOR = Path(__file__).parent / "state"
STATE_FILE = KLASOR / "durum.json"
DEFTER_FILE = KLASOR / "defter.json"     # kalıcı kayıt (asla silinmez)
CSV_FILE = KLASOR / "bahisler.csv"       # GitHub'da tablo olarak görünür
ON_KONTROL_SAAT = float(os.getenv("ON_KONTROL_SAAT", "36"))
PENCERE_DK = int(os.getenv("PENCERE_DK", "75"))
BAHIS_TL = float(os.getenv("BAHIS_TL", "100"))
BOOKMAKER = os.getenv("BOOKMAKER", "pinnacle")
SAKLAMA_GUN = 4      # kontrol kayıtları kaç gün tutulsun
CANLILIK_GUN = 30    # GitHub 60 gün kuralına karşı ayda bir commit
SONUC_BEKLE_SAAT = 2.5   # maç başladıktan kaç saat sonra sonuca bakılsın
SONUC_TEKRAR_SAAT = 3    # sonuç yoksa kaç saatte bir tekrar denensin

LIGLER = {
    "2. Bundesliga": "soccer_germany_bundesliga2",
    "Championship": "soccer_efl_champ",
    "Liga Portugal": "soccer_portugal_primeira_liga",
    "Süper Lig": "soccer_turkey_super_league",
    "Serie A": "soccer_italy_serie_a",
    "Premier League": "soccer_epl",
    "La Liga": "soccer_spain_la_liga",
    "Ligue 1": "soccer_france_ligue_one",
    "Eredivisie": "soccer_netherlands_eredivisie",
}

# Sitedeki "Aktif Kurallar (13)" — (lig, market, bant alt, bant üst)
# Market kodları: MS1 = MS 1 (Ev), MSX = MS X (Beraberlik), MS2 = MS 2 (Dep), U25 = 2.5 Üst
# Beraberlik kuralı örneği: ("Serie A", "MSX", 3.25, 3.35),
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
    # --- MS X (Beraberlik) kuralları ---
    ("Championship", "MSX", 4.05, 4.15),
    ("Championship", "MSX", 4.25, 4.35),
    ("Eredivisie", "MSX", 3.25, 3.35),
    ("Eredivisie", "MSX", 3.35, 3.45),
    ("Eredivisie", "MSX", 3.75, 3.85),
    ("Eredivisie", "MSX", 3.85, 3.95),
    ("La Liga", "MSX", 3.35, 3.45),
    ("La Liga", "MSX", 3.95, 4.05),
    ("La Liga", "MSX", 4.05, 4.15),
    ("Ligue 1", "MSX", 3.95, 4.05),
    ("Premier League", "MSX", 4.15, 4.25),
    ("Serie A", "MSX", 4.15, 4.25),
]

MARKET_AD = {"MS1": "MS 1 (Ev)", "MSX": "MS X (Beraberlik)", "MS2": "MS 2 (Dep)", "U25": "2.5 Üst"}
MARKET_SIRA = ["MS1", "MSX", "MS2", "U25"]
CSV_SUTUNLAR = [
    "Tarih (TSİ)", "Lig", "Maç", "Tercih", "Kural Bandı",
    "Pinnacle (Seçim)", "Pinnacle (1 Saat Kala)", "Benim Oranım", "Bahis (TL)",
    "Skor", "Sonuç", "Kâr (Benim Oran, TL)", "Kâr (Pinnacle, TL)",
    "Oran Farkı (%)", "Kâr Farkı (TL)",
    "Birikmiş Ort. Oran Farkı (%)", "Birikmiş Kâr Farkı (TL)",
]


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


def tercih_metni(market, ev, dep):
    if market == "MS1":
        return f"MS 1 • {ev}"
    if market == "MS2":
        return f"MS 2 • {dep}"
    if market == "MSX":
        return "MS X • Beraberlik"
    return "2.5 Üst"


def tl(x):
    return f"{x:+.0f} TL"


# ---------------------------------------------------------------- dosyalar

def json_oku(yol, varsayilan):
    try:
        return json.loads(yol.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return varsayilan


def json_yaz(yol, veri):
    yol.parent.mkdir(parents=True, exist_ok=True)
    yol.write_text(json.dumps(veri, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                   encoding="utf-8")


def durum_yukle(defter):
    d = json_oku(STATE_FILE, {})
    d.setdefault("kontrol", {})    # event_id -> ön kontrol zamanı
    d.setdefault("secimler", {})   # event_id -> seçim bilgisi (hatırlatma için)
    d.setdefault("mesajlar", {})   # telegram message_id -> event_id
    d.setdefault("tg_offset", 0)
    d.setdefault("oransiz", {})    # event_id -> oranı bulunamayan son deneme
    d.pop("bildirim", None)
    simdi = datetime.now(timezone.utc)
    sinir = simdi - timedelta(days=SAKLAMA_GUN)
    d["kontrol"] = {i: t for i, t in d["kontrol"].items() if parse_iso(t) > sinir}
    d["oransiz"] = {i: t for i, t in d["oransiz"].items()
                    if parse_iso(t) > simdi - timedelta(days=2) and i not in d["kontrol"]}

    def bitmedi(eid):  # sonucu bekleyen (veya henüz deftere aktarılmamış) seçimi tut
        satirlar = [v for k, v in defter.items() if k.startswith(eid + ":")]
        return not satirlar or any(v["sonuc"] == "Bekliyor" for v in satirlar)

    d["secimler"] = {i: s for i, s in d["secimler"].items()
                     if parse_iso(s["baslangic"]) > simdi - timedelta(days=1) or
                     (bitmedi(i) and parse_iso(s["baslangic"]) > sinir)}
    taze = {r["event_id"] for r in defter.values() if parse_iso(r["baslangic"]) > sinir}
    d["mesajlar"] = {m: e for m, e in d["mesajlar"].items() if e in d["secimler"] or e in taze}
    return d


def oran_farki(r):
    """Benim oranım Pinnacle'a göre yüzde kaç farklı (ör. 2.20 vs 2.27 -> -3.1)."""
    if isinstance(r.get("benim_oran"), (int, float)) and r.get("oynandi", True):
        return (r["benim_oran"] / r["pinnacle_secim"] - 1) * 100
    return None


def kar_farki(r):
    """Benim kârım ile aynı bahsin Pinnacle kârı arasındaki TL farkı."""
    if isinstance(r.get("kar_benim"), (int, float)) and isinstance(r.get("kar_pinnacle"), (int, float)):
        return r["kar_benim"] - r["kar_pinnacle"]
    return None


def csv_yaz(defter):
    satirlar = sorted(defter.values(), key=lambda r: (r["baslangic"], r["mac"], r["market"]))
    farklar, toplam_kar_farki = [], 0.0
    KLASOR.mkdir(parents=True, exist_ok=True)
    with CSV_FILE.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_SUTUNLAR)
        for r in satirlar:
            def o(x):
                return f"{x:.2f}" if isinstance(x, (int, float)) else ""

            def k(x):
                return f"{x:.0f}" if isinstance(x, (int, float)) else ""

            def y(x):
                return f"{x:+.1f}" if isinstance(x, (int, float)) else ""
            of, kf = oran_farki(r), kar_farki(r)
            if of is not None:
                farklar.append(of)
            if kf is not None:
                toplam_kar_farki += kf
            w.writerow([
                parse_iso(r["baslangic"]).astimezone(TR).strftime("%d.%m.%Y %H:%M"),
                r["lig"], r["mac"], r["tercih"], r["bant"],
                o(r["pinnacle_secim"]), o(r.get("pinnacle_son")), o(r.get("benim_oran")),
                k(r.get("bahis")) if r.get("oynandi", True) else "Oynanmadı",
                r.get("skor", ""), r["sonuc"],
                k(r.get("kar_benim")), k(r.get("kar_pinnacle")),
                y(of), k(kf) if kf is not None else "",
                y(sum(farklar) / len(farklar)) if of is not None else "",
                k(toplam_kar_farki) if kf is not None else "",
            ])


def ozet(defter):
    """Sonuçlanmış bahislerin toplamı."""
    sonuclanan = [r for r in defter.values() if r["sonuc"] in ("Kazandı", "Kaybetti")]
    n = len(sonuclanan)
    kaz = sum(1 for r in sonuclanan if r["sonuc"] == "Kazandı")
    kar_p = sum(r["kar_pinnacle"] for r in sonuclanan)
    benim = [r for r in sonuclanan if isinstance(r.get("kar_benim"), (int, float))]
    kar_b = sum(r["kar_benim"] for r in benim)
    kar_bp = sum(r["kar_pinnacle"] for r in benim)  # aynı bahisler, Pinnacle oranıyla
    farklar = [oran_farki(r) for r in benim if oran_farki(r) is not None]
    return {
        "n": n, "kaz": kaz, "kar_p": kar_p,
        "nb": len(benim), "kaz_b": sum(1 for r in benim if r["sonuc"] == "Kazandı"),
        "kar_b": kar_b, "kar_bp": kar_bp,
        "ort_oran_farki": sum(farklar) / len(farklar) if farklar else 0,
    }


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


def lig_marketleri(lig):
    marketler = ["h2h"]
    if any(k[0] == lig and k[1] == "U25" for k in KURALLAR):
        marketler.append("totals")
    return ",".join(marketler)


def mac_oranlari(lig, sport, event_id):
    """Tek maç: {'MS1': 2.25, 'MSX': 3.3, 'MS2': 3.1, 'U25': 1.6} gibi bir sözlük döndürür."""
    veri = odds_get(
        f"/sports/{sport}/events/{event_id}/odds",
        bookmakers=BOOKMAKER, markets=lig_marketleri(lig),
        oddsFormat="decimal", dateFormat="iso",
    )
    return oranlari_ayristir(veri) if veri else {}


def lig_oranlari_toplu(lig, sport, simdi, bitis):
    """Bir ligin zaman aralığındaki BÜTÜN maçlarının oranını tek sorguda çeker
    (maç sayısından bağımsız olarak market sayısı kadar kredi). {event_id: oranlar}"""
    veri = odds_get(
        f"/sports/{sport}/odds",
        bookmakers=BOOKMAKER, markets=lig_marketleri(lig),
        oddsFormat="decimal", dateFormat="iso",
        commenceTimeFrom=iso_z(simdi), commenceTimeTo=iso_z(bitis),
    ) or []
    return {mac["id"]: oranlari_ayristir(mac) for mac in veri}


def oranlari_ayristir(veri):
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
                    elif o["name"] == "Draw":
                        oranlar["MSX"] = o["price"]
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

def telegram_gonder(metin, yanit_id=None, chat_id=None):
    """Mesajı gönderir, message_id döndürür."""
    govde = {"chat_id": chat_id or TG_CHAT, "text": metin, "parse_mode": "HTML",
             "disable_web_page_preview": True}
    if yanit_id:
        govde["reply_to_message_id"] = yanit_id
        govde["allow_sending_without_reply"] = True
    r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", json=govde, timeout=30)
    if not r.ok:
        raise RuntimeError(f"Telegram hatası {r.status_code}: {r.text}")
    return r.json().get("result", {}).get("message_id")


def telegram_guncellemeler(offset):
    r = requests.get(f"https://api.telegram.org/bot{TG_TOKEN}/getUpdates",
                     params={"offset": offset, "timeout": 0,
                             "allowed_updates": json.dumps(["message"])},
                     timeout=30)
    r.raise_for_status()
    return r.json().get("result", [])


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
    ornek = " ".join(["2.44", "1.58"][:len(secim["eslesmeler"])])
    satirlar += ["", "🔔 Maça ~1 saat kala güncel oranla tekrar hatırlatacağım.",
                 f"✍️ Bahis aldıysan bu mesaja <b>yanıt</b> olarak oranını yaz (ör. <code>{ornek}</code>), "
                 "almadıysan <code>x</code>."]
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


# ---------------------------------------------------------------- defter

def defter_ekle(defter, event_id, secim):
    for e in secim["eslesmeler"]:
        anahtar = f"{event_id}:{e['market']}"
        defter.setdefault(anahtar, {
            "event_id": event_id, "market": e["market"],
            "lig": secim["lig"], "sport": secim["sport"],
            "mac": f"{secim['ev']} - {secim['dep']}",
            "ev": secim["ev"], "dep": secim["dep"],
            "baslangic": secim["baslangic"],
            "tercih": tercih_metni(e["market"], secim["ev"], secim["dep"]),
            "bant": f"{e['alt']:.2f}-{e['ust']:.2f}",
            "pinnacle_secim": e["oran"],
            "bahis": BAHIS_TL, "sonuc": "Bekliyor",
        })


def oranlari_ayikla(metin):
    return [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", metin)
            if 1.0 < float(x.replace(",", ".")) < 100]


# ---------------------------------------------------------------- özet metni

def ozet_blogu(o):
    """Sonuç mesajlarında ve /ozet'te kullanılan ortak özet."""
    satirlar = [f"📊 <b>Reel Beklenti</b> ({o['n']} seçim, {o['kaz']} kazanç)",
                f"   <b>{tl(o['kar_p'])}</b>",
                "   <i>Botun seçtiği bütün maçlara Pinnacle oranından 100'er TL oynansaydı "
                "ne olurdu? Oynayıp oynamamandan bağımsız olarak kuralların kendisinin "
                "kazandırıp kazandırmadığını gösterir.</i>"]
    if o["nb"]:
        fark = o["kar_b"] - o["kar_bp"]
        satirlar += ["", f"💰 <b>Senin Kazancın</b> ({o['nb']} bahis, {o['kaz_b']} kazanç)",
                     f"   <b>{tl(o['kar_b'])}</b>",
                     "   <i>Sadece gerçekten oynadığın ve oranını yazdığın bahisler, "
                     "senin aldığın oranlarla.</i>",
                     f"   Aynı bahisler Pinnacle oranıyla: {tl(o['kar_bp'])}",
                     ""]
        if fark < 0:
            satirlar.append(f"📉 <b>Oran farkından kaynaklı kaybın: {abs(fark):.0f} TL</b>")
        elif fark > 0:
            satirlar.append(f"📈 <b>Oran farkından kaynaklı ek kazancın: {fark:.0f} TL</b>")
        else:
            satirlar.append("⚖️ <b>Oran farkından kaynaklı kayıp yok: 0 TL</b>")
        satirlar.append("   <i>Pinnacle yerine kendi sitenden oynamanın sana toplam maliyeti. "
                        "Kaybettiğin bahislerde fark oluşmaz, sadece kazandıklarında oluşur.</i>")
    else:
        satirlar += ["", "💰 <b>Senin Kazancın</b>: henüz oranını girdiğin bahis yok."]
    return satirlar


# ---------------------------------------------------------------- komutlar

def komut_yardim(defter):
    return ("🤖 <b>Komutlar</b>\n"
            "/ozet — Reel Beklenti, Senin Kazancın ve oran farkından kaynaklı kayıp\n"
            "/son5 — sonuçlanan son 5 bahis\n"
            f"/kurallar — aktif {len(KURALLAR)} kural\n\n"
            "✍️ Oran girmek için seçim, hatırlatma ya da sonuç mesajına <b>yanıt</b> olarak "
            "oranı yaz (ör. <code>2.44</code>), oynamadıysan <code>x</code>.\n"
            "⏱ Bot 10 dakikada bir çalıştığı için cevaplar birkaç dakika içinde gelir.")


def komut_ozet(defter):
    o = ozet(defter)
    bekleyen = sum(1 for r in defter.values() if r["sonuc"] == "Bekliyor")
    if not o["n"] and not bekleyen:
        return "📊 Henüz kayıtlı seçim yok."
    satirlar = ["🧾 <b>Özet</b>", ""] + ozet_blogu(o)
    if bekleyen:
        satirlar += ["", f"⏳ Sonucu beklenen: {bekleyen} seçim"]
    return "\n".join(satirlar)


def komut_son5(defter):
    biten = sorted([r for r in defter.values() if r["sonuc"] in ("Kazandı", "Kaybetti")],
                   key=lambda r: r["baslangic"], reverse=True)[:5]
    if not biten:
        return "📋 Henüz sonuçlanan bahis yok."
    satirlar = ["📋 <b>Son 5 bahis</b>", ""]
    for r in biten:
        isaret = "✅" if r["sonuc"] == "Kazandı" else "❌"
        tarih = parse_iso(r["baslangic"]).astimezone(TR).strftime("%d.%m")
        satirlar.append(f"{isaret} {tarih} • {html.escape(r['mac'])} <b>{r.get('skor', '')}</b>")
        if isinstance(r.get("kar_benim"), (int, float)):
            satirlar.append(f"   {html.escape(r['tercih'])} @ {r['benim_oran']:.2f}: <b>{tl(r['kar_benim'])}</b> "
                            f"(Pinnacle {r['pinnacle_secim']:.2f}: {tl(r['kar_pinnacle'])})")
        else:
            ek = "oynanmadı" if r.get("oynandi") is False else "oran girilmedi"
            satirlar.append(f"   {html.escape(r['tercih'])} — Pinnacle {r['pinnacle_secim']:.2f}: "
                            f"{tl(r['kar_pinnacle'])} ({ek})")
    return "\n".join(satirlar)


def komut_kurallar(defter):
    satirlar = ["📐 <b>Aktif kurallar</b> (Pinnacle oranı, alt sınır dahil)", ""]
    for lig in LIGLER:
        kurallar = [k for k in KURALLAR if k[0] == lig]
        if kurallar:
            satirlar.append(f"🏆 <b>{html.escape(lig)}</b>")
            for _, market, alt, ust in kurallar:
                satirlar.append(f"   • {MARKET_AD[market]}: {alt:.2f}–{ust:.2f}")
    satirlar += ["", f"Kontrol: maça ~{ON_KONTROL_SAAT:g} saat kala • Hatırlatma: ~1 saat kala"]
    return "\n".join(satirlar)


KOMUTLAR = {
    "/start": komut_yardim, "/yardim": komut_yardim, "/help": komut_yardim,
    "/ozet": komut_ozet, "/son5": komut_son5, "/kurallar": komut_kurallar,
}


def telegram_yanitlarini_isle(durum, defter):
    """Seçim mesajlarına verilen yanıtlardan kullanıcının aldığı oranı kaydeder."""
    try:
        guncellemeler = telegram_guncellemeler(durum["tg_offset"])
    except requests.RequestException as e:
        log("Telegram güncellemeleri alınamadı:", e)
        return
    for g in guncellemeler:
        durum["tg_offset"] = g["update_id"] + 1
        msj = g.get("message") or {}
        sohbet = msj.get("chat", {})
        if (msj.get("text") or "").strip().split("@")[0].lower() == "/chatid":
            # Grup kurulumu için: bu sohbetin id'sini söyler (her sohbette çalışır, sadece id verir)
            try:
                telegram_gonder(f"🆔 Bu sohbetin ID'si: <code>{sohbet.get('id')}</code>",
                                msj["message_id"], chat_id=sohbet.get("id"))
            except Exception as e:
                log("  /chatid cevaplanamadı:", e)
            continue
        if str(sohbet.get("id")) != str(TG_CHAT):
            continue
        metin = (msj.get("text") or "").strip()
        if metin.startswith("/"):
            komut = metin.split()[0].split("@")[0].lower()  # gruplarda "/ozet@botadi" gelir
            fonk = KOMUTLAR.get(komut)
            try:
                telegram_gonder(fonk(defter) if fonk else
                                "❓ Bilinmeyen komut. Komut listesi için /yardim yaz.", msj["message_id"])
                log(f"  Komut cevaplandı: {komut}")
            except Exception as e:
                log(f"  Komut cevaplanamadı ({komut}):", e)
            continue
        hedef = msj.get("reply_to_message", {}).get("message_id")
        event_id = durum["mesajlar"].get(str(hedef)) if hedef else None

        if not event_id:
            # Sadece oran gibi görünen kısa mesajlarda uyar (ör. "2.44" ya da "2.44 1.58"),
            # içinde sayı geçen normal notlara karışma.
            if re.fullmatch(r"\s*\d+[.,]\d+(\s+\d+[.,]\d+)*\s*", metin) and oranlari_ayikla(metin):
                telegram_gonder("ℹ️ Oranı kaydedebilmem için ilgili <b>seçim mesajına yanıt</b> "
                                "(mesajı basılı tut → Yanıtla) olarak yazman gerekiyor.", msj["message_id"])
            continue

        satirlar = sorted([k for k in defter if k.startswith(event_id + ":")],
                          key=lambda k: MARKET_SIRA.index(defter[k]["market"]))
        if not satirlar:
            continue
        if metin.lower() in ("x", "-", "yok", "oynamadım", "oynamadim", "almadım", "almadim"):
            for k in satirlar:
                defter[k]["oynandi"] = False
                defter[k].pop("benim_oran", None)
            telegram_gonder("👍 Kaydedildi: bu maça bahis alınmadı.", msj["message_id"])
            continue

        oranlar = oranlari_ayikla(metin)
        if not oranlar:
            telegram_gonder("❓ Oran okunamadı. Örnek: <code>2.44</code> "
                            "(oynamadıysan <code>x</code>)", msj["message_id"])
            continue
        if len(oranlar) == 1 and len(satirlar) > 1:
            telegram_gonder(f"❓ Bu seçimde {len(satirlar)} tercih var. Oranları sırayla, "
                            f"boşlukla ayırarak yaz (ör. <code>2.44 1.58</code>).", msj["message_id"])
            continue
        kayit = []
        for k, oran in zip(satirlar, oranlar):
            defter[k]["benim_oran"] = oran
            defter[k]["oynandi"] = True
            if defter[k]["sonuc"] in ("Kazandı", "Kaybetti"):
                kar_hesapla(defter[k])
            kayit.append(f"{html.escape(defter[k]['tercih'])} @ <b>{oran:.2f}</b> "
                         f"(Pinnacle {defter[k]['pinnacle_secim']:.2f})")
        telegram_gonder("✅ Kaydedildi:\n" + "\n".join(kayit), msj["message_id"])
        log(f"  Kullanıcı oranı kaydedildi: {event_id} -> {oranlar}")


def kazandi_mi(market, ev_gol, dep_gol):
    if market == "MS1":
        return ev_gol > dep_gol
    if market == "MS2":
        return dep_gol > ev_gol
    if market == "MSX":
        return ev_gol == dep_gol
    return ev_gol + dep_gol >= 3   # 2.5 Üst


def kar_hesapla(r):
    kazandi = r["sonuc"] == "Kazandı"
    r["kar_pinnacle"] = BAHIS_TL * (r["pinnacle_secim"] - 1) if kazandi else -BAHIS_TL
    if r.get("oynandi", True) and isinstance(r.get("benim_oran"), (int, float)):
        r["kar_benim"] = r["bahis"] * (r["benim_oran"] - 1) if kazandi else -r["bahis"]
    else:
        r.pop("kar_benim", None)


def sonuclari_guncelle(durum, defter, simdi):
    """Bitmiş maçların skorunu çeker; lig başına tek /scores çağrısı (2 kredi)."""
    bekleyen = [r for r in defter.values() if r["sonuc"] == "Bekliyor"
                and simdi - parse_iso(r["baslangic"]) > timedelta(hours=SONUC_BEKLE_SAAT)
                and (not r.get("son_deneme") or simdi - parse_iso(r["son_deneme"]) >
                     timedelta(hours=SONUC_TEKRAR_SAAT))]
    if not bekleyen:
        return
    for sport in sorted({r["sport"] for r in bekleyen}):
        try:
            skorlar = odds_get(f"/sports/{sport}/scores", daysFrom=3, dateFormat="iso") or []
        except requests.RequestException as e:
            log(f"  Skorlar alınamadı ({sport}):", e)
            continue
        skor_map = {s["id"]: s for s in skorlar}
        bitenler = {}
        for r in [r for r in bekleyen if r["sport"] == sport]:
            r["son_deneme"] = iso_z(simdi)
            s = skor_map.get(r["event_id"])
            if not s or not s.get("completed") or not s.get("scores"):
                if simdi - parse_iso(r["baslangic"]) > timedelta(days=3):
                    r["sonuc"] = "Bulunamadı"
                continue
            goller = {x["name"]: int(x["score"]) for x in s["scores"]}
            ev_gol, dep_gol = goller.get(r["ev"]), goller.get(r["dep"])
            if ev_gol is None or dep_gol is None:
                continue
            r["skor"] = f"{ev_gol}-{dep_gol}"
            r["sonuc"] = "Kazandı" if kazandi_mi(r["market"], ev_gol, dep_gol) else "Kaybetti"
            kar_hesapla(r)
            bitenler.setdefault(r["event_id"], []).append(r)

        for event_id, satirlar in bitenler.items():
            sonuc_mesaji_gonder(durum, defter, satirlar)


def sonuc_mesaji_gonder(durum, defter, satirlar):
    r0 = satirlar[0]
    msj = [f"🏁 <b>Maç bitti:</b> {html.escape(r0['ev'])} <b>{r0['skor']}</b> {html.escape(r0['dep'])}", ""]
    for r in satirlar:
        isaret = "✅" if r["sonuc"] == "Kazandı" else "❌"
        msj.append(f"{isaret} {html.escape(r['tercih'])} — {r['sonuc']}")
        if isinstance(r.get("kar_benim"), (int, float)):
            msj.append(f"   Senin oranın {r['benim_oran']:.2f}: <b>{tl(r['kar_benim'])}</b>")
            msj.append(f"   Pinnacle {r['pinnacle_secim']:.2f} ile: {tl(r['kar_pinnacle'])}")
            msj.append(f"   Fark: oran {oran_farki(r):+.1f}% • kâr {tl(kar_farki(r))}")
        elif r.get("oynandi") is False:
            msj.append("   (Bahis alınmadı)")
        else:
            msj.append("   (Oranını yazmadın — bu mesaja yanıt olarak yazarsan eklenir)")
        if not isinstance(r.get("kar_benim"), (int, float)):
            msj.append(f"   Pinnacle {r['pinnacle_secim']:.2f} ile: {tl(r['kar_pinnacle'])}")
    o = ozet(defter)
    msj += [""] + ozet_blogu(o)
    eski_mesaj = next((m for m, e in durum["mesajlar"].items() if e == r0["event_id"]), None)
    try:
        mesaj_id = telegram_gonder("\n".join(msj), int(eski_mesaj) if eski_mesaj else None)
        if mesaj_id:  # sonuç mesajına verilen yanıt da oran olarak kabul edilir
            durum["mesajlar"][str(mesaj_id)] = r0["event_id"]
    except Exception as e:
        log("  Sonuç mesajı gönderilemedi:", e)


# ---------------------------------------------------------------- aşamalar

def asama1_on_kontrol(durum, defter, simdi):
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

        def beklemede(eid):  # oranı henüz yayınlanmamış maçı 3 saatte bir tekrar dene
            t = durum["oransiz"].get(eid)
            return t and simdi - parse_iso(t) < timedelta(hours=3)

        yeni = [m for m in maclar if parse_iso(m["commence_time"]) > simdi
                and m["id"] not in durum["kontrol"] and not beklemede(m["id"])]
        if not yeni:
            continue
        try:
            toplu = lig_oranlari_toplu(lig, sport, simdi, bitis)
        except requests.RequestException as e:
            log("  Oranlar alınamadı:", e)
            hata = True
            continue

        for mac in yeni:
            ad = f"{mac['home_team']} - {mac['away_team']}"
            oranlar = toplu.get(mac["id"], {})
            if not oranlar:
                # Pinnacle henüz oran açmamış olabilir: kontrol edildi sayma, sonra tekrar dene
                if parse_iso(mac["commence_time"]) - simdi > timedelta(minutes=PENCERE_DK):
                    durum["oransiz"][mac["id"]] = iso_z(simdi)
                    log(f"  {ad}: {BOOKMAKER} oranı henüz yok, 3 saat sonra tekrar denenecek.")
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
                    mesaj_id = telegram_gonder(secim_mesaji(secim, simdi))
                except Exception as e:
                    log(f"  {ad}: Telegram'a gönderilemedi:", e)
                    hata = True
                    continue
                durum["secimler"][mac["id"]] = secim
                if mesaj_id:
                    durum["mesajlar"][str(mesaj_id)] = mac["id"]
                defter_ekle(defter, mac["id"], secim)
                log(f"  {ad}: ⭐ seçim bildirimi gönderildi.")

            durum["kontrol"][mac["id"]] = iso_z(simdi)
            json_yaz(STATE_FILE, durum)
            json_yaz(DEFTER_FILE, defter)
    return hata


def asama2_hatirlatma(durum, defter, simdi):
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
            mesaj_id = telegram_gonder(hatirlatma_mesaji(secim, guncel, simdi))
        except Exception as e:
            log(f"  {ad}: hatırlatma gönderilemedi:", e)
            hata = True
            continue
        if mesaj_id:  # hatırlatma mesajına verilen yanıt da oran olarak kabul edilir
            durum["mesajlar"][str(mesaj_id)] = event_id
        secim["hatirlatildi"] = True
        secim["hatirlatma_oranlari"] = guncel
        for e in secim["eslesmeler"]:
            satir = defter.get(f"{event_id}:{e['market']}")
            if satir and e["market"] in guncel:
                satir["pinnacle_son"] = guncel[e["market"]]
        json_yaz(STATE_FILE, durum)
        json_yaz(DEFTER_FILE, defter)
        log(f"  {ad}: ⏰ hatırlatma gönderildi. Güncel: {guncel or 'yok'}")
    return hata


def canlilik_kaydi(durum, simdi):
    son = durum.get("son_canlilik")
    if not son or simdi - parse_iso(son) > timedelta(days=CANLILIK_GUN):
        durum["son_canlilik"] = iso_z(simdi)
        log("Canlılık kaydı güncellendi (60 gün sınırına karşı).")


def eski_secimleri_deftere_aktar(durum, defter):
    """Defterden önceki sürümde yapılmış seçimleri deftere ekler (bir kerelik)."""
    for event_id, secim in durum["secimler"].items():
        if not any(k.startswith(event_id + ":") for k in defter):
            defter_ekle(defter, event_id, secim)
            for e in secim["eslesmeler"]:
                son = (secim.get("hatirlatma_oranlari") or {}).get(e["market"])
                if son:
                    defter[f"{event_id}:{e['market']}"]["pinnacle_son"] = son


def main():
    simdi = datetime.now(timezone.utc)
    defter = json_oku(DEFTER_FILE, {})
    durum = durum_yukle(defter)
    eski_secimleri_deftere_aktar(durum, defter)
    canlilik_kaydi(durum, simdi)
    lig_anahtarlarini_dogrula()

    telegram_yanitlarini_isle(durum, defter)
    hata1 = asama1_on_kontrol(durum, defter, simdi)
    hata2 = asama2_hatirlatma(durum, defter, simdi)
    sonuclari_guncelle(durum, defter, simdi)

    json_yaz(STATE_FILE, durum)
    json_yaz(DEFTER_FILE, defter)
    csv_yaz(defter)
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
