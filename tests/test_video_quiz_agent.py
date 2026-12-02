"""Maintainer-only tests. Employees need Windows PowerShell, not Python."""
import copy
import io
import zipfile
import hashlib
from app import quiz_workflow
import json
import shutil
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / 'tools/video-quiz-agent'


@unittest.skipUnless(shutil.which('powershell.exe'), 'Windows PowerShell required')
class PortableQuizAgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='出题助手 test ')
        self.root = Path(self.temp.name)
        toolkit = zipfile.ZipFile(io.BytesIO(quiz_workflow.toolkit_package(SOURCE)))
        toolkit.extractall(self.root)
        subtitle = '1\n00:00:00,000 --> 00:00:03,000\n苹果是水果。\n\n2\n00:00:04,000 --> 00:00:07,000\n杯子用来装水。\n\n3\n00:00:17,000 --> 00:00:19,000\n书本放在书架。\n'
        self.job, content = quiz_workflow.task_package(
            dict(id=123, title='结构检查样本', duration_seconds=20), dict(revision=0, unlockPercent=80), subtitle, SOURCE)
        self.archive = self.root / '中文 材料.zip'
        self.archive.write_bytes(content)
        zipfile.ZipFile(io.BytesIO(content)).extractall(self.root / '待出题')
        self.jobdir = self.root / '待出题' / self.job
        self.manifest = json.loads((self.jobdir / 'input/manifest.json').read_text('utf-8'))
        self.filename = self.manifest['outputFilename']
        self.draft = self.manifest['deliveryTemplate']
        self.draft['items'][0]['questions'] = [dict(
            id=f'q{i}', type='text', prompt=prompt, answers=[answer], caseSensitive=False,
            explanation=quote, evidence=dict(startSeconds=start, endSeconds=end, quote=quote))
            for i, (prompt, answer, quote, start, end) in enumerate([
                ('苹果属于____。', '水果', '苹果是水果。', 0, 3),
                ('____用来装水。', '杯子', '杯子用来装水。', 4, 7),
                ('书本放在____。', '书架', '书本放在书架。', 17, 19)], 1)]
        (self.jobdir / 'output/review.md').write_text('仅为结构测试，不是生产题目。', encoding='utf-8')

    def tearDown(self):
        self.temp.cleanup()

    def run_script(self, action, *args):
        return subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                               '-File', str(self.root / 'scripts/agent.ps1'), '-Action', action, *args],
                              capture_output=True, text=True, encoding='utf-8', errors='replace')

    def check(self, expected, fragment=None):
        (self.jobdir / 'output' / self.filename).write_text(json.dumps(self.draft, ensure_ascii=False), encoding='utf-8')
        p = self.run_script('Check', '-Job', self.job)
        report = json.loads((self.jobdir / 'output/check.json').read_text('utf-8'))
        self.assertEqual(report['status'], expected, report)
        self.assertEqual(p.returncode, 0 if expected == 'NEEDS_REVIEW' else 2)
        self.assertFalse(report['contentApproval'])
        if fragment:
            self.assertTrue(any(fragment in e for e in report['errors']), report)

    def test_valid_portable_path_and_repeat_check(self):
        self.check('NEEDS_REVIEW')
        self.check('NEEDS_REVIEW')

    def rewrite_manifest(self):
        path = self.jobdir / 'input/manifest.json'
        path.write_text(json.dumps(self.manifest, ensure_ascii=False), encoding='utf-8')
        lock_path = self.jobdir / 'input-lock.json'
        lock = json.loads(lock_path.read_text('utf-8'))
        lock['manifest'] = hashlib.sha256(path.read_bytes()).hexdigest()
        lock_path.write_text(json.dumps(lock), encoding='utf-8')

    def test_incompatible_toolkit_rejected(self):
        self.manifest['requiredToolkitVersion'] = '99.0'
        self.rewrite_manifest()
        self.check('BLOCKED', '版本不兼容')

    def test_previous_material_version_remains_usable(self):
        self.manifest['requiredToolkitVersion'] = '0.5'
        self.rewrite_manifest()
        self.check('NEEDS_REVIEW')

    def test_four_choices_and_explicit_custom_counts(self):
        q = self.draft['items'][0]['questions'][0]
        q.pop('caseSensitive')
        for count in (4, 3, 2, 10, 1, 11):
            q.update(type='single', prompt='苹果属于什么？',
                     options=[dict(id=f'o{i}', text=f'选项{i}') for i in range(count)],
                     answers=['o0'], distractorReasons={f'o{i}': '依据原文排除' for i in range(1, count)})
            self.check('NEEDS_REVIEW' if 2 <= count <= 10 else 'BLOCKED')

    def test_unsafe_output_filename_rejected(self):
        self.manifest['outputFilename'] = '../outside.json'
        self.rewrite_manifest()
        self.check('BLOCKED', '文件名无效')
        self.assertFalse((self.jobdir / 'outside.json').exists())

    def test_wrong_video(self):
        self.draft['items'][0]['videoId'] = 999
        self.check('BLOCKED', 'videoId')

    def test_evidence_wrong_time(self):
        self.draft['items'][0]['questions'][0]['evidence']['startSeconds'] = 1
        self.check('BLOCKED', '引用不在')

    def test_evidence_outside_video(self):
        self.draft['items'][0]['questions'][0]['evidence']['endSeconds'] = 21
        self.check('BLOCKED', '时间超范围')

    def test_modified_input(self):
        (self.jobdir / 'input/字幕.srt').write_text('modified', encoding='utf-8')
        self.check('BLOCKED', '阅读字幕被修改')

    def test_legacy_string_options_rejected(self):
        q = self.draft['items'][0]['questions'][0]
        q.update(type='single', options=['水果', '杯子', '书架'], answers=['水果'])
        q.pop('caseSensitive')
        self.check('BLOCKED', '选项必须是')

    def test_no_review_rejected(self):
        (self.jobdir / 'output/review.md').unlink()
        self.check('BLOCKED', 'review.md')

    def test_unknown_fields_rejected(self):
        self.draft['approved'] = True
        self.check('BLOCKED', '未定义字段')

    def test_attachment_import_and_check_without_workspace(self):
        folders = []
        for _ in range(2):
            result = self.run_script('Import', '-Archive', str(self.archive))
            self.assertEqual(result.returncode, 0, result.stderr)
            info = json.loads(result.stdout)
            folder = Path(info['taskDir'])
            folders.append(folder)
            self.addCleanup(shutil.rmtree, folder.parent)
            self.assertEqual(info['job'], self.job)
            (folder / 'output' / self.filename).write_text(json.dumps(self.draft, ensure_ascii=False), encoding='utf-8')
            (folder / 'output/review.md').write_text('结构检查', encoding='utf-8')
            checked = self.run_script('Check', '-TaskDir', str(folder))
            self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertNotEqual(folders[0], folders[1])

    def test_attachment_rejects_path_escape_and_modified_material(self):
        original = self.archive.read_bytes()
        for replace_name, replacement in [('input/cues.json', b'[]'), ('input/manifest.json', None)]:
            with zipfile.ZipFile(io.BytesIO(original)) as source, zipfile.ZipFile(self.archive, 'w') as target:
                for entry in source.infolist():
                    name, data = entry.filename, source.read(entry)
                    if name.endswith(replace_name):
                        if replacement is None:
                            name = self.job + '/../outside.json'
                        else:
                            data = replacement
                    target.writestr(name, data)
            result = self.run_script('Import', '-Archive', str(self.archive))
            self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / 'outside.json').exists())


class PythonQuizAgentTests(PortableQuizAgentTests):
    """Same contract tested using only Python's standard library."""
    __unittest_skip__ = False

    def run_script(self, action, *args):
        args = list(args)
        if '-Job' in args:
            args = ['--task-dir', str(self.jobdir)]
        else:
            args = [{'-TaskDir': '--task-dir', '-Archive': '--archive'}.get(a, a) for a in args]
        return subprocess.run([sys.executable, '-X', 'utf8', str(self.root / 'scripts/agent.py'), action.lower(), *args],
                              capture_output=True, text=True, encoding='utf-8', errors='replace')

    def check(self, expected, fragment=None):
        # Wording differs between native Windows and portable implementations.
        super().check(expected)


if __name__ == '__main__':
    unittest.main()
