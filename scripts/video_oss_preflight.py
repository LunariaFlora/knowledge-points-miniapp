"""Read-only inventory and conversion gate before an OSS migration.

No credentials, uploads, database writes or media deletions are performed.
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3


def inventory(database, uploads):
    root = Path(uploads).resolve(strict=True)
    database = Path(database).resolve(strict=True)
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as connection:
        rows = connection.execute(
            'SELECT id, media_url FROM videos WHERE deleted_at IS NULL ORDER BY id'
        ).fetchall()
        cloud = {}
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='media_pairs'").fetchone():
            cloud = {row[0]: row[1:] for row in connection.execute('''
                SELECT p.source_name,p.playback_name,s.byte_size,t.byte_size FROM media_pairs p
                JOIN media_objects s ON s.local_name=p.source_name
                JOIN media_objects t ON t.local_name=p.playback_name''')}
    entries = []
    unique_files = {}
    for ident, url in rows:
        entry = {'video_id': ident, 'state': 'UNSUPPORTED_SOURCE'}
        if not str(url).startswith('/media/uploads/'):
            entries.append(entry)
            continue
        relative = str(url).removeprefix('/media/uploads/')
        source = root / relative
        if (Path(relative).name != relative or source.is_symlink()
                or source.resolve().parent != root
                or source.suffix.lower() not in ('.mp4', '.webm')):
            entry['state'] = 'INVALID_SOURCE'
            entries.append(entry)
            continue
        entry['source'] = source.name
        if source.name in cloud:
            playback, source_bytes, playback_bytes = cloud[source.name]
            entry.update(state='READY_OSS', playback=playback, source_bytes=source_bytes,
                         playback_bytes=playback_bytes)
            unique_files[source.name] = source_bytes
            unique_files[playback] = playback_bytes
            entries.append(entry)
            continue
        if not source.is_file():
            entry['state'] = 'MISSING_SOURCE'
            entries.append(entry)
            continue
        entry['source_bytes'] = source.stat().st_size
        playback = None
        for suffix, marker_suffix in (('.v2.mobile.mp4', '.v2-activated'),
                                      ('.pilot.mobile.mp4', '.pilot-ready')):
            candidate = root / (source.stem + suffix)
            marker = root / (source.stem + marker_suffix)
            if (candidate.is_file() and not candidate.is_symlink()
                    and candidate.stat().st_size > 0 and marker.is_file()):
                playback = candidate
                break
        if playback is None:
            entry['state'] = 'WAITING_FOR_CONVERSION'
        else:
            entry.update(state='READY', playback=playback.name,
                         playback_bytes=playback.stat().st_size)
            unique_files[source.name] = source.stat().st_size
            unique_files[playback.name] = playback.stat().st_size
        entries.append(entry)
    ready = sum(entry['state'] in ('READY', 'READY_OSS') for entry in entries)
    return {'active_video_count': len(entries), 'ready_count': ready,
            'oss_video_count': sum(entry['state'] == 'READY_OSS' for entry in entries),
            'conversion_gate_passed': bool(entries) and ready == len(entries),
            'ready_source_and_playback_bytes': sum(unique_files.values()),
            'note': 'Conversion gate only; OSS upload, integrity and playback checks remain required.',
            'videos': entries}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True)
    parser.add_argument('--uploads', required=True)
    args = parser.parse_args()
    result = inventory(args.database, args.uploads)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result['conversion_gate_passed'] else 2)
