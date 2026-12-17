# TMS 29 geçişi ve 2010–2026 deneyi

17 Aralık 2026. Amaç, henüz açıklanmayan tek çeyrek hasılat ve net kâr ile dönem sonu toplam varlık ve özkaynağı tahmin etmek. Yıllık toplam ayrı bir bilgidir. 30 şirketin 2010Q1–2026Q3 arası 2.010 raporu elde edildi. 2026Q4 dönem kapanıp raporlar yayımlandığında eklenebilir. [Pilot kalite özeti](../../data/pilot/quality/summary.json) her üretimin fiilî kapsamını belirtir.

## 17 Aralık üretimi

- [Gözlem tablosu](../../data/pilot/bist_bilanco_tahmini_2010_2026.csv) 2.010 × 169, [eğitim matrisi](../../data/pilot/training_matrix.csv) 8.040 × 140. 690 yeni raporun bildirim numaraları katalogla eşleşti. 36 tarihsel satırda seçilen sürüm daha geç. 2023Q4 için 30 şirketin tamamında yıllık hasılat, yıllık kâr ve iki bilanço hedefi mevcut. Doğrulanmış tek çeyrek hasılat ve kâr bulunmadı.
- 2023Q4’ten itibaren 360 raporun 37’sinde TMS 29, 6’sında dövizden çevrim kaydı var. [317 raporun dipnotları](../../data/pilot/quality/basis_review.csv) bekliyor. 87 satırda T01 ve T07 çeyreği eksik. 218 T01 ve 227 T07 kontrolü açık. Kategoriler örtüşebilir. [Uygun etiket sayıları](../../data/pilot/quality/eligible_counts.csv) yıl ve ufka göre ayrı verilir.
- Ham USD/EUR gözlemleri 17 Aralık 2026’ya, M04 Ekim ve M05 Kasım 2026’ya ulaşıyor. TCMB TÜFE sayfasının yerel kopyası Ekim’de bitiyor. Düzey veri setinin Kasım gözlemi bundan ayrı. M03 Ağustos 2023, M06 Kasım 2023 sonrasında boş. Son değer geleceğe sınırsız taşınmaz.

## Hangi tutarların anlamı değişiyor?

[IAS 29](https://www.ifrs.org/issued-standards/list-of-standards/ias-29-financial-reporting-in-hyperinflationary-economies/) ve [KGK rehberi](https://www.kgk.gov.tr/ContentAssignmentDetail/5079/Enflasyon-Muhasebesi-Uygulama-Rehberinin-Gu%CC%88ncellenmesi) uyarınca TMS 29 kapsamındaki cari ve karşılaştırmalı tutarlar rapor sonu satın alma gücüne getirilir. [ASELS 2023 dipnotu](https://wwwcdn.aselsan.com/api/file/ASELSAN_SPK_RAPORU_31.12.2023.pdf#page=17) geçiş tarihini açıklar. TRY sunumu tek başına kanıt sayılmaz. Örneğin [THY 2026Q3](https://investor.turkishairlines.com/documents/cons_tlthyaoeylul_2026.pdf#page=10) için geçerli para birimi USD.

| Kalem | Eski tabloyu yaklaşık düzeltmenin sınırı |
|---|---|
| T08 nakit, T09 parasal alacaklar, T12 finansal borçlar ve parasal ticari borçlar | Kapanıştaki parasal bakiye zaten o günün birimidir. Zamanlar arası reel ölçek için kapanış endeksi kullanılabilir. Net parasal sonuç için dönem içi hareket gerekir. |
| T10 stoklar, F15 maddi duran varlık, CAPEX, amortisman, F18 avanslar | Alım ve ödeme tarihleri, stok devirleri, değerleme ve sözleşme ayrıntıları olmadan yeniden kurulum güvenilmez. |
| T01 satışlar, T02 maliyet, T03 brüt kâr, T04 faaliyet kârı, F16 giderler | Aylık satış dağılımı bilinmediğinde eşit ay yaklaşımı yalnız yaklaşık girdidir. Maliyet ve amortisman farklı tarihlerden taşındığı için marj da değişebilir. |
| T05 finansman, T06 vergi, T07 net kâr, HBK | Parasal kazanç/kayıp, ertelenmiş vergi ve pay sayısı ayrıca gerekir. Net kâr işaret değiştirebilir. Toplam ve ana ortaklık korunur. |
| T11 varlık, T13 yükümlülük, T14 özkaynak | Parasal ve parasal olmayan alt kalemler farklı davranır. Dönem sonu deflatörü ölçeğe yardım eder. Özkaynak katkı tarihleri ve birikmiş sonuç ayrıca gerekir. |
| T15–T17 nakit akışı | Uyumlu satın alma gücü gerekir. Nakit üzerindeki enflasyon etkisi ile gelir tablosu parasal pozisyon sonucu ayrı tutulur. |

## Tek çeyrek kuralı

1. Raporun açıkça o üç aya ait satırı varsa sıfır dahil korunur. Q1 için YTD doğrudan çeyrektir.
2. Aynı şirket, yıl, ardışık çeyrek, konsolidasyon, sunum ve geçerli para birimi ile muhasebe rejimi kontrol edilir. Nominal dönemde fark alınabilir. TMS 29 için önceki YTD önce yeni satın alma gücüne taşınır. Formül `YTD(t) − YTD(t−1) × TÜFE(t)/TÜFE(t−1)`. Açıklananla fark iki raporlama birimini aşarsa beş ondalıklı katsayı hem satış hem kârı aynı anda uzlaştırdığı takdirde bu hassasiyet kaydedilir. Diğer farklar incelemeye alınır. Bu eşik tarama içindir.
3. Eski dokuz ay ile düzeltilmiş yıl sonu arasındaki fark kullanılamaz. Doğrulanmış üç ay yoksa çeyrek boş, yıllık YTD ve dönem sonu stokları kalır. Aynı kontrol nakit akışlarına da uygulanır. Uyuşmazlıklar hem hedef hem ilgili gecikmelerde maskelenir.
4. Geçiş öncesi nominal varsayımı geçmiş projenin sözleşmesidir. 2023Q4 ve sonrası için [bildirim bazlı kanıt](../../data/report_basis.json) yoksa rejim bilinmiyor. Doğrudan hücreler saklanır, otomatik fark ve eğitim kapalıdır. Çevrilmiş tablolara otomatik Türk TÜFE’si uygulanmaz. Her raporun ilk açıklanma zamanı ayrı incelenir.

[ASELS altı ay](https://wwwcdn.aselsan.com/api/file/06_2024_TR.pdf) ve [dokuz ay](https://cdn.aselsan.com/aselsanweb-prod/documents/investor-relations/reports/tr/report-09-2024-2024-tr.pdf#page=6) için 2024Q3 hasılatı bin TL cinsinden düz farkla 24.997.278 çıkar. 60.715.973 − 35.718.695 × 2.526,16 / 2.319,29 sonucu açıklanan 21.811.334 ile yuvarlama içinde uyuşur. [BİM](https://www.bim.com.tr/DonemselFinansalSonuclar/2024/9%20Ayl%C4%B1k%20Sonu%C3%A7lar.pdf#page=5) de uyuşur. [Tüpraş](https://www.tupras.com.tr/assets/uploads/finansal-rapor/tupras-konsolide-spk-30092024.pdf#page=4) için tam katsayıyla yaklaşık 1.703 bin TL fark çıktı. [Dipnottaki hassasiyetle](https://www.tupras.com.tr/assets/uploads/finansal-rapor/tupras-konsolide-spk-30092024.pdf#page=9) 1,08920 kullanıldığında satış farkı 308 TL, kâr farkı 1.928 TL oldu. Açıklanan 196.222.650 bin TL korundu. Aynı hesap 2025–26 ASELS için de iki kalemi uzlaştırdı. Bu gözlem doğrudan üç ayı olmayan raporun katsayısını değiştirmez.

## 2023Q3 orijinal ve 2024Q3 karşılaştırmalı

`scripts/compare_tms29.py` gerçek KAP hücrelerini tarih ve etiketle seçer. Üç aylık nominal tutar eşit aylara bölünerek Eylül 2024 satın alma gücüne getirilir. Referans, 2024 raporundaki 2023 üç aylık karşılaştırmasıdır. [Tutarlar, iki yayın zamanı ve bildirim numaraları](../../data/quality/tms29_comparison_2023q3.csv). Bu çalışma geriye dönüktür. Sonradan öğrenilen karşılaştırmalar eğitim girdisi olamaz.

| Şirket | Hasılat mutlak yüzde hatası | Net kâr mutlak yüzde hatası |
|---|---:|---:|
| ASELS | 29,863 | 166,411 |
| BIMAS | 2,170 | 19,296 |
| FROTO | 0,226 | 2,776 |
| TUPRS | 0,511 | 240,373 |
| ZOREN | 26,417 | 110,656 |

[ZOREN ilk raporu](https://www.kap.org.tr/tr/Bildirim/1215211) 157.741.000 TL kâr, [karşılaştırması](https://www.kap.org.tr/tr/Bildirim/1356593) 2.351.570.000 TL zarar gösterir. Salt çarpan bunu üretemez. Beş şirket ve bir çeyrekle genelleme yapılamaz. Bu farklar faaliyet kapsamı, yeniden sınıflandırma, diğer düzeltmeler ve ay içi dağılımı da içerebilir. Model başarısını bu yüzde hatalarla ölçmüyoruz.

## Mevcut ve yeni CSV örneği

| Satır | Önceki | Güncel |
|---|---|---|
| TTRAK 2018Q3 | 3.061.821.781 TL satış, 216.687.564 TL kâr | [Şirket raporunda](https://www.turktraktor.com.tr/TurkTraktor/media/Images/yatirimci-iliskileri/finansal-sonuclar/bagimsiz-denetim-ve-ara-donem-faaliyet-raporlari/bagimsiz-denetim-raporlari/2018/30-09-2018-BAGIMSIZ-DENETIM-RAPORU.pdf#page=5) doğrulanan 876.152.295 TL satış ve 29.176.025 TL kâr. Eski sütun karşılaştırmalı dokuz aydı. |
| CEMTS 2011Q4 | Kapsam kontrolsüz YTD farkı | Tek çeyrek satış ve kâr boş. Yıllık 229.552.826 TL satış, 23.754.411 TL kâr korunur. |
| TTRAK 2018Q4, 31 Aralık kesimi | Gecikmeli TL ve oranlar | Son ölçek 3.138.264.205 TL, log reel aktif 20,5038, log reel satış 19,2769, reel yıllık satış değişimi −%27,24. Açıklanacak satış hedefi 907.944.528 TL, ölçeklenmiş değeri 0,289314. |

## Eğitim ve sızıntı sınırları

- Her şirket için dört ayrı kesim var. İlk ikisi çeyrek başlangıcı +30/+60 gün, diğerleri dönem sonu ve dönem sonu +30 gündür. Hedef raporun bilinen en erken yayımı kesimde veya öncesindeyse tahmin dışıdır. En erken bilinen tarih, seçilen tutarın ilk sürüm olduğunu tek başına kanıtlamaz.
- Girdiler geçmiş dönemden, kaynak, düzeltme, rejim kanıtı ve gerekiyorsa TÜFE yayımlandıktan sonra gelir. Rejim geçmişteki son bilinen rapora aittir. [Değişkenlerin hesaplanması ve hedef maskeleri](DEGISKEN_DURUMU_VE_EKSIKLER.md#modele-verilecek-adaylar) ayrı tabloda yer alır. Karşılaştırmalı sürüm, hedef rejimi, hedef tutarları, hedefe ait kalite ve tarih alanları özellik olamaz. Eğitim etiketleri de test kesiminden önce yayımlanmış olmalıdır.
- [TÜFE düzeyleri](../../data/external/cpi_levels.csv) 2010 Ocak–2026 Kasım, 203 gözlem. 2025=100 serisi Aralık 2025 ortak ayıyla 2003=100 düzeyine bağlanır (3.513,87 / 110,39). Kaynaklar satırda. Eksik yayın saati için sonraki ay sonu varsayımı kullanılır. Tarihsel sürümler ve gecikmeli makro değerler tam doğrulanmadı. Aylık YoY tek başına düzey değildir.
- Ham TL denetim ve kıyas içindir. Standardizasyon enflasyon düzeltmesi sağlamaz. Sadece dikey oranlar ölçek bilgisini kaybeder. Pozitif reel aktif ve satış logları, oranlar, uyumlu geçmişte reel çeyreklik/yıllık satış büyümesi, rejim ve stok/parasal maruziyet etkileşimleri birlikte sınanır. Net parasal pozisyon vekili tüm bilanço kalemlerini kapsamaz. Büyüme, sıfır veya negatif bazda üretilmez.
- S son bilinen pozitif toplam aktiftir. T01 satış, T07 kâr ve T14 özkaynak için y/S, tersinde S×z kullanılır. Negatif kâr ve özkaynak korunur. T11 pozitif aktif için log(y/S), tersinde S×exp(z) kullanılır. S yoksa tahmin dışıdır. Hedef dönem TÜFE’si veya satış tutarı ters dönüşüme gerekmez. Yüzde değişim kârda sıfır ve işaret değişiminde kararsızdır. T01 için pozitif bazlı mevsimsel değişim, T07/T14 için ölçekli fark alternatiflerdir.
- 2010–2020 matrisinde sırasıyla +30/+60/dönem sonu/+120 kesimlerinde T01 için 1.203/1.220/1.222/1.042, T07 için 1.195/1.212/1.214/1.037, T11 ve T14 için ayrı ayrı 1.248/1.267/1.269/1.088 uygun etiket vardır. Model kıyasının ortak örneklemi daha dardır.

## Deney ve kaynaklar

[Pesaran ve Timmermann](https://www.sciencedirect.com/science/article/pii/S0304407606000418) yapısal kırılmada eski veriyi tutmanın yanlılık ve varyans dengesine bağlı olduğunu gösterir. [Kirkulak ve Balsarı](https://users.metu.edu.tr/mugan/Kirkulak%20and%20Balsari%202009%20value%20rel%20of%20inf%20adj%20eq%20and%20inc%20turkey.pdf) Türkiye’de enflasyon düzeltmesinin oranlara ve bilgi içeriğine etkisini inceler. [Kesitsel kâr tahmini çalışması](https://link.springer.com/article/10.1007/s11156-020-00902-z) şirketler arası bilgi kullanımına örnektir. Bu sonuçlar projede ölçülmüş performans değildir.

İlk deneme son bilinen değer, geçen yılın aynı çeyreği ve ortak şirket havuzunda Ridge ile yapılır. Ham düzey, oranlarla ölçekli hedef ve birleşik girdiler aynı test satırlarında kıyaslanır. Medyan ve standardizasyon her adımın eğitim bölümünde öğrenilir. Eksik hedef doldurulmaz. TL MAE, geçmiş aktife göre MAE ve mevsimsel kıyasa göre kazanım raporlanır. İsteğe bağlı sığ orman için scikit-learn gerekir. 2020 denemesi yalnız betik kontrolüdür.

[2025 keşif çıktısı](../../data/pilot/quality/diagnostic_2025.csv) için dönem sonu ortak örneklemi 12 gözlemdir. Her satırda mutlak TL hatası geçmişteki son pozitif aktife bölündü, sonra ortalaması alındı. Düşük değer iyidir. Hücreler yüzde olarak doğruluk göstermez.

| Yöntem | T01 | T07 | T11 | T14 |
|---|---:|---:|---:|---:|
| Son bilinen | 0,0599 | 0,0115 | 0,1137 | 0,0583 |
| Geçen yıl | 0,0855 | 0,0077 | 0,3453 | 0,1915 |
| Ham TL Ridge | 0,0545 | 0,0086 | 0,0731 | 0,0308 |
| Oran Ridge | 0,1755 | 0,0143 | 0,0720 | 0,0346 |
| Birleşik Ridge | 0,0828 | 0,0123 | 0,0758 | 0,0307 |

Oranlara büyüklük, büyüme ve rejim özellikleri eklendiğinde hasılat hatası küçüldü. Ham TL modeli bu küçük örnekte hasılatta daha düşük hata verdi. Kârda mevsimsel kıyas öndeydi. Seçilmiş üç şirketin dört çeyreğiyle genelleme veya anlamlı üstünlük iddiası kurulamaz. Ham ve ölçekli koşullar hem girdiyi hem hedefi değiştirir. Sonraki deneyde bunları tek tek değiştirerek katkı ayrıştırılmalı.

Kapsam tamamlandığında 2024–2025 ilerleyen doğrulama, 2026 son test olarak ayrılmalı. Değişmeyen model ve özelliklerle tüm geçmiş, yakın pencere, azalan zaman ağırlıkları ve ayrı rejimler karşılaştırılmalı. Yeni rejim başına az çeyrek düşer. Şirket başına ayrı model veya tek tarih üzerinden kazanan ilan etmek risklidir. Hatalar hedef, ufuk, rejim ve şirket büyüklüğüyle ayrılmalı. 2023Q4 geçişi ayrıca raporlanmalı.

## Çalıştırma ve sıradaki işler

Repo içinde aşağıdaki komutlar kullanılır. İndirme ayrı çalışır. Ağ kapalıysa önbellek üzerinden üretim mümkündür.

```bash
.venv/bin/python -B scripts/download_data.py --check
.venv/bin/python -B scripts/download_data.py
.venv/bin/python -B scripts/parse_and_build_dataset.py
.venv/bin/python -B scripts/build_training_matrix.py
.venv/bin/python -B scripts/audit_dataset.py --matrix data/training_matrix_pit_2010_2020.csv
.venv/bin/python -B scripts/build_pilot.py
.venv/bin/python -B scripts/compare_tms29.py
.venv/bin/python -B scripts/evaluate_transformations.py data/training_matrix_pit_2010_2020.csv --test-year 2020
.venv/bin/python -B scripts/evaluate_transformations.py data/pilot/training_matrix.csv --test-year 2025 --output data/pilot/quality/diagnostic_2025.csv
```

KAP için `--source kap`, dış seriler için `--source macro` seçilebilir. Tam şirket grupları atlanır. Kataloglar ayrı saklanır. Hız sınırlamasında Retry-After ve artan bekleme uygulanır. 2010–2020 sürümü ve pilotun ayrı manifestleri vardır. Girdi değişince ikisi de yeniden üretilmelidir. Denetim çıkışı 2 açık inceleme, 1 üretim hatasıdır.

Öncelik rejimi bilinmeyen bildirimlerin dipnotlarını doğrulamak, ilk sürüm ile düzeltmeleri ayırmak, eski 71 incelemenin kalan 66’sını ve yeni kapsam farklarını kapatmak, kur/faiz/sanayi üretimi kesintilerini ve yayın tarihlerini tamamlamaktır. Pilotun dolu satır sayısı eğitim örneklemi değildir. 2026Q4 için indirme ve pilot bitiş çeyreği 4 yapılmalı, 2027 bildirim kataloğu ve eksik endeks ayları eklenmelidir.
