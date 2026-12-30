# Ortaksistem Os Panel kurulumu

Panel, Linux’un yerel konsolunda ve SSH üzerinden çalışır. Kurulum için Python 3.9 veya üzeri, Python `curses` modülü ve UTF-8 destekli bir terminal gerekir.

## 1. Paketi indirin

[GitHub deposuna](https://github.com/ortaksistem/ortaksistem-linux-monitor) hesabınızla giriş yaparak **Code → Download ZIP** seçeneğinden kaynakları indirebilirsiniz. Arşivi çıkarıp terminalde proje klasörüne girin. Git kullanıyorsanız:

```bash
git clone https://github.com/ortaksistem/ortaksistem-linux-monitor.git
cd ortaksistem-linux-monitor
```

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

Diğer Linux dağıtımlarında Python ve `curses` desteğini dağıtımınızın paket yöneticisinden kurun. Donanım araçlarının veya sürücü erişiminin bulunmadığı alanlarda panel **Bildirilmedi** gösterir. [Ubuntu Python paketi](https://packages.ubuntu.com/noble/python3) · [RHEL 8 Python sürümleri](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/8/html/configuring_basic_system_settings/installing-and-using-dynamic-programming-languages_configuring-basic-system-settings) · [RHEL 9 Python sürümleri](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/9/html/installing_and_using_dynamic_programming_languages/assembly_installing-and-using-python_installing-and-using-dynamic-programming-languages) · [AlmaLinux 10 sürüm notları](https://wiki.almalinux.org/release-notes/10.0)

## 3. Paneli kurun ve açın

Tüm hesaplara kurmak için:

```bash
sudo bash install.sh --system
os
```

Kendi kullanıcı hesabınıza kurmak için:

```bash
bash install.sh
"$HOME/.local/bin/os"
```

SSH üzerinden tek komutla açmak için adresi ve kullanıcı adını kendinize göre değiştirin:

```bash
ssh -t kullanici@sunucu '$HOME/.local/bin/os'
```

## 4. Görünümleri kullanın

- `1`, `2` veya `3` ile sırasıyla Canlı İzleme, Donanım veya Aygıtlar ekranını sabitleyin.
- `4` ile 30 / 15 / 15 saniyelik otomatik döngüyü yeniden başlatın.
- `Tab` ile sonraki ekrana geçin. `↑` / `↓` veya `Page Up` / `Page Down` ile envanteri kaydırın.
- `Q` ile paneli kapatın.

Yerel envanter ve seri numarası seçenekleri [README](README.md#donanım-envanteri) bölümünde açıklanır.
