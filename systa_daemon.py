#!/usr/bin/env -S uv run --script
# /// script
# dependencies = ["pyserial"]
# ///
import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

import serial

START_MODERN = bytes.fromhex("0a0114e1")
POLL_SECONDS = 60
WRITE_SECONDS = 60
DEFAULT_DATABASE = Path("systa.sqlite")


def decimal_bcd(value):
    return ((value >> 4) * 10) + (value & 0x0F)


def word_le(payload, offset):
    value = int.from_bytes(payload[offset : offset + 2], "big", signed=False)
    return value - 0x10000 if value & 0x8000 else value


def checksum_valid(frame):
    return bool(frame) and sum(frame) & 0xFF == 0


def frame_length(buffer, start=0):
    if len(buffer) - start < 3:
        return None
    if buffer[start] != 0xFC:
        return None
    length = buffer[start + 1] + 3
    if len(buffer) - start < length:
        return None
    return length


def decode_solar_primary(frame):
    if len(frame) != 39 or not checksum_valid(frame):
        return None
    payload = frame[4:-1]
    return {
        "DatumUhr": f"{decimal_bcd(payload[16]):02d}.{decimal_bcd(payload[17]):02d} {payload[14]:02d}:{payload[15]:02d}",
        "TSA": round(word_le(payload, 0) * 0.1, 1),
        "TSE": round(word_le(payload, 2) * 0.1, 1),
        "TWU": round(word_le(payload, 4) * 0.1, 1),
        "PSO": payload[8],
        "STAT_SOLAR": payload[10],
        "ERR_SOLAR": payload[11],
        "CTR": payload[13],
        "TEnerg": int.from_bytes(payload[20:24], "big", signed=False),
        "GEnerg": int.from_bytes(payload[24:28], "big", signed=False),
        "DiagKorr": payload[30],
        "DiagMerk": payload[31],
    }


def decode_frame(frame):
    header = frame[:4]
    payload = frame[4:-1]

    if frame.startswith(b"\xfc\x37\x14\x01"):
        if len(payload) < 10:
            return None
        return {
            "TWW": round(int.from_bytes(payload[6:8], "big", signed=False) * 0.1, 1),
            "TKW": round(int.from_bytes(payload[8:10], "big", signed=False) * 0.1, 1),
        }

    if frame.startswith(b"\xfc\x24\x0b\x01"):
        return decode_solar_primary(frame)

    if header in (b"\xfc\x20\x0c\x01", b"\xfc\x27\x0c\x01"):
        if len(payload) < 30:
            return None
        return {
            "TA": round(word_le(payload, 4) * 0.1, 1),
            "TWO": round(word_le(payload, 6) * 0.1, 1),
            "TV": round(word_le(payload, 16) * 0.1, 1),
            "TR": round(word_le(payload, 20) * 0.1, 1),
            "TPO": round(word_le(payload, 24) * 0.1, 1),
            "TPU": round(word_le(payload, 26) * 0.1, 1),
        }

    if header in (b"\xfc\x22\x0c\x02", b"\xfc\x23\x0c\x02"):
        if len(payload) < 32:
            return None
        return {
            "TVS": round(word_le(payload, 4) * 0.1, 1),
            "PUS": round(word_le(payload, 10) * 0.1, 1),
            "TSP": None,
            "OUT": int.from_bytes(payload[12:14], "big", signed=False),
            "T_BURNER": int.from_bytes(payload[14:18], "big", signed=False),
            "N_BURNER": int.from_bytes(payload[18:22], "big", signed=False),
            "ERR_BOILER": int.from_bytes(payload[22:24], "big", signed=False),
            "PHK": payload[29],
            "PK": payload[31],
        }

    return None


def ensure_schema(db):
    with db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS systa (
                time INTEGER PRIMARY KEY,
                TSA REAL, TSE REAL, TWU REAL,
                PSO INTEGER,
                STAT_SOLAR INTEGER,
                ERR_SOLAR INTEGER,
                CTR REAL,
                TA REAL, TWO REAL, TV REAL, TR REAL, TPO REAL, TPU REAL,
                TVS INTEGER, PUS REAL, T_BURNER INTEGER, N_BURNER INTEGER,
                PHK INTEGER, PK INTEGER,
                W_SOLAR INTEGER, W_SOLAR_TOT INTEGER,
                TSP REAL, TWW REAL, TKW REAL,
                DIAG_KORR INTEGER, DIAG_MERK INTEGER,
                OUT INTEGER
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS systa_frames (
                command INTEGER NOT NULL,
                block_id INTEGER NOT NULL,
                received_time REAL NOT NULL,
                frame_hex TEXT NOT NULL,
                values_json TEXT,
                PRIMARY KEY (command, block_id)
            )
        """)


def frame_key(frame):
    if len(frame) < 4:
        return None
    return frame[2], frame[3]


class FrameCache:
    def __init__(self):
        self.frames = {}

    def update(self, frame):
        key = frame_key(frame)
        if key is not None:
            self.frames[key] = (time.time(), bytes(frame))

    def snapshot_values(self):
        values = {}
        for _, frame in self.frames.values():
            decoded = decode_frame(frame)
            if decoded:
                values.update(decoded)
        return values


def write_snapshot(db, cache):
    now = int(time.time())
    values = cache.snapshot_values()

    record = {
        "time": now,
        "TSA": values.get("TSA"),
        "TSE": values.get("TSE"),
        "TWU": values.get("TWU"),
        "PSO": values.get("PSO"),
        "STAT_SOLAR": values.get("STAT_SOLAR"),
        "ERR_SOLAR": values.get("ERR_SOLAR"),
        "CTR": values.get("CTR"),
        "TA": values.get("TA"),
        "TWO": values.get("TWO"),
        "TV": values.get("TV"),
        "TR": values.get("TR"),
        "TPO": values.get("TPO"),
        "TPU": values.get("TPU"),
        "TVS": values.get("TVS"),
        "PUS": values.get("PUS"),
        "T_BURNER": values.get("T_BURNER"),
        "N_BURNER": values.get("N_BURNER"),
        "PHK": values.get("PHK"),
        "PK": values.get("PK"),
        "W_SOLAR": values.get("TEnerg"),
        "W_SOLAR_TOT": values.get("GEnerg"),
        "TSP": values.get("TSP"),
        "TWW": values.get("TWW"),
        "TKW": values.get("TKW"),
        "DIAG_KORR": values.get("DiagKorr"),
        "DIAG_MERK": values.get("DiagMerk"),
        "OUT": values.get("OUT"),
    }

    with db:
        for (command, block_id), (received, frame) in cache.frames.items():
            decoded = decode_frame(frame)
            db.execute(
                """
                INSERT INTO systa_frames
                    (command, block_id, received_time, frame_hex, values_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(command, block_id) DO UPDATE SET
                    received_time=excluded.received_time,
                    frame_hex=excluded.frame_hex,
                    values_json=excluded.values_json
            """,
                (
                    command,
                    block_id,
                    received,
                    frame.hex(),
                    json.dumps(decoded or {}, sort_keys=True),
                ),
            )

        db.execute(
            """
            INSERT OR REPLACE INTO systa (
                time, TSA, TSE, TWU, PSO, STAT_SOLAR, ERR_SOLAR,
                CTR, TA, TWO, TV, TR, TPO, TPU, TVS, PUS,
                T_BURNER, N_BURNER, PHK, PK, W_SOLAR, W_SOLAR_TOT,
                TSP, TWW, TKW, DIAG_KORR, DIAG_MERK, OUT
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
        """,
            [
                record["time"],
                record["TSA"],
                record["TSE"],
                record["TWU"],
                record["PSO"],
                record["STAT_SOLAR"],
                record["ERR_SOLAR"],
                record["CTR"],
                record["TA"],
                record["TWO"],
                record["TV"],
                record["TR"],
                record["TPO"],
                record["TPU"],
                record["TVS"],
                record["PUS"],
                record["T_BURNER"],
                record["N_BURNER"],
                record["PHK"],
                record["PK"],
                record["W_SOLAR"],
                record["W_SOLAR_TOT"],
                record["TSP"],
                record["TWW"],
                record["TKW"],
                record["DIAG_KORR"],
                record["DIAG_MERK"],
                record["OUT"],
            ],
        )
    return len(cache.frames)


def read_loop(port, cache, db, poll_seconds, write_seconds, raw=False, raw_log=None):
    buffer = bytearray()
    next_poll = time.monotonic()
    next_write = time.monotonic() + write_seconds

    while True:
        now = time.monotonic()
        if now >= next_poll:
            port.write(START_MODERN)
            next_poll = now + poll_seconds

        if now >= next_write:
            count = write_snapshot(db, cache)
            print(f"Snapshot: {count} unique frames", flush=True)
            next_write = now + write_seconds

        chunk = port.read(4096)
        if not chunk:
            continue
        if raw:
            print(chunk.hex(), flush=True)
        if raw_log:
            raw_log.write(chunk.hex() + "\n")
            raw_log.flush()

        buffer.extend(chunk)
        consumed = 0
        while True:
            pos = next((i for i, b in enumerate(buffer) if b == 0xFC), None)
            if pos is None:
                buffer.clear()
                break
            if pos:
                del buffer[:pos]
            length = frame_length(buffer)
            if length is None:
                break
            frame = bytes(buffer[:length])
            del buffer[:length]
            consumed += length
            if checksum_valid(frame):
                cache.update(frame)
                decoded = decode_frame(frame)
                if decoded:
                    print(json.dumps(decoded, sort_keys=True), flush=True)
        if consumed:
            time.sleep(0.01)


def main():
    parser = argparse.ArgumentParser(
        description="Poll SystaControl and write Unix-second snapshots to SQLite"
    )
    parser.add_argument(
        "--port",
        required=True,
        help="pySerial port or URL, for example /dev/ttyUSB0 or socket://host:port",
    )
    parser.add_argument("--baudrate", type=int, default=9600)
    parser.add_argument("--poll-seconds", type=float, default=POLL_SECONDS)
    parser.add_argument("--write-seconds", type=float, default=WRITE_SECONDS)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--raw", action="store_true")
    parser.add_argument("--log", type=Path)
    args = parser.parse_args()

    if args.poll_seconds <= 0 or args.write_seconds <= 0:
        parser.error("poll-seconds and write-seconds must be positive")

    db = sqlite3.connect(args.database, timeout=30)
    db.execute("PRAGMA busy_timeout=30000")
    ensure_schema(db)
    raw_log = args.log.open("a", encoding="ascii") if args.log else None

    try:
        while True:
            try:
                with serial.serial_for_url(
                    args.port, baudrate=args.baudrate, timeout=1
                ) as port:
                    print(
                        f"Connected to {args.port}; polling every {args.poll_seconds:g}s",
                        flush=True,
                    )
                    read_loop(
                        port,
                        FrameCache(),
                        db,
                        args.poll_seconds,
                        args.write_seconds,
                        args.raw,
                        raw_log,
                    )
            except (KeyboardInterrupt, SystemExit):
                break
            except (serial.SerialException, OSError, sqlite3.Error) as exc:
                if db.in_transaction:
                    db.rollback()
                print(
                    f"Connection error: {exc}; retrying in 5s",
                    file=sys.stderr,
                    flush=True,
                )
                time.sleep(5)
    finally:
        if db.in_transaction:
            db.rollback()
        if raw_log:
            raw_log.close()
        db.close()
    print("Stopped", flush=True)


if __name__ == "__main__":
    main()
