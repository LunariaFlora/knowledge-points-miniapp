from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app.server as server


class LegacySchemaMigrationTests(unittest.TestCase):
    def test_legacy_video_reward_columns_are_backfilled_without_losing_progress(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "legacy.sqlite3"
            connection = sqlite3.connect(database_path)
            connection.executescript(
                """
                CREATE TABLE videos (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  title TEXT NOT NULL,
                  summary TEXT NOT NULL,
                  cover_url TEXT NOT NULL DEFAULT '',
                  media_url TEXT NOT NULL,
                  category TEXT NOT NULL,
                  duration_seconds INTEGER NOT NULL,
                  total_points INTEGER NOT NULL DEFAULT 0,
                  status TEXT NOT NULL DEFAULT 'PUBLISHED',
                  tags TEXT NOT NULL DEFAULT ''
                );
                INSERT INTO videos
                  (title, summary, media_url, category, duration_seconds, total_points)
                VALUES ('旧视频', '保留旧数据', 'https://example.com/video.mp4', '科普', 120, 4);

                CREATE TABLE watch_progress (
                  user_id INTEGER NOT NULL,
                  video_id INTEGER NOT NULL,
                  valid_seconds INTEGER NOT NULL DEFAULT 0,
                  rewarded_points INTEGER NOT NULL DEFAULT 0,
                  last_watched_at TEXT,
                  PRIMARY KEY (user_id, video_id)
                );
                INSERT INTO watch_progress
                  (user_id, video_id, valid_seconds, rewarded_points)
                VALUES (1, 1, 90, 3);
                """
            )
            connection.commit()
            connection.close()

            with patch.object(server, "DB_PATH", database_path):
                server.initialize_database()

            connection = sqlite3.connect(database_path)
            video = connection.execute(
                "SELECT reward_interval_seconds, reward_points FROM videos WHERE id=1"
            ).fetchone()
            progress = connection.execute(
                "SELECT valid_seconds, rewarded_units FROM watch_progress WHERE user_id=1 AND video_id=1"
            ).fetchone()
            connection.close()

            self.assertEqual(video, (30, 1))
            self.assertEqual(progress, (90, 3))


if __name__ == "__main__":
    unittest.main(verbosity=2)
