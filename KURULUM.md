# Ortaksistem Os Panel kurulumu

Panel Linux’un yerel konsolunda ve SSH üzerinden çalışır. Python 3.9 veya üzeri, `curses` modülü ve UTF-8 destekli bir terminal gerekir.

## 1. Paketi indirin

[GitHub deposu](https://github.com/ortaksistem/ortaksistem-linux-monitor) herkese açıktır. İndirme sırasında GitHub kullanıcı adı, parola veya erişim anahtarı gerekmez.

```bash
git clone https://github.com/ortaksistem/ortaksistem-linux-monitor.git &&
cd ortaksistem-linux-monitor
```

Git kullanmadan [ZIP dosyasını indirin](https://github.com/ortaksistem/ortaksistem-linux-monitor/archive/refs/heads/main.zip). Arşivi açın ve terminalde `ortaksistem-linux-monitor-main` dizinine geçin.

## 2. Sistem araçlarını kurun

### Ubuntu ve Debian

```bash
sudo apt update
sudo apt install python3 dmidecode pciutils usbutils util-linux
python3 -c 'import curses'
```

### AlmaLinux 9 ve 10

```bash
sudo dnf install python3 dmidecode pciutils usbutils util-linux
python3 -c 'import curses'
```

### AlmaLinux 8.10

Sistem Python’u eskiyse Python 3.11’i ekleyin. Kurulum betiği uygun yorumlayıcıyı otomatik seçer.

```bash
sudo dnf install python3.11 dmidecode pciutils usbutils util-linux
python3.11 -c 'import curses'
```

Sıcaklık ve fan değerleri Linux’un erişime açtığı sensörlere bağlıdır. SMART kontrolü için dağıtımınızdan isteğe bağlı `smartmontools` paketini kurabilirsiniz. Ölçüm, aygıtın desteklediği verilere ve oturumun okuma iznine bağlıdır.

## 3. Paneli kurun ve açın

Tüm hesaplara kurmak için:

```bash
sudo bash install.sh --system
os
```

Kendi hesabınıza kurmak için:

```bash
bash install.sh
"$HOME/.local/bin/os"
```

SSH üzerinden açmak için kullanıcı ve sunucu adını değiştirin:

```bash
ssh -t kullanici@sunucu '$HOME/.local/bin/os'
```

## 4. Görünümleri kullanın

| Tuş | Görünüm |
| --- | --- |
| `1` | Canlı İzleme |
| `2` | Donanım |
| `3` | Aygıtlar |
| `4` | Sağlık |
| `5` | Geçmiş |
| `6` | Sunucular |
| `7` | Güncellemeler |
| `8` | Servis ve Yedek |
| `9` | Rapor |
| `0` | Otomatik |

Otomatik döngü Canlı İzleme’yi 30 saniye, diğer sayfaları 15’er saniye gösterir. `1`–`9` ile sayfayı, `Tab` ile sıradaki sayfayı sabitleyin. `0` ile döngüyü yeniden başlatın. `↑` / `↓` veya `Page Up` / `Page Down` ile listeleri kaydırın, `Q` ile çıkın.

Canlı İzleme’de indirme ve yükleme hızları seçili ağ arayüzünün toplam RX ve TX ölçümleridir. Tanınan çalışan araçlar süreç adlarıyla gösterilir. [Aktarım göstergelerinin açıklaması](README.md#aktarım-ve-sağlık-göstergeleri)

## 5. İsteğe bağlı yapılandırma

Yapılandırma dizinini oluşturun:

```bash
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/ortaksistem-os-panel"
mkdir -p "$config_dir"
```

### Sunucular

Yukarıdaki dizinde `servers.json` dosyasını oluşturun:

```json
{"servers":[{"label":"Demo","target":"user@host","port":22}]}
```

Uzak sunucuda `os` komutunun arama yolunda bulunması gerekir. Sunucu anahtarı parmak izini güvenilir bir kanaldan doğrulayıp SSH istemcinizin `known_hosts` kaydına alın. Panel, doğrulanmış anahtar ve önceden hazırlanmış etkileşimsiz kimlik doğrulaması kullanır. Açık anahtarınız veya çalışan `ssh-agent` ile uzaktan ölçümü sınayın:

```bash
ssh -p 22 -o BatchMode=yes -o StrictHostKeyChecking=yes user@host os --snapshot
```

### Servis ve Yedek

Aynı dizinde `services.json` dosyasını oluşturun:

```json
{"services":["sshd.service"],"backups":[{"unit":"backup.service","label":"Yedek","max_age_hours":48}]}
```

Birim adlarını makinenizdeki systemd birimlerine göre değiştirin. Bazı dağıtımlarda SSH hizmeti `ssh.service` adını kullanır. Yedek kartı, birimin bildirdiği son çalışma durumunu ve yaşını değerlendirir.

## 6. Güncelleme önbelleği ve raporlar

Güncellemeler sayfası yerel paket bilgilerini okur. Önbelleği gerektiğinde dağıtımınızın komutuyla yenileyin:

```bash
sudo apt update       # Ubuntu ve Debian
sudo dnf makecache    # AlmaLinux
```

[Ubuntu APT kılavuzu](https://documentation.ubuntu.com/server/how-to/software/package-management/) · [DNF makecache kılavuzu](https://dnf.readthedocs.io/en/latest/command_ref.html#makecache-command)

`9` ile Rapor ekranını açın. `E` JSON, `C` CSV üretir. Dosyalar `$XDG_STATE_HOME/ortaksistem-monitor/reports/` altında kaydedilir. Varsayılan yol `~/.local/state/ortaksistem-monitor/reports/` dizinidir.

Yerel envanter ve seri numarası seçenekleri [README](README.md#donanım-envanteri) bölümünde açıklanır.
