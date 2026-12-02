"""Import/export against real HTTP and an isolated database; no production writes."""
import base64
import copy
import io
import json
import shutil
import subprocess
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import test_video_batch_upload as fixture
from app import server, quiz, quiz_workflow

SRT = '1\n00:00:00,000 --> 00:00:03,000\n苹果是水果。\n\n2\n00:00:04,000 --> 00:00:07,000\n杯子用来装水。\n\n3\n00:00:08,000 --> 00:00:11,000\n书本放在书架。\n'


class QuizWorkflowTests(unittest.TestCase):
    setUp = fixture.VideoBatchTests.setUp
    tearDown = fixture.VideoBatchTests.tearDown

    def request(self, operation, body, token=True):
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['Authorization'] = 'Bearer ' + self.client.token
        req = Request(self.client.base_url + '/api/admin/videos/1/quiz/' + operation,
                      data=json.dumps(body, ensure_ascii=False).encode(), headers=headers)
        try:
            with urlopen(req, timeout=10) as res:
                return res.status, json.load(res)
        except HTTPError as err:
            return err.code, json.load(err)

    def prepare(self):
        status, result = self.request('task', {'subtitleText': SRT})
        self.assertEqual(status, 200, result)
        archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(result['contentBase64'])))
        manifest_path = next(n for n in archive.namelist() if n.endswith('/manifest.json'))
        manifest = json.loads(archive.read(manifest_path))
        self.draft = manifest['deliveryTemplate']
        self.draft['items'][0]['questions'] = [dict(
            id=f'q{i}', type='text', prompt=prompt, answers=[answer], caseSensitive=False,
            explanation=quote, evidence=dict(startSeconds=start, endSeconds=end, quote=quote))
            for i, (prompt, answer, quote, start, end) in enumerate([
                ('苹果属于____。', '水果', '苹果是水果。', 0, 3),
                ('____用来装水。', '杯子', '杯子用来装水。', 4, 7),
                ('书本放在____。', '书架', '书本放在书架。', 8, 11)], 1)]
        return archive, manifest

    def test_package_metadata_and_portable_checker(self):
        archive, manifest = self.prepare()
        actual = self.client.request('GET', '/api/admin/videos/1/quiz')
        self.assertEqual(self.draft['items'][0]['videoTitle'], actual['title'])
        self.assertEqual(self.draft['items'][0]['expectedRevision'], actual['revision'])
        self.assertEqual(manifest['unlockPercent'], actual['unlockPercent'])
        toolkit_result = self.client.request('POST', '/api/admin/quiz/toolkit', {})
        toolkit = zipfile.ZipFile(io.BytesIO(base64.b64decode(toolkit_result['contentBase64'])))
        self.assertIn('SKILL.md', toolkit.namelist())
        self.assertFalse(any(n.endswith('.cmd') or 'workbench' in n for n in toolkit.namelist()))
        self.assertFalse(any(n.endswith('.ps1') or '/rules/' in n for n in archive.namelist()))
        material = archive.read(f"{manifest['job']}/本次视频材料.md").decode('utf-8')
        sections = material.split('```json\n')
        portable_manifest = json.loads(sections[-2].split('\n```')[0])
        self.assertEqual(portable_manifest, json.loads(archive.read(f"{manifest['job']}/input/manifest.json")))
        self.assertNotIn('R15 输入隔离', material)
        self.assertIn('R15 输入隔离', toolkit.read('rules/rules.md').decode())
        for bundle in [toolkit, archive]:
            for name in bundle.namelist():
                self.assertNotIn(self.client.token.encode(), bundle.read(name))
                self.assertNotIn(self.password.encode(), bundle.read(name))
        toolkit.extractall(self.root / '中文 工作包')
        package = self.root / '中文 工作包'
        archive.extractall(package / '待出题')
        output = package / '待出题' / manifest['job'] / 'output'
        (output / manifest['outputFilename']).write_text(json.dumps(self.draft, ensure_ascii=False), encoding='utf-8')
        (output / 'review.md').write_text('结构测试，未发布。', encoding='utf-8')
        if shutil.which('powershell.exe'):
            run = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                str(package / 'scripts/agent.ps1'), '-Action', 'Check', '-Job', manifest['job']], capture_output=True)
            report = json.loads((output / 'check.json').read_text('utf-8-sig'))
            self.assertEqual(run.returncode, 0, report)
            self.assertEqual(report['status'], 'NEEDS_REVIEW')

    def test_title_filenames_are_safe_and_tasks_do_not_collide(self):
        source = server.ROOT / 'tools/video-quiz-agent'
        video = dict(id=33, title='中国网《中国访谈》: /钟南山*?\\' + '长标题' * 50, duration_seconds=20)
        configs = dict(revision=0, unlockPercent=80)
        job1, data1 = quiz_workflow.task_package(video, configs, SRT, source)
        job2, data2 = quiz_workflow.task_package(video, configs, SRT, source)
        self.assertNotEqual(job1, job2)
        kit = zipfile.ZipFile(io.BytesIO(quiz_workflow.toolkit_package(source)))
        kit.extractall(self.root)
        target = self.root / '待出题'
        for job, data in [(job1, data1), (job2, data2)]:
            z = zipfile.ZipFile(io.BytesIO(data)); z.extractall(target)
            m = json.loads(z.read(f'{job}/input/manifest.json'))
            self.assertIn('中国网《中国访谈》', m['outputFilename'])
            self.assertNotRegex(m['outputFilename'], r'[<>:"/\\|?*]')
            self.assertLess(len(m['outputFilename']), 100)
            self.assertEqual(m['deliveryTemplate']['items'][0]['videoTitle'], video['title'])
            self.assertIn(job, z.read(f'{job}/任务指令.txt').decode())
        self.assertTrue((target / job1 / 'input/manifest.json').exists())
        self.assertTrue((target / job2 / 'input/manifest.json').exists())

    def test_toolkit_requires_login(self):
        req = Request(self.client.base_url + '/api/admin/quiz/toolkit', data=b'{}', headers={'Content-Type':'application/json'})
        with self.assertRaises(HTTPError) as caught:
            urlopen(req, timeout=10)
        self.assertEqual(caught.exception.code, 401)

    def test_preview_then_save_and_replay_protection(self):
        self.prepare()
        before = self.client.request('GET', '/api/admin/videos/1/quiz')
        status, preview = self.request('import-preview', {'draft': self.draft})
        self.assertEqual(status, 200, preview)
        self.assertEqual(self.client.request('GET', '/api/admin/videos/1/quiz'), before)
        self.assertEqual(self.request('import', {'draft': self.draft})[0], 400)
        status, saved = self.request('import', {'draft': self.draft, 'confirmed': True})
        self.assertEqual(status, 200, saved)
        self.assertEqual(saved['revision'], before['revision'] + 1)
        actual = self.client.request('GET', '/api/admin/videos/1/quiz')
        self.assertEqual(len(actual['questions']), 3)
        listed = next(v for v in self.client.request('GET', '/api/admin/videos')['items'] if v['id']==1)
        self.assertEqual(listed['quizQuestionCount'], 3)
        self.assertNotIn('_quiz_questions', listed)
        self.assertNotIn('questions_json', listed)
        public = json.dumps(quiz.public_questions(actual['questions']))
        self.assertNotIn('answers', public)
        self.assertNotIn('explanation', public)
        self.assertNotIn('evidence', public)
        with server.database() as db:
            audit = db.execute("SELECT * FROM admin_operation_logs WHERE action='IMPORT' AND target_type='VIDEO_QUIZ'").fetchall()
            self.assertEqual(len(audit), 1)
            self.assertIn('sourceDigest', str(dict(audit[0])))
        self.assertEqual(self.request('import', {'draft': self.draft, 'confirmed': True})[0], 409)
        self.assertEqual(self.client.request('GET', '/api/admin/videos/1/quiz'), actual)

    def test_full_video_evidence_and_reviewed_edits_save_without_changing_unlock(self):
        _, manifest = self.prepare()
        item = self.draft['items'][0]
        self.assertEqual(manifest['evidenceLimitSeconds'], item['durationSeconds'])
        before = self.client.request('GET', '/api/admin/videos/1/quiz')
        question = item['questions'][0]
        question['evidence'].update(startSeconds=item['durationSeconds'] - 5, endSeconds=item['durationSeconds'])
        status, preview = self.request('import-preview', {'draft': self.draft})
        self.assertEqual(status, 200, preview)
        self.assertEqual(self.client.request('GET', '/api/admin/videos/1/quiz'), before)
        question.update(type='single', prompt='修改后的题目？', options=[dict(id='a', text='修改后的选项'), dict(id='b', text='另一个选项')], answers=['b'], explanation='重新核对后的说明')
        question.pop('caseSensitive')
        status, saved = self.request('import', {'draft': self.draft, 'confirmed': True})
        self.assertEqual(status, 200, saved)
        self.assertEqual(saved['questions'][0]['prompt'], question['prompt'])
        self.assertEqual(saved['questions'][0]['options'], question['options'])
        self.assertEqual(saved['questions'][0]['answers'], ['b'])
        self.assertEqual(saved['unlockPercent'], before['unlockPercent'])
        with server.database() as db:
            audit = db.execute("SELECT * FROM admin_operation_logs WHERE action='IMPORT' AND target_type='VIDEO_QUIZ'").fetchone()
            self.assertIn('重新核对后的说明', str(dict(audit)))

    def test_wrong_file_and_metadata_rejected_without_writes(self):
        self.prepare()
        before = self.client.request('GET', '/api/admin/videos/1/quiz')
        mutations = [lambda d: d['items'][0].update(videoId=999),
                     lambda d: d['items'][0].update(durationSeconds=999999),
                     lambda d: d['items'][0].update(videoTitle='wrong'),
                     lambda d: d['items'][0].update(questions=[]),
                     lambda d: d['items'][0]['questions'][0].update(type='multiple'),
                     lambda d: d['items'][0]['questions'][0]['evidence'].update(endSeconds=999999),
                     lambda d: d['items'][0].update(sourceDigest='bad'),
                     lambda d: d.update(demo=True)]
        for mutate in mutations:
            draft = copy.deepcopy(self.draft)
            mutate(draft)
            with self.subTest(draft=draft):
                self.assertEqual(self.request('import', {'draft': draft, 'confirmed': True})[0], 400)
        self.assertEqual(self.client.request('GET', '/api/admin/videos/1/quiz'), before)

    def test_access_control_and_srt_errors(self):
        for operation in ('task', 'import-preview', 'import'):
            self.assertEqual(self.request(operation, {}, token=False)[0], 401)
        for subtitle in ('not srt', SRT.replace('00:00:03,000', '00:00:00,000'), SRT.replace('00:00:11,000', '99:00:11,000')):
            self.assertEqual(self.request('task', {'subtitleText': subtitle})[0], 400)
        with server.database() as db:
            db.execute("UPDATE staff_users SET role='STORE_VERIFIER' WHERE username='admin'")
        for operation in ('task', 'import-preview', 'import'):
            self.assertEqual(self.request(operation, {})[0], 403)

    def test_concurrent_save_only_one_wins(self):
        self.prepare()
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.request('import', {'draft': self.draft, 'confirmed': True}), range(2)))
        self.assertEqual(sorted(r[0] for r in results), [200, 409])

    def test_manual_edit_after_preview_blocks_stale_import(self):
        self.prepare()
        self.assertEqual(self.request('import-preview', {'draft': self.draft})[0], 200)
        model = self.client.request('GET', '/api/admin/videos/1/quiz')
        model['unlockPercent'] = 90
        saved = self.client.request('PUT', '/api/admin/videos/1/quiz', model)
        self.assertEqual(self.request('import', {'draft': self.draft, 'confirmed': True})[0], 409)
        self.assertEqual(self.client.request('GET', '/api/admin/videos/1/quiz'), saved)


if __name__ == '__main__':
    unittest.main()
