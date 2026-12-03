# systapi

Lightweight Python tooling to poll live monitoring packets from a Paradigma
Systa heating and solar controller (SystaSolar, SystaComfort, SystaExpresso)
over serial or TCP-to-serial (`pySerial`) and store periodic snapshots in
SQLite.

## Components

- **`systa_daemon.py`** — Connects to the Systa service interface (9600 baud,
  8N1), sends the periodic monitoring request (`0A 01 14 E1`), decodes incoming
  frames, and writes snapshots to a SQLite database (`systa.sqlite` by
  default).
- **`systa_backup.py`** — Creates consistent point-in-time backups of a live
  SQLite database using SQLite's online backup API (one-shot or recurring).

## Usage

### Running the daemon

`systa_daemon.py` includes PEP 723 inline script metadata (`pyserial`) and can
be run directly with [`uv`](https://docs.astral.sh/uv/) or with any Python 3
environment that has `pyserial` installed:

```bash
./systa_daemon.py --port socket://<host>:<port> --database systa.sqlite
```

Or with a local serial device:

```bash
python3 systa_daemon.py --port /dev/ttyUSB0 --database systa.sqlite
```

**Options:**

| Option | Default | Description |
| --- | --- | --- |
| `--port` | *(required)* | `pySerial` device path or URL (e.g. `/dev/ttyUSB0`, `socket://host:port`) |
| `--baudrate` | `9600` | Serial baud rate |
| `--poll-seconds` | `60` | Interval in seconds between data request commands |
| `--write-seconds` | `60` | Interval in seconds between SQLite snapshot writes |
| `--database` | `systa.sqlite` | Path to the SQLite database file |
| `--raw` | off | Print received raw byte chunks as hex to stdout |
| `--log` | none | Append received raw hex chunks to a log file |

### Backing up the live database

Create a single timestamped backup (e.g. `systa_YYYYMMDD_HHMMSS.sqlite`):

```bash
./systa_backup.py --database systa.sqlite --output-dir backups/
```

Or run continuously on an interval (in seconds):

```bash
./systa_backup.py --database systa.sqlite --output-dir backups/ --interval 3600
```

### Running with systemd

Template unit files for running the daemon and daily backups via systemd are provided in `setup/`:

- `setup/systa-daemon.service` — runs `systa_daemon.py` continuously
- `setup/systa-backup.service` — oneshot service to run `systa_backup.py`
- `setup/systa-backup.timer` — daily timer triggering `systa-backup.service`

Copy the templates to `/etc/systemd/system/`, adjust `User`/`Group`, `--port`, and paths to match your setup, then enable them:

```bash
sudo cp setup/systa-daemon.service setup/systa-backup.service setup/systa-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now systa-daemon.service systa-backup.timer
```

## Protocol & Supported Packets

After receiving the data request (`0A 01 14 E1`, repeated every 60 s), the
Systa service interface streams monitoring frames starting with `0xFC`,
followed by length, command, block ID, payload, and a 1-byte checksum
(`sum(frame) & 0xFF == 0`).

| Packet | Frame Header | Specification |
| --- | --- | --- |
| **SystaSolar** | `FC 24 0B 01` (39 bytes) | Paradigma *TH-1961 V 1.2 — Protokoll Monitordaten SystaSolar* |
| **SystaComfort Block 1** | `FC 20 0C 01` / `FC 27 0C 01` | Paradigma *TH-1988 V 1.0 — Protokoll Monitordaten SystaComfort* |
| **SystaComfort Block 2** | `FC 22 0C 02` / `FC 23 0C 02` | Paradigma *TH-1988 V 1.0 — Protokoll Monitordaten SystaComfort* |
| **SystaExpresso** | `FC 37 14 01` | No packet description available; only two values (`TWW`, `TKW`) are extracted |

## Database Schema

`systa_daemon.py` creates two tables in the SQLite database:

- **`systa`** — Time-series snapshots keyed by Unix timestamp (`time`).
- **`systa_frames`** — Most recent raw frame (`frame_hex`) and decoded JSON (`values_json`) per `(command, block_id)`.

### Column Mapping (`systa` Table)

The extracted values are named to match the **SystaService** log output. The table below maps each database column in `systa` to its corresponding German name in the SystaSolar (TH-1961) and SystaComfort (TH-1988) packet descriptions.

| DB Column | Type | Packet | Packet Description (German) | Unit / Notes |
| --- | --- | --- | --- | --- |
| `time` | `INTEGER` | *(daemon)* | — | Unix timestamp (seconds), primary key |
| `TSA` | `REAL` | SystaSolar | `TSA` (Kollektortemperatur) | °C (0.1 °C resolution) |
| `TSE` | `REAL` | SystaSolar | `TSE` (Eintrittstemperatur Kollektor) | °C (0.1 °C resolution) |
| `TWU` | `REAL` | SystaSolar | `TWU` (Speichertemperatur) | °C (0.1 °C resolution) |
| `PSO` | `INTEGER` | SystaSolar | `PSO` (Solarpumpe) | % |
| `STAT_SOLAR` | `INTEGER` | SystaSolar | `Status Solar` | Status code (see `STAT_SOLAR` codes below) |
| `ERR_SOLAR` | `INTEGER` | SystaSolar | `Störcode` | Solar controller error code |
| `CTR` | `REAL` | SystaSolar | `Ctr` | Internal controller value |
| `W_SOLAR` | `INTEGER` | SystaSolar | `Tagesenergie` | kWh (decoded as `TEnerg`) |
| `W_SOLAR_TOT` | `INTEGER` | SystaSolar | `Gesamtenergie` | kWh (decoded as `GEnerg`) |
| `DIAG_KORR` | `INTEGER` | SystaSolar | `Diagnose_Korr` | Internal diagnostic value, ≥ V2.10 (decoded as `DiagKorr`) |
| `DIAG_MERK` | `INTEGER` | SystaSolar | `Diagnose_Merkmale` | Internal diagnostic value, ≥ V2.10 (decoded as `DiagMerk`) |
| `TA` | `REAL` | SystaComfort (Block 1) | `Außentemperatur` | °C (0.1 °C resolution) |
| `TWO` | `REAL` | SystaComfort (Block 1) | `Warmwassertemperatur` | °C (0.1 °C resolution) |
| `TV` | `REAL` | SystaComfort (Block 1) | `Vorlauftemperatur HK1` | °C (0.1 °C resolution) |
| `TR` | `REAL` | SystaComfort (Block 1) | `Rücklauftemperatur HK1` | °C (0.1 °C resolution) |
| `TPO` | `REAL` | SystaComfort (Block 1) | `Puffertemperatur oben` | °C (0.1 °C resolution) |
| `TPU` | `REAL` | SystaComfort (Block 1) | `Puffertemperatur unten` | °C (0.1 °C resolution) |
| `TVS` | `INTEGER` | SystaComfort (Block 2) | `Vorlaufsoll HK1` | °C (0.1 °C resolution; stored as float) |
| `PUS` | `REAL` | SystaComfort (Block 2) | `Puffersolltemp.` | °C (0.1 °C resolution) |
| `OUT` | `INTEGER` | SystaComfort (Block 2) | `Zustand der Ausgänge` | Bitmask (see output bits below) |
| `T_BURNER` | `INTEGER` | SystaComfort (Block 2) | `Betriebsstunden Kessel` | Hours |
| `N_BURNER` | `INTEGER` | SystaComfort (Block 2) | `Anzahl Kesselstarts` | Count |
| `PHK` | `INTEGER` | SystaComfort (Block 2) | `Leistung PHK1` | % |
| `PK` | `INTEGER` | SystaComfort (Block 2) | `Leistung PK` | % |
| `TSP` | `REAL` | SystaComfort (Block 2) | — | Currently unused (`NULL`) |
| `TWW` | `REAL` | SystaExpresso | *(no spec available)* | °C (0.1 °C resolution, payload bytes 6–7) |
| `TKW` | `REAL` | SystaExpresso | *(no spec available)* | °C (0.1 °C resolution, payload bytes 8–9) |

> **Note:** Two additional decoded fields — `DatumUhr` (SystaSolar timestamp) and `ERR_BOILER` (SystaComfort Block 2: `Störcode Kessel`) — are logged to stdout and stored in `systa_frames.values_json`, but are not columns in the `systa` table.

### `STAT_SOLAR` Codes (TH-1961)

| Code | Description |
| --- | --- |
| `0` | Anlage abgeschaltet, da maximale Speichertemperatur erreicht |
| `1` | Anlage in Stillstand, Dampf im Kollektor |
| `2` | Frostschutzfunktion aktiv |
| `3` | Solare Wärme in den Speicher einspeisen |
| `4` | Anschiebefunktion aktiv |
| `5` | Regler ist in der Einschaltverzögerung |
| `6` | Betriebsart Hand, Test oder Aus |
| `7` | Störabschaltung |
| `8` | Anlage abgeschaltet, da Kollektortemperatur zu niedrig zum Einspeisen |

### `OUT` Bitmask (`Zustand der Ausgänge`, TH-1988)

| Bit | Output |
| --- | --- |
| `0` | `PHK1` |
| `1` | `PHK2` |
| `2` | `PK` |
| `3` | `Mischer 1 auf` |
| `4` | `Mischer 1 zu` |
| `5` | `Mischer 2 auf` |
| `6` | `Mischer 2 zu` |
| `7` | `ULV` |
| `8` | `PZ` |
| `9` | `B1` |
| `10` | `Taster` |
| `11` | `LON-Modul` |
| `12` | `OT-Modul` |
