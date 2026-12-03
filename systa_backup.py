#!/usr/bin/env python3
"""Create consistent backups of a live SQLite database."""

import argparse
import datetime
import os
import pathlib
import sqlite3
import time
import urllib.parse

DEFAULT_DATABASE = pathlib.Path("systa.sqlite")


def generate_backup_name(database=DEFAULT_DATABASE, timestamp=None):
    """Return the timestamped backup name for a database."""
    timestamp = timestamp or datetime.datetime.now()
    if isinstance(timestamp, str):
        stamp = timestamp
    else:
        stamp = timestamp.strftime("%Y%m%d_%H%M%S")
    stem = pathlib.Path(database).stem
    return pathlib.Path(f"{stem}_{stamp}.sqlite")


def backup_database(database=DEFAULT_DATABASE, destination=None, timestamp=None):
    """Back up a live SQLite database using sqlite3's online backup API."""
    source = pathlib.Path(database)
    if not source.is_file():
        raise FileNotFoundError(f"database not found: {source}")

    if destination is None:
        destination = source.parent / generate_backup_name(source, timestamp)
    else:
        destination = pathlib.Path(destination)
        if destination.is_dir():
            destination = destination / generate_backup_name(source, timestamp)

    destination.parent.mkdir(parents=True, exist_ok=True)

    source_uri = f"file:{urllib.parse.quote(str(source.resolve()))}?mode=ro"
    source_db = sqlite3.connect(source_uri, uri=True, timeout=30)
    temp = destination.with_name(f".{destination.name}.{os.getpid()}.tmp")

    try:
        source_db.execute("PRAGMA busy_timeout=30000")
        target_db = sqlite3.connect(temp, timeout=30)
        try:
            source_db.backup(target_db)
        finally:
            target_db.close()
        os.replace(temp, destination)
    finally:
        source_db.close()
        if temp.exists():
            temp.unlink()

    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Create a consistent backup of a live SQLite database"
    )
    parser.add_argument(
        "--database",
        "--db",
        type=pathlib.Path,
        default=DEFAULT_DATABASE,
        help="SQLite database (default: systa.sqlite)",
    )
    parser.add_argument(
        "--output-dir",
        type=pathlib.Path,
        help="backup directory (default: directory containing the database)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        metavar="SECONDS",
        help="repeat the backup continuously at this interval",
    )
    args = parser.parse_args(argv)

    if args.interval is not None and args.interval <= 0:
        parser.error("interval must be positive")

    try:
        if args.interval is None:
            backup = backup_database(args.database, args.output_dir)
            print(backup)
        else:
            print(f"Backing up {args.database} every {args.interval:g}s", flush=True)
            while True:
                try:
                    backup = backup_database(args.database, args.output_dir)
                    print(backup, flush=True)
                except (sqlite3.Error, OSError) as exc:
                    print(f"Backup failed: {exc}", flush=True)
                time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    except (sqlite3.Error, OSError, FileNotFoundError) as exc:
        parser.error(str(exc))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
