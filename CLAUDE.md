# poznan-departures-led

Tablica odjazdów tramwajów i autobusów z 2 poznańskich przystanków na matrycy LED.
Rozmawiaj ze mną po polsku. Kod, komentarze i commity pisz po angielsku.

## Cel
Matryca pokazuje dla każdego z 2 przystanków kilka najbliższych odjazdów:
numer linii, skrócony kierunek, za ile minut. Odświeżanie co ~30 s.

## Sprzęt (już kupiony i podłączony)
- Raspberry Pi 4 Model B, Raspberry Pi OS 64-bit z desktopem (nie Lite), Python 3.13,
  host `rpi`, użytkownik `dinozar`, repo w `~/poznan-ogrody-departures-led-rpi4`
- Adafruit RGB Matrix Bonnet, zworka E→8 przylutowana (panel 64x64)
- Mod PWM (GPIO4↔GPIO18): NIE (opcjonalny, zrobić jeśli obraz migocze)
- Panel HUB75 P3, 64x64 px (kwadrat 192x192 mm), 1/32 scan, wejście 5V 4A
- Biblioteka: hzeller/rpi-rgb-led-matrix, źródła w `~/rpi-rgb-led-matrix`. Bindingi
  Pythona w venv projektu: `.venv` (z --system-site-packages, bo pip poza venv jest
  zablokowany), instalacja `.venv/bin/pip install ~/rpi-rgb-led-matrix`,
  uruchamianie `sudo .venv/bin/python main.py`
- Opcje startowe: rows=64, cols=64, hardware_mapping=adafruit-hat
  (adafruit-hat-pwm przy modzie), gpio_slowdown=4, brightness max 50
- Wymaga roota. Uważaj na drop_privileges i ścieżki do czcionek (BDF z repo biblioteki).
- Nie rysuj dużych białych powierzchni (limit prądu zasilacza).

## Dane
- Źródło: PEKA Wirtualny Monitor (https://www.peka.poznan.pl/vm/), nieoficjalne API.
  Nieoficjalna dokumentacja: github.com/xavery/peka-vm-api
- Format zapytań NIE jest zweryfikowany. Najpierw sprawdź go curlem
  (wyszukiwanie przystanku, lista słupków, czasy odjazdów) i dopiero potem pisz kod.
- Odpytuj nie częściej niż co 30 s. Obsłuż błędy sieci i API bez crashu
  (pokaż ostatnie dane i mały wskaźnik błędu: czerwony zegar w nagłówku).
- Gdy PEKA nie odpowiada dłużej niż api.stale_after (5 min): odjazdy z offline rozkładu
  GTFS ZTM (timetable.py -> cache/timetable.json), minuty na pomarańczowo. Rozkład
  pobierany przy starcie, jeśli go brak, co noc o 3:00 i przed końcem ważności feedu.
  GTFS: https://www.ztm.poznan.pl/pl/dla-deweloperow/getGTFSFile (stop_code = kod PEKA,
  trip_headsign = kierunek jak w PEKA). `--offline` udaje awarię PEKA (podgląd).
- Pogoda: Open-Meteo (api.open-meteo.com), bez klucza, co 10 min, współrzędne Ogrodów
  zaokrąglone do 2 miejsc. Tylko temperatura w °C + jedna ikonka (art.WEATHER_ICONS).

## Przystanki
- Ogrody, tramwaje: GTFS stop_id 59 = słupek PEKA `OGDY42` (odjazdy z pętli), wszystkie linie
- Ogrody, autobusy: GTFS stop_id 622 = słupek PEKA `OGDY06` (kier. Os. Sobieskiego), tylko linia 193
GTFS stop_code = kod słupka PEKA. Szukanie: `python3 peka.py bollards <nazwa>`.

## Wyświetlanie
- 64x64 px: czcionka 4x6 lub 5x7, ok. 10 linii po 6 px
- Układ: nagłówek przystanku + 3-4 odjazdy, np. `16 Piatk. 3 min`
- Bez polskich znaków (zamiana ą→a itd.), skracanie kierunków słownikiem w configu
- Czas odjazdu zawsze jako "za ile" (N min). Odjazd na żywo (realTime=true) na zielono.
  Odjazd tylko z rozkładu (realTime=false, API podaje godzinę): tramwaje na niebiesko
  (tramwaj jeszcze nie stoi na pętli, ale odjedzie), autobus na czerwono (autobus widmo,
  może nie przyjechać). Format i kolor ustawiane per przystanek w config.toml
- Na pętli OGDY42 realTime=true = tramwaj już stoi na pętli (loguje się na kurs po
  przyjeździe; sprawdzone 2026-12-04 z GPS z GTFS-RT: seq=0, 10-30 m od peronu, a tramwaje
  realTime=false z przypisanym wozem jeszcze jeździły jako inne linie 1-3,5 km dalej).
  onStopPoint=true pojawia się dopiero ~30 s przed odjazdem (podjazd na peron), nie używać
  go do koloru
- Linie oddzielające leżą w rzędzie przerwy pod tekstem (po 1 px odstępu z obu stron)
- Minuty w formacie "3 min", poniżej minuty migające "<1 min" (jak tablice na przystankach)
- Odjazdów, na które nie da się zdążyć z domu, nie pokazujemy (min_minutes per przystanek):
  tramwaje bez "<1 min" (min_minutes=1), autobus bez "<1 min" i "1 min" (min_minutes=2);
  ich miejsce zajmują kolejne odjazdy. Duży zegar też ich nie liczy
- API daje odjazdy tylko ok. 30 min do przodu, to wystarcza
- Nagłówek z aktualną godziną HH:MM:SS synchronizowaną z serwerem PEKA (getServerTime),
  po lewej zamiast "OGRODY" ikonka pogody + temperatura (rano na zmianę z powitaniem co 5 s)
- Data w ostatnim wierszu pod autobusem (z linią nad nią), szara, wyśrodkowana, np. `Pt 04/12/26`
  ([display] date_format, {weekday} = Pn Wt Sr Cz Pt Sb Nd bez ogonków w dół, bo
  zajmuje wolny wiersz pod ostatnim odjazdem; "" ukrywa). Na dużym zegarze jej nie ma
- Tryby (godziny i jasności w [schedule] w config.toml):
  rano 4:00-9:00 przyciemnione, w nagłówku zamiast "OGRODY" mała ikonka + krótkie
  powitanie (losowane co 15 min); powitanie ma być małe, wszystkie wiersze odjazdów zostają.
  Noc 23:30-4:00 przyciemnione. Gdy poza dniem w ciągu godziny nic nie odjeżdża:
  duży zegar + "dzien dobry"/"dobranoc"; w nocy jedna ze scen z art.py
  (księżyc, miasto, śpiący tramwaj, sowa), co noc inna
- `--time HH:MM` udaje podaną godzinę (podgląd trybów)
- Tryb bez sprzętu (--dry-run), który rysuje do terminala, żeby dało się
  testować bez matrycy

## Struktura repo
main.py (pętla), peka.py (klient API + CLI do szukania słupków), display.py,
config.toml (przystanki, skróty, jasność, interwał), departures.service (systemd,
autostart jako root), README.md (instalacja krok po kroku)

## Zasady pracy
- Zaczynaj od najmniejszego działającego kroku: najpierw API, potem rysowanie,
  potem pętla, na końcu systemd
- Małe commity. Nie instaluj niczego globalnie bez pytania
- Na Pi używaj apt dla pillow i requests. Biblioteka matrycy tylko w `.venv` projektu