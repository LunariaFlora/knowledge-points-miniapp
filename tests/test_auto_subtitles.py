import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from test_video_batch_upload import VideoBatchTests
from app import server, auto_subtitles as subtitles
from scripts.video_batch_upload import UploadError, Client


class AutoSubtitleTests(VideoBatchTests):
    def setUp(self):
        super().setUp()
        self.patches.append(patch.object(server, 'DEV_ENDPOINTS_ENABLED', True))
        self.patches[-1].start()
        self.public = Client(self.client.base_url)
        self.created = self.client.request('POST', '/api/admin/videos', {
            'title': '字幕测试', 'summary': '自动识别', 'mediaUrl': '/media/uploads/captions.mp4',
            'durationSeconds': 120, 'status': 'PUBLISHED'})
        self.vid = self.created['id']
        self.provider = Mock()
        self.provider.submit.return_value = 'task-12345678'
        self.provider.poll.return_value = {'task_status': 'SUCCEEDED', 'results': [
            {'subtask_status': 'SUCCEEDED', 'transcription_url': 'https://example.aliyuncs.com/result'}]}
        self.provider.result.return_value = {'transcripts': [{'sentences': [
            {'begin_time': 1000, 'end_time': 3500, 'text': '氢氧知识'}]}]}

    def job(self):
        with server.database() as db:
            return dict(db.execute('SELECT * FROM subtitle_jobs WHERE video_id=?', (self.vid,)).fetchone())

    def run_job(self):
        with server.database() as db:
            db.execute('UPDATE subtitle_jobs SET next_poll=0 WHERE video_id=?', (self.vid,))
        return subtitles.process_one(server.database, self.provider)

    def video_detail(self):
        return self.public.request('GET', f'/api/videos/{self.vid}?userId=1')

    def test_success_is_saved_once_and_lists_stay_small(self):
        self.run_job(); self.run_job(); self.run_job()
        self.assertEqual(self.provider.submit.call_count, 1)
        self.assertEqual(self.job()['state'], 'READY')
        self.assertEqual(self.video_detail()['subtitleCues'], [{'start': 1.0, 'end': 3.5, 'text': '氢氧知识'}])
        self.assertNotIn('autoSubtitle', self.video_detail())
        items = self.public.request('GET', '/api/snapshot?userId=1')['videos']
        item = next(v for v in items if v['id'] == self.vid)
        self.assertEqual(item['subtitleCues'], [])
        self.assertEqual(item['subtitleCount'], 1)
        self.client.request('PATCH', f'/api/admin/videos/{self.vid}', {'title': '修改标题'})
        self.assertEqual(len(self.video_detail()['subtitleCues']), 1)
        with server.database() as db: subtitles.backfill(db)
        self.assertEqual(self.job()['state'], 'READY')

    def test_no_balance_and_missing_key_are_silent_for_viewers(self):
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': ''}):
            self.assertFalse(subtitles.process_one(server.database))
        self.provider.submit.side_effect = subtitles.ProviderError('Arrearage')
        self.run_job()
        self.assertEqual(self.job()['state'], 'FAILED')
        public = self.video_detail()
        self.assertEqual(public['subtitleCues'], [])
        self.assertNotIn('Arrearage', json.dumps(public))
        admin = self.client.request('GET', f'/api/admin/videos/{self.vid}')
        self.assertEqual(admin['autoSubtitle']['error_code'], 'Arrearage')
        with self.assertRaises(UploadError):
            self.public.request('POST', f'/api/admin/videos/{self.vid}/auto-subtitles', {})
        self.provider.submit.side_effect = None
        self.client.request('POST', f'/api/admin/videos/{self.vid}/auto-subtitles', {})
        self.run_job(); self.run_job()
        self.assertEqual(self.job()['state'], 'READY')

    def test_ambiguous_submit_is_not_automatically_recharged(self):
        self.provider.submit.side_effect = TimeoutError()
        self.run_job(); self.run_job()
        self.assertEqual(self.provider.submit.call_count, 1)
        self.assertEqual(self.job()['state'], 'UNKNOWN')
        with self.assertRaises(UploadError):
            self.client.request('POST', f'/api/admin/videos/{self.vid}/auto-subtitles', {})

    def test_poll_failure_resumes_same_task_and_manual_override_wins(self):
        self.run_job()
        self.provider.poll.side_effect = TimeoutError()
        self.run_job()
        self.assertEqual(self.job()['state'], 'RUNNING')
        self.assertEqual(self.provider.submit.call_count, 1)
        self.provider.poll.side_effect = None
        def result(_url):
            self.client.request('PATCH', f'/api/admin/videos/{self.vid}', {
                'subtitleCues': [{'start': 0, 'end': 2, 'text': '人工校对'}]})
            return {'transcripts': []}
        self.provider.result.side_effect = result
        self.run_job()
        self.assertEqual(self.video_detail()['subtitleCues'][0]['text'], '人工校对')
        self.assertEqual(self.job()['state'], 'DISABLED')

    def test_source_replacement_drops_stale_subtitles_and_requeues(self):
        self.run_job(); self.run_job()
        self.client.request('PATCH', f'/api/admin/videos/{self.vid}', {'mediaUrl': '/media/uploads/new.mp4'})
        self.assertEqual(self.video_detail()['subtitleCues'], [])
        self.assertEqual(self.job()['state'], 'QUEUED')
        self.assertEqual(self.job()['task_id'], '')

    def test_parallel_workers_only_submit_once(self):
        entered, release = threading.Event(), threading.Event()
        def submit(_source):
            entered.set(); release.wait(timeout=5); return 'task-12345678'
        self.provider.submit.side_effect = submit
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(subtitles.process_one, server.database, self.provider)
            self.assertTrue(entered.wait(timeout=5))
            self.assertFalse(subtitles.process_one(server.database, self.provider))
            release.set(); first.result(timeout=5)
        self.assertEqual(self.provider.submit.call_count, 1)

    def test_restart_preserves_pending_task_and_expired_submit_is_uncertain(self):
        self.run_job()
        with server.database() as db: subtitles.backfill(db)
        self.run_job()
        self.assertEqual(self.provider.submit.call_count, 1)
        with server.database() as db:
            db.execute("UPDATE subtitle_jobs SET state='SUBMITTING',lease_until=1 WHERE video_id=?", (self.vid,))
        self.run_job()
        self.assertEqual(self.job()['state'], 'UNKNOWN')
        self.assertEqual(self.provider.submit.call_count, 1)

    def test_empty_or_invalid_recognition_does_not_expose_controls(self):
        self.provider.result.return_value = {'transcripts': []}
        self.run_job(); self.run_job()
        self.assertEqual(self.job()['state'], 'EMPTY')
        self.assertEqual(self.video_detail()['subtitleCues'], [])
        with self.assertRaises(subtitles.ProviderError):
            subtitles.parse_cues({'transcripts': [{'sentences': [
                {'begin_time': -100, 'end_time': 1000, 'text': '无效'}]}]}, 120)


for _name in tuple(dir(VideoBatchTests)):
    if _name.startswith('test_'): setattr(AutoSubtitleTests, _name, None)
del VideoBatchTests
