# Ortaksistem Os Panel

Ortaksistem Os Panel, Linux konsolunda ve SSH terminalinde çalışan Türkçe bir sistem izleme paneli. Sistem kaynaklarını, donanımı, aygıtları, sağlık sinyallerini ve açıkça yapılandırdığınız sunucuları izleyebilirsiniz.

[Ubuntu kurulumu](KURULUM.md#ubuntu-kurulumu) · [AlmaLinux kurulumu](KURULUM.md#almalinux-kurulumu) · [CentOS Stream kurulumu](KURULUM.md#centos-stream-kurulumu)

## Hızlı kurulum

Komutları Ubuntu, Debian, AlmaLinux veya CentOS Stream terminalinde sırayla çalıştırın. İlk kurulumda [Ubuntu](KURULUM.md#ubuntu-kurulumu), [AlmaLinux](KURULUM.md#almalinux-kurulumu) veya [CentOS Stream](KURULUM.md#centos-stream-kurulumu) için gerekli paketleri kurun.

### 1. Depoyu indirin

Yalnız ilk kurulumda çalıştırın. GitHub hesabı gerekmez.

```bash
cd "$HOME"
git clone https://github.com/ortaksistem/ortaksistem-linux-monitor.git
```

`ortaksistem-linux-monitor` klasörü zaten varsa **2. adımdan** devam edin. Git kullanmıyorsanız [ZIP dosyasını indirin](https://github.com/ortaksistem/ortaksistem-linux-monitor/archive/refs/heads/main.zip) ve arşivi açın.

### 2. İndirdiğiniz klasöre geçin

```bash
cd "$HOME/ortaksistem-linux-monitor"
```

ZIP ile indirdiyseniz açılan `ortaksistem-linux-monitor-main` klasörüne geçin.

### 3. Paneli kurun

Root oturumunda (`[root@sunucu ~]#`):

```bash
bash install.sh --system
```

Normal kullanıcı oturumunda sistem geneline kurmak için `sudo bash install.sh --system` çalıştırın. Yönetici yetkiniz yoksa `bash install.sh` ile yalnız kendi hesabınıza kurun.

### 4. Paneli açın

```bash
os
```

Yalnız kendi hesabınıza kurduysanız `"$HOME/.local/bin/os"` kullanın. Panelden çıkmak için `Q` tuşuna basın.

`os: command not found` görürseniz **3. adıma** dönün. [Ayrıntılı kurulum ve sorun giderme kılavuzu](KURULUM.md)

## Otomatik güncelleme

Systemd kullanan sunucularda panel klasöründen otomatik güncellemeyi açabilirsiniz:

```bash
sudo bash install.sh --system --auto-update
```

Zamanlayıcı GitHub’daki yeni imzalı panel sürümlerini günde bir kez denetler. Açık paneller çıkıp yeniden açıldığında yeni sürümü kullanır. [Etkinleştirme, kontrol ve kapatma adımları](KURULUM.md#otomatik-güncelleme)

## Ekran görüntüleri

### Canlı İzleme

[![1. Canlı İzleme ekranı](docs/screenshots/01-canli-izleme.png)](docs/screenshots/01-canli-izleme.png)

| 2. Donanım Bilgileri | 3. Aygıtlar |
| --- | --- |
| [![2. Donanım Bilgileri ekranı](docs/screenshots/02-donanim.png)](docs/screenshots/02-donanim.png) | [![3. Aygıtlar ekranı](docs/screenshots/03-aygitlar.png)](docs/screenshots/03-aygitlar.png) |

| 4. Sağlık ve Uyarılar | 5. Kaynak Geçmişi |
| --- | --- |
| [![4. Sağlık ve Uyarılar ekranı](docs/screenshots/04-saglik.png)](docs/screenshots/04-saglik.png) | [![5. Kaynak Geçmişi ekranı](docs/screenshots/05-kaynak-gecmisi.png)](docs/screenshots/05-kaynak-gecmisi.png) |

| 6. Sunucular | 7. Paket Güncellemeleri |
| --- | --- |
| [![6. Sunucular ekranı](docs/screenshots/06-sunucular.png)](docs/screenshots/06-sunucular.png) | [![7. Paket Güncellemeleri ekranı](docs/screenshots/07-paket-guncellemeleri.png)](docs/screenshots/07-paket-guncellemeleri.png) |

| 8. Servisler ve Yedekler | 9. Yerel Rapor |
| --- | --- |
| [![8. Servisler ve Yedekler ekranı](docs/screenshots/08-servisler-ve-yedekler.png)](docs/screenshots/08-servisler-ve-yedekler.png) | [![9. Yerel Rapor ekranı](docs/screenshots/09-yerel-rapor.png)](docs/screenshots/09-yerel-rapor.png) |

Özel tanımlayıcılar ekran görüntülerinden çıkarıldı.

## Görünümler ve tuşlar

| Tuş | Görünüm | İçerik |
| --- | --- | --- |
| `1` | Canlı İzleme | CPU, RAM, disk, ağ, erişilebilir GPU ölçümleri ve süreçler |
| `2` | Donanım | Sistem bileşenleri ve envanter |
| `3` | Aygıtlar | PCI ve USB aygıtları |
| `4` | Sağlık | Erişilebilir sensörler, SMART ve sistem uyarıları |
| `5` | Geçmiş | Yerel ölçüm geçmişi |
| `6` | Sunucular | Yapılandırılmış SSH hedeflerinden anlık ölçümler |
| `7` | Güncellemeler | Yerel paket önbelleğinden güncellenebilir paketler |
| `8` | Servis ve Yedek | systemd birimleri ve bildirdikleri yedek durumu |
| `9` | Rapor | `E` ile JSON, `C` ile CSV dışa aktarma |
| `0` | Otomatik | Sayfalar arasında otomatik döngü |

Panel otomatik modda açılır. Canlı İzleme 30 saniye, diğer sayfalar 15’er saniye görünür. `1`–`9` veya `Tab` seçili sayfayı sabitler. `↑` / `↓` ve `Page Up` / `Page Down` listeleri kaydırır. `Q` paneli kapatır. Tam grafik düzeni en az 156 sütun × 64 satır ister. 156 sütun ve 48–63 satırda altı kartlı kısa grafik düzeni, daha küçük terminallerde metin görünümü açılır.

## Aktarım ve sağlık göstergeleri

Canlı İzleme, seçili ağ arayüzündeki toplam indirme ve yükleme hızını gösterir. Tanınan çalışan aktarım süreçleri `curl`, `wget`, `wget2`, `aria2c`, `rsync`, `scp`, `sftp`, `rclone`, `git-remote-http`, `transmission-da` ve `axel` adlarıyla listelenir. Hızlar ağ arayüzü sayaçlarından, süreç adları sistemin süreç kayıtlarından okunur.

Sıcaklık ve fan ölçümleri, Linux’un erişime açtığı sensör kanallarına bağlıdır. SMART için isteğe bağlı `smartmontools` paketi, desteklenen disk ve uygun okuma izni gerekir. NVIDIA ölçümleri için çalışan sürücü ve `nvidia-smi` gerekir.

## Yapılandırma ve yerel raporlar

Sunucu ve servis örnekleri `XDG_CONFIG_HOME/ortaksistem-os-panel/` altında bulunacak `servers.json` ve `services.json` dosyalarını açıklar. Varsayılan yapılandırma kökü `~/.config` dizinidir. Uzak ölçümler doğrulanmış SSH sunucu anahtarı ve etkileşimsiz kimlik doğrulaması gerektirir. [Yapılandırma örnekleri](KURULUM.md#isteğe-bağlı-yapılandırma)

Rapor ekranında `E` ile JSON veya `C` ile CSV dosyası oluşturun. Dosyalar `$XDG_STATE_HOME/ortaksistem-monitor/reports/` altında, varsayılan olarak `~/.local/state/ortaksistem-monitor/reports/` dizininde kalır. Güncelleme listesinin okuduğu paket bilgilerini gerektiğinde dağıtımınızın paket yöneticisiyle yenileyebilirsiniz. [Önbellek ve rapor kılavuzu](KURULUM.md#güncelleme-önbelleği-ve-raporlar)

## Donanım envanteri

Panel yerel donanımı okur. PCI ve USB için `lspci` ve `lsusb`, DMI için `dmidecode`, diskler için `lsblk` ve Secure Boot için `mokutil` isteğe bağlıdır. Bir envanter dosyası kaydetmek için:

```bash
state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/ortaksistem-monitor"
mkdir -p "$state_dir"
ortaksistem-hardware-inventory --output "$state_dir/inventory.json"
os
```

Başka bir dosya için `ORTAKSISTEM_HARDWARE_DATA` değişkenini kullanın. Seri numaraları `ortaksistem-hardware-inventory --include-serials` ile açıkça seçildiğinde üretilir. Panel bunları kullanıcıya özel izinleri olan dosyadan gösterir. Seri numaralı envanterleri ve ekran görüntülerini yerel tutun.
