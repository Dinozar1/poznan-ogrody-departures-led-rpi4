# poznan-ogrody-departures-led-rpi4

Tablica odjazdów z przystanku Ogrody w Poznaniu na matrycy LED 64x64 podłączonej
do Raspberry Pi 4. Pokazuje tramwaje z pętli i autobus 193 („za ile minut”),
aktualną godzinę zsynchronizowaną z serwerem PEKA i pogodę. Rano i w nocy
przyciemnia się, a gdy nic nie jeździ, wyświetla duży zegar z obrazkiem.

Dane: nieoficjalne API [PEKA Wirtualny Monitor](https://www.peka.poznan.pl/vm/),
rozkład GTFS [ZTM Poznań](https://www.ztm.poznan.pl/pl/dla-deweloperow/) (zapas, gdy
PEKA nie działa) i [Open-Meteo](https://open-meteo.com/) (pogoda).

## Sprzęt

- Raspberry Pi 4 Model B, Raspberry Pi OS 64-bit
- Adafruit RGB Matrix Bonnet (zworka E→8 przylutowana dla panelu 64x64)
- panel HUB75 P3 64x64, 1/32 scan, zasilacz 5 V 4 A

## Instalacja na Raspberry Pi

Wszystko przez SSH na Pi.

1. Pakiety systemowe:
   ```bash
   sudo apt update
   sudo apt install git python3-requests python3-pil python3-dev python3-venv cmake
   ```

2. Biblioteka matrycy LED (jeśli jeszcze jej nie ma):
   ```bash
   cd ~
   git clone https://github.com/hzeller/rpi-rgb-led-matrix.git
   ```

3. Ten projekt:
   ```bash
   cd ~
   git clone https://github.com/Dinozar1/poznan-ogrody-departures-led-rpi4.git
   cd poznan-ogrody-departures-led-rpi4
   ```

4. Środowisko Pythona z biblioteką matrycy (kompilacja trwa kilka minut):
   ```bash
   python3 -m venv --system-site-packages .venv
   .venv/bin/pip install ~/rpi-rgb-led-matrix
   ```

5. Test:
   ```bash
   python3 main.py --dry-run          # tablica w terminalu, bez matrycy (Ctrl+C kończy)
   sudo .venv/bin/python main.py      # na matrycy (Ctrl+C kończy)
   ```

6. Autostart przy włączeniu Pi:
   ```bash
   sudo cp departures.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now departures
   ```
   Od teraz tablica startuje sama po włączeniu Pi i działa niezależnie od SSH.
   Plik usługi zakłada użytkownika `dinozar`; przy innym popraw ścieżki
   w `departures.service` przed skopiowaniem.

## Obsługa usługi

```bash
systemctl status departures            # czy działa
journalctl -u departures -f            # logi na żywo (Ctrl+C wychodzi z podglądu)
sudo systemctl restart departures      # restart, np. po zmianie config.toml
sudo systemctl stop departures         # zatrzymanie (matryca gaśnie)
sudo systemctl disable departures      # wyłączenie autostartu
```

Aktualizacja do najnowszej wersji:

```bash
cd ~/poznan-ogrody-departures-led-rpi4
git pull
sudo systemctl restart departures
```

Przed ręcznym uruchomieniem (`sudo .venv/bin/python main.py ...`) zatrzymaj
usługę, bo dwa programy naraz sterujące matrycą dają śmieci na ekranie:

```bash
sudo systemctl stop departures
sudo .venv/bin/python main.py --time 23:50 --scene owl
sudo systemctl start departures
```

## Konfiguracja

Wszystko w [`config.toml`](config.toml), po zmianie zrestartuj usługę:

- `[display]` – tytuł, czcionki, format daty w dolnym wierszu (`date_format`)
- `[stops]` – słupki, filtr linii, liczba wierszy, ukrywanie odjazdów, na które się nie
  zdąży (`min_minutes`), kolor odjazdów z rozkładu
- `[abbreviations]` – skróty kierunków
- `[schedule]` – godziny poranka/nocy, jasności, powitania
- `[weather]` – lokalizacja, próg ikonki wiatru
- `[matrix]` – parametry panelu, jasność w dzień (maks. 50 przez limit zasilacza)

## Przydatne polecenia

```bash
python3 peka.py search ogrod           # szukanie przystanków
python3 peka.py bollards Ogrody        # słupki przystanku i ich kody
python3 peka.py times OGDY42           # odjazdy ze słupka
python3 peka.py clock                  # czas serwera PEKA vs zegar systemowy
python3 weather.py                     # aktualna pogoda
python3 timetable.py show OGDY06 193   # odjazdy z offline rozkładu (GTFS)
sudo python3 timetable.py update       # pobranie rozkładu teraz (normalnie robi to tablica)
python3 main.py --dry-run --offline    # podgląd trybu awaryjnego (PEKA nie działa)
python3 main.py --png podglad.png      # podgląd tablicy jako obrazek
python3 main.py --dry-run --time 06:30 # podgląd poranka w terminalu
```

## Problemy

- **`No module named 'rgbmatrix'`** – uruchamiaj przez `.venv/bin/python`, nie
  `python3`, i sprawdź krok 4.
- **Błąd o `snd_bcm2835`** – dopisz `dtparam=audio=off` w
  `/boot/firmware/config.txt` i zrestartuj Pi.
- **Obraz migocze** – dopisz ` isolcpus=3` na końcu (jedynej) linii
  `/boot/firmware/cmdline.txt` i zrestartuj Pi; to oddaje jeden rdzeń tylko
  matrycy. Jeśli dalej migocze, pomaga mod PWM (zworka GPIO4–GPIO18 na Bonnecie)
  i `hardware_mapping = "adafruit-hat-pwm"` w configu.
- **Czerwony zegar** – brak połączenia z PEKA; tablica pokazuje ostatnie dane.
- **Pomarańczowe minuty** – PEKA nie odpowiada od ponad 5 minut, minuty są liczone
  z rozkładu ZTM (GTFS) pobieranego co noc do `cache/timetable.json`. Gdy PEKA
  wróci, tablica sama przełączy się na dane na żywo.
