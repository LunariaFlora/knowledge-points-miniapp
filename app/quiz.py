"""Validated question configuration; correct answers stay on the server."""
import re
import unicodedata
import uuid


def text(value, name, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'{name}不能为空，且不能超过{limit}字')
    return value.strip()


def identifier(value):
    value = value or uuid.uuid4().hex
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', value):
        raise ValueError('题目或选项编号无效')
    return value


def normalize(body):
    percent = body.get('unlockPercent', 80)
    if type(percent) is not int or not 1 <= percent <= 100:
        raise ValueError('答题开放比例须为1至100的整数')
    questions = body.get('questions')
    if not isinstance(questions, list) or len(questions) > 30:
        raise ValueError('每个视频最多设置30道题')
    result, ids = [], set()
    for raw in questions:
        if not isinstance(raw, dict): raise ValueError('题目格式无效')
        qid = identifier(raw.get('id'))
        if qid in ids: raise ValueError('题目编号重复')
        ids.add(qid)
        kind = raw.get('type')
        if kind not in ('single', 'multiple', 'text'): raise ValueError('请选择有效题型')
        item = dict(id=qid, type=kind, prompt=text(raw.get('prompt'), '题干', 2000))
        answers = raw.get('answers')
        if not isinstance(answers, list) or not 1 <= len(answers) <= 20:
            raise ValueError('请设置正确答案，最多20个')
        if kind == 'text':
            item['answers'] = list(dict.fromkeys(text(a, '填空答案', 500) for a in answers))
            sensitive = raw.get('caseSensitive', False)
            if type(sensitive) is not bool: raise ValueError('大小写设置无效')
            item['caseSensitive'] = sensitive
        else:
            options = raw.get('options')
            if not isinstance(options, list) or not 2 <= len(options) <= 10:
                raise ValueError('选择题须设置2至10个选项')
            parsed, option_ids = [], set()
            for option in options:
                if not isinstance(option, dict): raise ValueError('选项格式无效')
                oid = identifier(option.get('id'))
                if oid in option_ids: raise ValueError('选项编号重复')
                option_ids.add(oid)
                parsed.append(dict(id=oid, text=text(option.get('text'), '选项', 500)))
            if any(not isinstance(a, str) or a not in option_ids for a in answers):
                raise ValueError('正确答案必须对应已有选项')
            if len(set(answers)) != len(answers): raise ValueError('正确答案重复')
            if kind == 'single' and len(answers) != 1: raise ValueError('单选题只能设置一个正确答案')
            item.update(options=parsed, answers=answers[:])
        result.append(item)
    return dict(unlockPercent=percent, questions=result)


def public_questions(questions):
    return [{key: value for key, value in question.items() if key != 'answers'} for question in questions]


def normalized_answer(value, sensitive=False):
    if not isinstance(value, str) or len(value) > 500: return None
    value = ' '.join(unicodedata.normalize('NFKC', value).split())
    return value if sensitive else value.casefold()


def correct(questions, submitted):
    if not questions or not isinstance(submitted, dict) or set(submitted) != {q['id'] for q in questions}:
        return False
    for question in questions:
        value = submitted[question['id']]
        if question['type'] == 'text':
            normal = normalized_answer(value, question.get('caseSensitive', False))
            if not normal or normal not in {normalized_answer(a, question.get('caseSensitive', False)) for a in question['answers']}:
                return False
        else:
            if not isinstance(value, list) or any(not isinstance(a, str) for a in value): return False
            if len(value) != len(set(value)) or set(value) != set(question['answers']): return False
    return True
