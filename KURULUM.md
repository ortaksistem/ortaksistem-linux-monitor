# Ortaksistem Os Panel kurulumu

Panel Linux’un yerel konsolunda ve SSH üzerinden çalışır. Python 3.9 veya üzeri, `curses` modülü ve UTF-8 destekli bir terminal gerekir.

## Ubuntu kurulumu

### 1. Gerekli paketleri kurun

```bash
sudo apt update
sudo apt install git python3 dmidecode pciutils usbutils util-linux
python3 -c 'import curses'
```

Root oturumunda komutların başındaki `sudo` kısmını kaldırın.

### 2. Paneli indirin ve klasöre geçin

İlk kurulumda:

```bash
cd "$HOME"
git clone https://github.com/ortaksistem/ortaksistem-linux-monitor.git
```

Ardından indirdiğiniz klasöre geçin. Depo daha önce indirildiyse doğrudan bu komutu çalıştırın:

```bash
cd "$HOME/ortaksistem-linux-monitor"
```

### 3. Paneli kurun

Normal kullanıcı oturumunda:

```bash
sudo bash install.sh --system
```

Root oturumunda `bash install.sh --system`, yönetici yetkiniz yoksa `bash install.sh` çalıştırın.

### 4. Paneli açın

```bash
os
```

Yalnız kendi hesabınıza kurduysanız `"$HOME/.local/bin/os"` kullanın. Çıkmak için `Q` tuşuna basın.

## AlmaLinux kurulumu

### 1. Sürümünüze uygun paketleri kurun

AlmaLinux 9 ve 10:

```bash
sudo dnf install git python3 dmidecode pciutils usbutils util-linux
python3 -c 'import curses'
```

AlmaLinux 8.10:

```bash
sudo dnf install git python3.11 dmidecode pciutils usbutils util-linux
python3.11 -c 'import curses'
```

Root oturumunda `sudo` kullanmayın. Kurulum betiği gerekli `curses` modülüne sahip Python 3.9 veya üzerini otomatik seçer.

### 2. Paneli indirin ve klasöre geçin

İlk kurulumda:

```bash
cd "$HOME"
git clone https://github.com/ortaksistem/ortaksistem-linux-monitor.git
```

Ardından indirdiğiniz klasöre geçin. Klasör zaten varsa indirme komutunu tekrarlamayın:

```bash
cd "$HOME/ortaksistem-linux-monitor"
```

### 3. Paneli kurun

Normal kullanıcı oturumunda:

```bash
sudo bash install.sh --system
```

Root oturumunda `bash install.sh --system`, yönetici yetkiniz yoksa `bash install.sh` çalıştırın.

### 4. Paneli açın

```bash
os
```

Yalnız kendi hesabınıza kurduysanız `"$HOME/.local/bin/os"` kullanın. Çıkmak için `Q` tuşuna basın.

## CentOS Stream kurulumu

### 1. Gerekli paketleri kurun

CentOS Stream 9 ve 10:

```bash
sudo dnf install git python3 dmidecode pciutils usbutils util-linux
python3 -c 'import curses'
```

Root oturumunda `sudo` kullanmayın. CentOS Stream 10, Intel ve AMD makinelerde x86-64-v3 işlemci desteği ister. CentOS Linux 7 ve 8’in standart kurulumları panelin Python 3.9 gereksinimini karşılamaz.

### 2. Paneli indirin ve klasöre geçin

İlk kurulumda:

```bash
cd "$HOME"
git clone https://github.com/ortaksistem/ortaksistem-linux-monitor.git
```

Depo indirilince veya klasör zaten varsa:

```bash
cd "$HOME/ortaksistem-linux-monitor"
```

### 3. Paneli kurun

Normal kullanıcı oturumunda:

```bash
sudo bash install.sh --system
```

Root oturumunda `bash install.sh --system`, yalnız kendi hesabınıza kurmak için `bash install.sh` çalıştırın.

### 4. Paneli açın

```bash
os
```

Yalnız kendi hesabınıza kurduysanız `"$HOME/.local/bin/os"` kullanın. Çıkmak için `Q` tuşuna basın.

## Git kullanmadan ZIP ile kurulum

[ZIP dosyasını indirin](https://github.com/ortaksistem/ortaksistem-linux-monitor/archive/refs/heads/main.zip). Arşivi açıp terminalde `ortaksistem-linux-monitor-main` klasörüne geçin. Dağıtımınıza uygun paketleri kurduktan sonra yukarıdaki **3. adımı** uygulayın ve `os` ile açın.

## Mevcut kurulumu güncelleyin

Git ile indirdiğiniz klasörde:

```bash
git pull --ff-only
```

İlk kurulumda kullandığınız `bash install.sh`, `sudo bash install.sh --system` veya `bash install.sh --system` komutunu tekrar çalıştırın.

## Otomatik güncelleme

Sistem geneli otomatik güncelleme için çalışan systemd, Git 2.34 veya üzeri, OpenSSH araçları ve `flock` gerekir. Ubuntu’da OpenSSH paketi `openssh-client`, AlmaLinux ve CentOS Stream’de `openssh-clients` adını taşır.

### 1. Güncellemeyi açın

Önce indirdiğiniz klasöre girin ve yeni kurulum dosyalarını alın:

```bash
cd "$HOME/ortaksistem-linux-monitor" &&
git pull --ff-only
```

Otomatik güncellemeyi etkinleştirin:

```bash
sudo bash install.sh --system --auto-update
```

Root oturumunda `bash install.sh --system --auto-update` çalıştırın.

### 2. Durumu kontrol edin

```bash
systemctl list-timers ortaksistem-os-update.timer --all
sudo os-update --check
```

Zamanlayıcı günde bir kez sürüm kontrolü yapar. Aynı anda çok sayıda sunucunun bağlanmasını önlemek için çalıştırma saatine rastgele gecikme eklenir. Yeni kararlı sürüm, kurulu imza anahtarıyla doğrulandıktan sonra uygulanır. Panel açıkken kendi sürümüyle çalışmaya devam eder. `Q` ile çıkıp yeniden `os` yazınca yeni sürüm açılır.

### 3. Elle güncelleyin veya zamanlayıcıyı kapatın

Hemen kontrol edip yeni imzalı sürümü kurmak için:

```bash
sudo os-update
```

Otomatik denetimi kapatmak için:

```bash
sudo systemctl disable --now ortaksistem-os-update.timer
```

Yayımlanan sürümleri [GitHub Releases](https://github.com/ortaksistem/ortaksistem-linux-monitor/releases) sayfasında görebilirsiniz.

## Sık karşılaşılan sorunlar

- **`destination path ... already exists`** · Depo zaten indirilmiş. `cd "$HOME/ortaksistem-linux-monitor"` ile klasöre geçip kurulum komutunu çalıştırın.
- **`os: command not found`** · Kurulum komutunu çalıştırın. Yalnız kendi hesabınıza kurduysanız `"$HOME/.local/bin/os"` ile açın. Sistem geneli kurulumu `command -v os` ile kontrol edebilirsiniz.
- **GitHub kullanıcı adı istiyor** · `Ctrl+C` ile çıkın ve yukarıdaki klonlama adresini kontrol edin. [Hesapsız ZIP indirme](https://github.com/ortaksistem/ortaksistem-linux-monitor/archive/refs/heads/main.zip)

Linux sunucularda SSH üzerinden sistem genelindeki kurulumu açmak üzere kullanıcı ve sunucu adını değiştirin:

```bash
ssh -t kullanici@sunucu os
```

Sıcaklık ve fan değerleri erişilebilen Linux sensörlerine bağlıdır. SMART için `smartmontools` isteğe bağlıdır.

## Görünümleri kullanın

SSH veya PuTTY terminalinde Türkçe metin ve çizgiler için UTF-8 kodlamasını kullanın. `stty size` önce satır, sonra sütun sayısını gösterir. Genişlik en az 156 sütunsa Canlı İzleme, 48–63 satırda kısa grafik düzenini ve 64 satırdan itibaren tam grafik düzenini açar.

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

## İsteğe bağlı yapılandırma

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

## Güncelleme önbelleği ve raporlar

Güncellemeler sayfası yerel paket bilgilerini okur. Önbelleği gerektiğinde dağıtımınızın komutuyla yenileyin:

```bash
sudo apt update       # Ubuntu ve Debian
sudo dnf makecache    # AlmaLinux ve CentOS Stream
```

[Ubuntu APT kılavuzu](https://documentation.ubuntu.com/server/how-to/software/package-management/) · [DNF makecache kılavuzu](https://dnf.readthedocs.io/en/latest/command_ref.html#makecache-command)

`9` ile Rapor ekranını açın. `E` JSON, `C` CSV üretir. Dosyalar `$XDG_STATE_HOME/ortaksistem-monitor/reports/` altında kaydedilir. Varsayılan yol `~/.local/state/ortaksistem-monitor/reports/` dizinidir.

Yerel envanter ve seri numarası seçenekleri [README](README.md#donanım-envanteri) bölümünde açıklanır.
