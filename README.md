# burhJ'nin Seçimleri — Telegram Bildirim Botu

Sitedeki 13 kurala (Lig × Market × Oran Bandı) uyan maçları **~36 saat kala** Telegram'dan bildirir, **~1 saat kala** da güncel oranla hatırlatır.
GitHub Actions üzerinde 10 dakikada bir, ücretsiz çalışır; bilgisayarının açık olması gerekmez.

## Kurulum (yaklaşık 10 dakika)

### 1. Telegram botunu oluştur
1. Telegram'da **@BotFather**'a yaz → `/newbot` → isim ver.
2. Verdiği **token**'ı kaydet (`123456:ABC-...` gibi).
3. Kendi botunu aç, **Start**'a bas ve bir mesaj yaz (bot sana ancak sen ona önce yazdıysan mesaj atabilir).

### 2. Chat ID'ni bul
Tarayıcıda şunu aç (TOKEN yerine kendi token'ın):
```
https://api.telegram.org/botTOKEN/getUpdates
```
Çıkan JSON'da `"chat":{"id": 123456789 ...}` kısmındaki sayı senin **chat ID**'n.
Bir gruba/kanala göndermek istersen botu oraya ekle; grup id'leri `-100...` ile başlar.

### 3. GitHub deposunu oluştur
1. Yeni bir depo aç (ör. `bahis-bildirim`). **Public** olursa Actions dakikaları sınırsız ve ücretsizdir.
   Private istersen `bildirim.yml` içindeki cron'u `*/30` yap ve `PENCERE_DK`'yı 90'a çıkar (aylık 2000 dk sınırı yüzünden).
2. Bu klasördeki dosyaları olduğu gibi yükle (`.github/workflows/bildirim.yml` dahil).
3. **Settings → Secrets and variables → Actions → New repository secret** ile üç secret ekle:

| Ad | Değer |
|---|---|
| `ODDS_API_KEY` | Sitede kullandığın The Odds API anahtarı |
| `TELEGRAM_BOT_TOKEN` | BotFather'dan aldığın token |
| `TELEGRAM_CHAT_ID` | 2. adımdaki sayı |

Anahtarlar secret olarak saklanır; depo public olsa bile görünmez.

### 4. Dene
**Actions → Mac Bildirimi → Run workflow** → "test" kutusunu işaretle → çalıştır.
Telegram'a "✅ Bildirim botu çalışıyor" mesajı gelmeli. Sonrası otomatik.

## Nasıl çalışır?
Bot iki aşamalı çalışır:

1. **Ön kontrol (maça ~36 saat kala):** Maçın Pinnacle oranını çeker ve 13 kuralla karşılaştırır. Eşleşirse "⭐ Yeni seçim" mesajı atar ve o anki oranı kaydeder.
   Backtest verisi (football-data `PSH/PSA`, `P>2.5`) kapanıştan 1–2 gün önceki oranlar olduğu için kontrol bu zamana denk getirildi.
2. **Hatırlatma (maça ~1 saat kala):** Seçilen maçların güncel oranını tekrar çeker. "Seçim anı → şimdi" karşılaştırmasıyla ve oranın hâlâ bantta olup olmadığı bilgisiyle hatırlatma atar.

- `/events` ucu **kredi harcamaz**. Her maçın oranı bir kez çekilir: maç başına **1 kredi**, Süper Lig'de **2 kredi**. Seçilen maçlar için hatırlatmada bir kez daha çekilir.
- Durum `state/durum.json`'da tutulur, böylece aynı mesaj iki kez gelmez.
- Ayarlar ortam değişkenleriyle değiştirilebilir: `ON_KONTROL_SAAT` (varsayılan 36), `PENCERE_DK` (varsayılan 75).

## Örnek mesajlar
```
⭐ Yeni seçim — burhJ'nin Seçimleri

⚽ Amed SK vs Goztepe
🏆 Süper Lig
🕗 18.12.2026 20:00 (TSİ) — 30 sa 0 dk sonra

🎯 MS 1 • Amed SK — 2.25
   ⭐ Süper Lig • MS 1 (Ev) • 2.25-2.35

🔔 Maça ~1 saat kala güncel oranla tekrar hatırlatacağım.
```
```
⏰ Maç yaklaşıyor — burhJ'nin Seçimleri

⚽ Amed SK vs Goztepe
🏆 Süper Lig
🕗 18.12.2026 20:00 (TSİ) — 70 dk sonra

🎯 MS 1 • Amed SK
   Seçim anı: 2.25 → Şimdi: 2.38 (▲ +5.8%)
   ⚠️ Bant dışına çıktı (2.25-2.35)
```

## Bahis defteri (state/bahisler.csv)
Her seçim otomatik olarak `state/bahisler.csv` tablosuna eklenir. GitHub'da dosyaya tıklayınca tablo olarak görünür, **Download raw file** ile Excel'e indirilebilir.

- **Kendi oranını girmek:** Telegram'da seçim mesajına (veya hatırlatma / sonuç mesajına) **yanıt** olarak oranı yaz: `2.44`. İki tercih varsa sırayla: `2.44 1.58`. Oynamadıysan: `x`. Bot "✅ Kaydedildi" diye cevap verir (en geç 10 dk içinde).
- **Sonuçlar:** Maç bittikten ~2.5 saat sonra skor çekilir, kâr/zarar hem senin oranınla hem Pinnacle oranıyla hesaplanır ve Telegram'a toplam ROI ile birlikte gönderilir.
- Bahis tutarı varsayılan 100 TL (`BAHIS_TL` ile değiştirilebilir).
- Sonuç sorgusu lig başına 2 kredi harcar; aynı ligdeki bitmiş maçlar tek sorguda toplanır.

## Kuralları değiştirmek
`bot.py` içindeki `KURALLAR` listesini düzenle. Yeni bir lig eklersen `LIGLER` sözlüğüne de The Odds API anahtarını yaz
(liste: `https://api.the-odds-api.com/v4/sports?apiKey=ANAHTAR` — bu çağrı da kredi harcamaz).

## Bilinmesi gerekenler
- Bant sınırı: alt sınır dahil, üst hariç (2.25 → 2.25-2.35). Sitedeki hesap farklıysa `bantta_mi` fonksiyonunu değiştir.
- 60 gün boyunca depoda hiç commit olmazsa GitHub zamanlanmış görevleri durdurur; sezon boyunca bot zaten durum dosyasını commit'lediği için sorun olmaz, uzun aradan sonra Actions sekmesinden tekrar etkinleştirmen yeterli.
