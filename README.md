# burhJ'nin Seçimleri — Telegram Bildirim Botu

Sitedeki 13 kurala (Lig × Market × Oran Bandı) uyan maçlar için, maça **~1 saat kala** Telegram'a mesaj atar.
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
- `/events` ucuyla 5 ligin önümüzdeki 75 dk içindeki maçlarını bulur (bu uç **kredi harcamaz**).
- Sadece bu maçların Pinnacle oranını çeker: maç başına **1 kredi**, Süper Lig'de (2.5 Üst kuralı yüzünden) **2 kredi**.
- Her maça yalnızca bir kez bakar, sonucu `state/durum.json`'a yazar → aynı maç iki kez bildirilmez.
- Haftada ~60 maç ≈ ayda **250–300 kredi**. Ücretsiz plan 500 kredi; aynı anahtarı site de kullanıyorsa toplamı göz önünde tut.

## Örnek mesaj
```
⏰ Maç yaklaşıyor — burhJ'nin Seçimleri

⚽ Amed SK vs Goztepe
🏆 Süper Lig
🕗 18.12.2026 20:00 (TSİ) — 68 dk sonra

🎯 MS 1 • Amed SK — 2.25
   ⭐ Süper Lig • MS 1 (Ev) • 2.25-2.35
```

## Kuralları değiştirmek
`bot.py` içindeki `KURALLAR` listesini düzenle. Yeni bir lig eklersen `LIGLER` sözlüğüne de The Odds API anahtarını yaz
(liste: `https://api.the-odds-api.com/v4/sports?apiKey=ANAHTAR` — bu çağrı da kredi harcamaz).

## Bilinmesi gerekenler
- Oran **maça ~1 saat kala** kontrol edilir. Sitede gün önceden bantta görünen bir maçın oranı o arada bant dışına çıktıysa bildirim gelmez (bu bilinçli: bildirim anındaki oran kurala uyuyor demektir).
- Bant sınırı: alt sınır dahil, üst hariç (2.25 → 2.25-2.35). Sitedeki hesap farklıysa `bantta_mi` fonksiyonunu değiştir.
- 60 gün boyunca depoda hiç commit olmazsa GitHub zamanlanmış görevleri durdurur; sezon boyunca bot zaten durum dosyasını commit'lediği için sorun olmaz, uzun aradan sonra Actions sekmesinden tekrar etkinleştirmen yeterli.
