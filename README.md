# Ortaksistem Os Panel

Ortaksistem Os Panel, Linux konsolunda ve SSH terminalinde çalışan Türkçe bir sistem izleme paneli. Canlı İzleme görünümü CPU, RAM, disk ve ağ kullanımını gösterir. Donanım ve Aygıtlar görünümlerinden sistem envanterine, PCI ve USB aygıtlarına ulaşabilirsiniz. GPU ölçümleri sürücünün sunduğu verilerle sınırlıdır.

[Ubuntu ve AlmaLinux kurulum kılavuzu](KURULUM.md)

## Hızlı kurulum

Python 3.9 veya üzeri, Python'ın `curses` modülü ve UTF-8 destekli bir terminal gerekir. Dağıtımınıza uygun bağımlılıkları kurduktan sonra, erişim yetkiniz olan depoyu indirip paneli açın:

```bash
git clone https://github.com/ortaksistem/ortaksistem-linux-monitor.git
cd ortaksistem-linux-monitor
sudo bash install.sh --system
os
```

Yalnızca kendi hesabınıza kurmak için `bash install.sh` ve ardından `~/.local/bin/os` çalıştırın. `~/.local/bin` arama yolundaysa sonraki oturumlarda `os` yeterlidir. Kaynak dizinden doğrudan `python3 monitor.py` ile, AlmaLinux 8.10’da `python3.11 monitor.py` ile çalıştırabilirsiniz.

## Ekranlar ve tuşlar

| Tuş | İşlem |
| --- | --- |
| `1` | Canlı İzleme ekranını sabitler |
| `2` | Donanım ekranını sabitler |
| `3` | Aygıtlar ekranını sabitler |
| `4` | Otomatik döngüye döner |
| `Tab` | Sonraki ekranı açar ve sabitler |
| `↑` / `↓` veya `Page Up` / `Page Down` | Donanım ve Aygıtlar listelerini kaydırır |
| `Q` | Paneli kapatır |

Panel otomatik modda açılır. Canlı İzleme 30 saniye, Donanım ve Aygıtlar 15’er saniye görünür. Sayfalar doğrudan değişir. Tam grafik düzeni için en az 132 sütun × 64 satıra, dar terminalde kaydırılabilir görünüm için yaklaşık 80 sütun × 24 satıra yer ayırın.

## Donanım envanteri

Panel bulunduğu sistemde okuyabildiği donanım bilgilerini gösterir. İsteğe bağlı envanter araçları arasında PCI ve USB aygıtları için `lspci` ve `lsusb`, DMI için `dmidecode`, diskler için `lsblk` ve Secure Boot için `mokutil` bulunur. NVIDIA ölçümleri için çalışan sürücü ve `nvidia-smi` gerekir.

Belirli bir envanter anını dosyaya kaydetmek için:

```bash
state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/ortaksistem-monitor"
mkdir -p "$state_dir"
ortaksistem-hardware-inventory --output "$state_dir/inventory.json"
os
```

Başka bir konumdaki dosyayı kullanmak için `ORTAKSISTEM_HARDWARE_DATA` değişkenini verin. Cihaz seri numaraları ancak `ortaksistem-hardware-inventory --include-serials` ile açıkça seçildiğinde üretilir. Panel bunları yalnızca kullanıcıya özel izinleri olan dosyadan gösterir. Seri numarası içeren envanterleri ve ekran görüntülerini yerel tutun. Üreticinin bildirmediği veya oturumun okuyamadığı değerler **Bildirilmedi** olarak görünür.
