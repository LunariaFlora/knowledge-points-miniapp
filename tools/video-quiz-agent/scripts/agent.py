"""Video quiz attachment import/check. Python standard library only; no network."""
import argparse
import hashlib
import json
import math
import re
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = {'本次视频材料.md', '任务指令.txt', 'input/原始字幕.srt', 'input/字幕.srt',
           'input/cues.json', 'input/manifest.json', 'input-lock.json', 'state.json', 'output/'}
LOCKS = dict(manifest='input/manifest.json', cues='input/cues.json',
             raw='input/原始字幕.srt', reading='input/字幕.srt')


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def need(condition, message):
    if not condition:
        raise ValueError(message)


def inputs(folder):
    lock = read(folder / 'input-lock.json')
    for key, name in LOCKS.items():
        need(hashlib.sha256((folder / name).read_bytes()).hexdigest() == lock.get(key), '输入材料被修改：' + name)
    m, t = read(folder / 'input/manifest.json'), read(ROOT / 'toolkit.json')
    need(m.get('requiredToolkitVersion') in ('0.5', t['toolkitVersion']) and
         m.get('taskFormatVersion') == t['taskFormatVersion'] and m.get('ruleVersion') == t['ruleVersion'],
         '材料与技能版本不兼容，请更新视频出题技能。')
    need(isinstance(m.get('job'), str) and re.fullmatch(r'v[1-9]\d*-[a-f0-9]{10}', m['job']), '任务编号无效')
    filename = m.get('outputFilename')
    need(isinstance(filename, str) and len(filename) <= 180 and
         re.fullmatch(r'题库-[^<>:"/\\|?*\x00-\x1f]+\.json', filename) and filename.endswith('-' + m['job'] + '.json'),
         '题库文件名无效')
    return m


def import_archive(path):
    need(path.is_file() and path.stat().st_size <= 8 * 1024 * 1024, '请选择不超过8MB的视频材料压缩包')
    with zipfile.ZipFile(path) as z:
        need(len(z.infolist()) == len(ALLOWED), '材料文件数量不符')
        entries, job, total = {}, None, 0
        for entry in z.infolist():
            match = re.fullmatch(r'(v[1-9]\d*-[a-f0-9]{10})/(.+)', entry.filename)
            need(match is not None, '材料路径无效')
            task, relative = match.groups()
            need(job is None or job == task, '压缩包不能混合多个任务')
            job = task
            need(relative in ALLOWED and relative not in entries and entry.file_size <= 8 * 1024 * 1024,
                 '压缩包含不允许或重复的文件')
            total += entry.file_size
            need(total <= 20 * 1024 * 1024, '解压后的材料过大')
            entries[relative] = entry
        folder = Path(tempfile.mkdtemp(prefix='video-quiz-')) / job
        (folder / 'input').mkdir(parents=True)
        (folder / 'output').mkdir()
        for name, entry in entries.items():
            if not name.endswith('/'):
                # Only allowlisted regular files, never execute or preserve links from ZIP.
                (folder / name).write_bytes(z.read(entry))
    m = inputs(folder)
    need(m['job'] == job, '压缩包任务与内容不符')
    return dict(taskDir=str(folder), manifestPath=str(folder / 'input/manifest.json'),
                outputFilename=m['outputFilename'], job=job)


def keys(obj, allowed):
    need(isinstance(obj, dict) and not set(obj) - set(allowed), '包含未定义字段或对象格式错误')


def compact(text):
    return re.sub(r'\s', '', text)


def text(value, low=1, high=2000):
    return isinstance(value, str) and low <= len(value.strip()) <= high


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}', value)


def validate(folder):
    m = inputs(folder)
    path = folder / 'output' / m['outputFilename']
    need(path.is_file() and path.stat().st_size <= 900 * 1024, '题库尚未生成或文件超过900KB')
    d, template = read(path), m['deliveryTemplate']
    keys(d, template)
    for key in set(template) - {'items'}:
        need(type(d.get(key)) is type(template[key]) and d.get(key) == template[key], '题库元信息不匹配：' + key)
    need(isinstance(d.get('items'), list) and len(d['items']) == 1, '题库仅能包含一条视频')
    v, expected = d['items'][0], template['items'][0]
    keys(v, expected)
    for key in set(expected) - {'questions'}:
        need(type(v.get(key)) is type(expected[key]) and v.get(key) == expected[key], '视频对应关系不匹配：' + key)
    need(isinstance(v.get('questions'), list) and 3 <= len(v['questions']) <= 6, '必须有3到6道题')
    cues, ids, prompts = read(folder / 'input/cues.json'), set(), set()
    for q in v['questions']:
        need(isinstance(q, dict), '题目格式错误')
        need(identifier(q.get('id')) and q['id'] not in ids, '题目编号无效或重复')
        ids.add(q['id'])
        need(text(q.get('prompt'), high=60) and compact(q['prompt']) not in prompts, '题干为空、重复或超过60字')
        prompts.add(compact(q['prompt']))
        need(text(q.get('explanation')), '缺少解析或解析过长')
        need(q.get('type') in ('single', 'text'), '只允许单选或填空')
        need(isinstance(q.get('answers'), list) and 1 <= len(q['answers']) <= 20, '答案必须是数组')
        base = ['id', 'type', 'prompt', 'answers', 'explanation', 'evidence']
        if q['type'] == 'single':
            keys(q, base + ['options', 'distractorReasons'])
            need(isinstance(q.get('options'), list) and 2 <= len(q['options']) <= 10, '单选须有2至10个选项对象，默认4个')
            oids, texts = set(), set()
            for o in q['options']:
                keys(o, ['id', 'text'])
                need(identifier(o.get('id')) and o['id'] not in oids, '选项编号无效或重复')
                need(text(o.get('text'), high=25) and compact(o['text']) not in texts, '选项为空、过长或重复')
                oids.add(o['id'])
                texts.add(compact(o['text']))
            need(len(q['answers']) == 1 and isinstance(q['answers'][0], str) and q['answers'][0] in oids,
                 '单选答案必须是唯一选项ID')
            reasons = q.get('distractorReasons')
            need(isinstance(reasons, dict) and all(text(reasons.get(i)) for i in oids - set(q['answers'])), '缺少干扰项排除依据')
        else:
            keys(q, base + ['caseSensitive'])
            need(q.get('caseSensitive') is False, '填空caseSensitive须为false')
            need(len(re.findall(r'(?<!_)____(?!_)', q['prompt'])) == 1, '填空只留一个四下划线空位')
            need(all(text(a, 2, 8) for a in q['answers']), '填空答案应为2到8字')
        e = q.get('evidence')
        keys(e, ['startSeconds', 'endSeconds', 'quote'])
        start, end = e.get('startSeconds'), e.get('endSeconds')
        need(all(type(n) in (float, int) and math.isfinite(n) for n in (start, end)) and
             0 <= start < end <= m['evidenceLimitSeconds'], '证据时间超范围或无效')
        need(text(e.get('quote')), '缺少原文引用')
        span = ' '.join(c['text'] for c in cues if c['startSeconds'] >= start - .002 and c['endSeconds'] <= end + .002)
        need(compact(e['quote']) in compact(span), '引用不在所填时间段原文中')
    need((folder / 'output/review.md').is_file(), '缺少review.md人工审核清单')
    return path


def check(folder):
    errors, output = [], None
    try:
        output = validate(folder)
    except (ValueError, KeyError, TypeError, OSError, IndexError) as exc:
        errors.append(str(exc))
    report = dict(status='BLOCKED' if errors else 'NEEDS_REVIEW', errors=errors, contentApproval=False)
    (folder / 'output').mkdir(exist_ok=True)
    write(folder / 'output/check.json', report)
    write(folder / 'state.json', report)
    if output:
        report['file'] = str(output)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['import', 'check'])
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--task-dir', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'import':
            need(args.archive is not None, '请提供附件压缩包')
            result = import_archive(args.archive)
        else:
            need(args.task_dir is not None, '请提供导入后返回的任务目录')
            result = check(args.task_dir.resolve())
        print(json.dumps(result, ensure_ascii=False))
        raise SystemExit(2 if result.get('status') == 'BLOCKED' else 0)
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        print(json.dumps(dict(status='BLOCKED', errors=[str(exc)]), ensure_ascii=False))
        raise SystemExit(2)
