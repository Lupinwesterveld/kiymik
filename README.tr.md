# kıymık

**Uzun videonu kendi bilgisayarında dikey Shorts'a çevir.** Tek komutla hareketli anları bulur, duraklamalardan keser, 9:16 yapar ve kelime kelime altyazı ekler.

[English](README.md)

![Solda yatay bir roket kalkış videosu ve ses grafiğinde seçilen an. Sağda kıymık'ın bundan yaptığı altyazılı dikey klip.](docs/demo.gif)

- **Ücretsiz ve gizli.** Hesap, API anahtarı, filigran yok. Videon hiçbir yere yüklenmez.
- **Küçük.** Tek Python dosyası ve ffmpeg; başka zorunlu paket yok.
- **Paylaşıma hazır.** 1080×1920, 30 fps; sesi YouTube Shorts, Reels ve TikTok için dengelenmiş.

## Kurulum

[Python 3.9+](https://www.python.org/downloads/) ve [ffmpeg](https://ffmpeg.org/download.html) gerekiyor.

```bash
pip install "kiymik[captions] @ git+https://github.com/Lupinwesterveld/kiymik"
```

Otomatik altyazı istemiyorsan `[captions]` kısmını sil. Altyazılı ilk çalıştırmada konuşma modeli iner; sonrasında internetsiz çalışır.

## Kullanım

```bash
kiymik podcast.mp4
```

`shorts` klasöründe yaklaşık 30 saniyelik üç klip oluşur.

| Ne istiyorum? | Komut |
|---|---|
| Yaklaşık 45 saniyelik 5 klip | `kiymik video.mp4 -n 5 -l 45` |
| Önce seçilen anları görmek | `kiymik video.mp4 --plan` |
| Kendi seçtiğim yeri kesmek | `kiymik video.mp4 --start 1:23 --end 1:50` |
| Bütün ekranı doldurmak | `kiymik video.mp4 --layout crop --focus 0.3` |
| Konuşmada kısılan müzik eklemek | `kiymik video.mp4 --music sarki.mp3` |
| Kendi altyazımı kullanmak | `kiymik video.mp4 --srt altyazi.srt` |
| Vurgu rengini değiştirmek | `kiymik video.mp4 --color "#4ADE80"` |

Bütün seçenekler için: `kiymik --help`. Mesajlar Türkçe sistemde Türkçe çıkar; elle seçmek için `--ui tr`.

## Anları nasıl seçiyor?

Her yarım saniyede ses seviyesini ölçer, sahne değişimlerini bulur. Videonun geneline göre yüksek sesli, hareketli, güçlü başlayan ve sahnesi değişen yerler daha çok puan alır. Uzun sessizlikler puanı düşürür. Sonra kesim noktaları, varsa yakındaki bir duraklamaya kayar.

Konuşulanı anlamaz. Sessiz söylenmiş harika bir cümleyi kaçırabilir; `--plan` ile bak, daha iyisini biliyorsan `--start` ve `--end` kullan.

`--layout crop` görüntünün sabit bir yerini tutar, yüz takip etmez.

## Katkı

Türkçe ya da İngilizce hata bildirimi ve katkılara açık. Testler:

```bash
python -m unittest discover -s tests
```

## Lisans

[MIT](LICENSE). Ribrat Game Studio yapımı.
