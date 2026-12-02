"""Durable, single-flight upload-time ASR. Provider failures never reach viewers."""
import json
import math
import os
import re
import time
import uuid
from urllib.error import HTTPError
from urllib.parse import quote, urlparse, unquote
from urllib.request import Request, urlopen


def initialize(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS subtitle_jobs (
        video_id INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
        source_url TEXT NOT NULL, generation TEXT NOT NULL, state TEXT NOT NULL,
        task_id TEXT NOT NULL DEFAULT '', error_code TEXT NOT NULL DEFAULT '',
        next_poll REAL NOT NULL DEFAULT 0, lease_until REAL NOT NULL DEFAULT 0,
        failures INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL)""")


def enqueue(connection, video_id, source, cues, replace=False):
    state = 'DISABLED' if cues else 'QUEUED'
    if not source.startswith('/media/uploads/'):
        state = 'DISABLED'
    sql = """INSERT INTO subtitle_jobs(video_id,source_url,generation,state,updated_at)
             VALUES(?,?,?,?,?) ON CONFLICT(video_id) DO """
    sql += ("UPDATE SET source_url=excluded.source_url,generation=excluded.generation,"
            "state=excluded.state,task_id='',error_code='',lease_until=0,next_poll=0,failures=0,"
            "updated_at=excluded.updated_at") if replace else 'NOTHING'
    connection.execute(sql, (video_id, source, uuid.uuid4().hex, state, time.time()))


def backfill(connection):
    for row in connection.execute("SELECT id,media_url,subtitle_cues FROM videos WHERE deleted_at IS NULL"):
        enqueue(connection, row['id'], row['media_url'], json.loads(row['subtitle_cues']))


class ProviderError(Exception):
    def __init__(self, code):
        self.code = re.sub(r'[^A-Za-z0-9_.-]', '', str(code))[:100] or 'ProviderError'
        super().__init__(self.code)


class DashScope:
    def __init__(self):
        self.key = os.environ.get('DASHSCOPE_API_KEY', '')
        self.base = os.environ.get('DASHSCOPE_BASE_URL', 'https://dashscope.aliyuncs.com/api/v1').rstrip('/')
        host = urlparse(self.base)
        if host.scheme != 'https' or not (host.hostname == 'dashscope.aliyuncs.com' or
                (host.hostname or '').endswith('.cn-beijing.maas.aliyuncs.com')):
            raise ProviderError('InvalidProviderEndpoint')

    def request(self, url, data=None, auth=True):
        headers = {'Content-Type': 'application/json'}
        if auth:
            headers['Authorization'] = 'Bearer ' + self.key
        if data is not None:
            headers['X-DashScope-Async'] = 'enable'
        request = Request(url, data=None if data is None else json.dumps(data).encode(), headers=headers)
        try:
            with urlopen(request, timeout=25) as response:
                raw = response.read(12_000_001)
                if len(raw) > 12_000_000:
                    raise ProviderError('ResultTooLarge')
                return json.loads(raw)
        except HTTPError as error:
            try:
                code = json.loads(error.read(4096)).get('code', 'HTTP' + str(error.code))
            except (ValueError, AttributeError):
                code = 'HTTP' + str(error.code)
            raise ProviderError(code) from None

    def submit(self, source, cloud_url=None):
        origin = os.environ.get('SUBTITLE_MEDIA_ORIGIN', '').rstrip('/')
        if not origin.startswith('https://') or not source.startswith('/media/uploads/') or '..' in source:
            raise ProviderError('InvalidMediaOrigin')
        media_url = origin + quote(source, safe='/')
        if cloud_url:
            parsed = urlparse(cloud_url)
            bucket = os.environ.get('OSS_BUCKET', 'your-oss-bucket')
            region = os.environ.get('OSS_REGION', 'cn-beijing')
            if (parsed.scheme != 'https' or parsed.netloc != f'{bucket}.oss-{region}.aliyuncs.com'
                    or not unquote(parsed.path).startswith('/knowledge-points/videos/')):
                raise ProviderError('InvalidCloudMedia')
            media_url = cloud_url
        result = self.request(self.base + '/services/audio/asr/transcription', {
            'model': 'paraformer-v2', 'input': {'file_urls': [media_url]},
            'parameters': {'channel_id': [0], 'language_hints': ['zh', 'en']}})
        task_id = result.get('output', {}).get('task_id', '')
        if not re.fullmatch(r'[A-Za-z0-9-]{8,100}', task_id):
            raise ProviderError(result.get('code', 'MissingTaskId'))
        return task_id

    def poll(self, task_id):
        return self.request(self.base + '/tasks/' + quote(task_id, safe='')).get('output', {})

    def result(self, url):
        parsed = urlparse(url)
        if parsed.scheme != 'https' or not (parsed.hostname or '').endswith('.aliyuncs.com'):
            raise ProviderError('InvalidResultURL')
        # Signed result URL carries its own access; never send the API key to OSS.
        return self.request(url, auth=False)


def parse_cues(result, duration):
    cues = []
    for transcript in result.get('transcripts', []):
        for sentence in transcript.get('sentences', []):
            text = str(sentence.get('text', '')).strip()
            try:
                start = float(sentence['begin_time']) / 1000
                end = min(float(sentence['end_time']) / 1000, duration)
            except (KeyError, TypeError, ValueError):
                raise ProviderError('InvalidTimestamps') from None
            if not all(math.isfinite(n) for n in (start, end)) or start < 0 or end <= start:
                raise ProviderError('InvalidTimestamps')
            if not text:
                continue
            # Split long sentences at the provider's word timestamps, not invented timing.
            words = sentence.get('words', [])
            if len(text) > 40 and words:
                chunk, chunk_start, chunk_end = '', None, None
                for word in words:
                    ws, we = float(word['begin_time']) / 1000, min(float(word['end_time']) / 1000, duration)
                    if not (math.isfinite(ws) and math.isfinite(we) and start <= ws < we <= end + .1):
                        raise ProviderError('InvalidTimestamps')
                    if chunk_start is None:
                        chunk_start = ws
                    chunk += str(word.get('text', '')) + str(word.get('punctuation', ''))
                    chunk_end = we
                    if len(chunk) >= 28:
                        cues.append({'start': chunk_start, 'end': chunk_end, 'text': chunk})
                        chunk, chunk_start = '', None
                if chunk:
                    cues.append({'start': chunk_start, 'end': chunk_end, 'text': chunk})
            else:
                cues.append({'start': start, 'end': end, 'text': text})
    cues.sort(key=lambda c: c['start'])
    if len(cues) > 10000 or any(len(c['text']) > 500 for c in cues):
        raise ProviderError('InvalidCaptionLength')
    return cues


def process_one(database, provider=None):
    if provider is None and not os.environ.get('DASHSCOPE_API_KEY'):
        return False
    provider = provider or DashScope()
    now = time.time()
    with database() as connection:
        connection.execute('BEGIN IMMEDIATE')
        # A lost submit response is ambiguous: never automatically pay to submit again.
        connection.execute("""UPDATE subtitle_jobs SET state='UNKNOWN',error_code='SubmitOutcomeUnknown'
                              WHERE state='SUBMITTING' AND lease_until<?""", (now,))
        row = connection.execute("""SELECT j.*,v.duration_seconds FROM subtitle_jobs j
            JOIN videos v ON v.id=j.video_id WHERE j.state IN ('QUEUED','RUNNING')
            AND j.next_poll<=? AND j.lease_until<? AND v.deleted_at IS NULL
            AND (j.state='RUNNING' OR (SELECT count(*) FROM subtitle_jobs active
                 JOIN videos v2 ON v2.id=active.video_id
                 WHERE active.state IN ('SUBMITTING','RUNNING') AND v2.deleted_at IS NULL) < 2)
            AND v.media_url=j.source_url ORDER BY j.next_poll,j.video_id LIMIT 1""", (now, now)).fetchone()
        if row is None:
            return False
        job = dict(row)
        connection.execute("UPDATE subtitle_jobs SET state=?,lease_until=?,updated_at=? WHERE video_id=?",
                           ('SUBMITTING' if job['state'] == 'QUEUED' else 'RUNNING', now + 120, now, job['video_id']))
    state, task_id, error_code, cues = 'RUNNING', job['task_id'], '', None
    failures = job['failures']
    delay = 20
    try:
        if job['state'] == 'QUEUED':
            cloud_url = None
            if os.environ.get('OSS_MEDIA_ENABLED') == '1':
                if __package__:
                    from . import oss_media
                else:
                    import oss_media
                with database() as connection:
                    cloud_url = oss_media.object_url(connection, oss_media.local_name(job['source_url']))
            task_id = (provider.submit(job['source_url'], cloud_url=cloud_url) if cloud_url
                       else provider.submit(job['source_url']))
        else:
            output = provider.poll(task_id)
            if output.get('task_status') == 'SUCCEEDED':
                results = output.get('results', [])
                if not results or results[0].get('subtask_status') != 'SUCCEEDED':
                    task_id = ''  # Confirmed failure; a later explicit retry may submit anew.
                    raise ProviderError(results[0].get('code', 'RecognitionFailed') if results else 'EmptyResult')
                cues = parse_cues(provider.result(results[0]['transcription_url']), job['duration_seconds'])
                state = 'READY' if cues else 'EMPTY'
            elif output.get('task_status') in ('FAILED', 'CANCELED', 'UNKNOWN'):
                task_id = ''
                raise ProviderError(output.get('code', 'RecognitionFailed'))
            elif output.get('task_status') not in ('PENDING', 'RUNNING'):
                raise ProviderError('InvalidTaskResponse')
            failures = 0
    except ProviderError as error:
        state, error_code = ('UNKNOWN' if error.code == 'MissingTaskId' else 'FAILED'), error.code
    except Exception:
        failures += 1
        error_code = 'SubmitOutcomeUnknown' if job['state'] == 'QUEUED' else 'ResultTemporarilyUnavailable'
        state = 'UNKNOWN' if job['state'] == 'QUEUED' else ('FAILED' if failures >= 12 else 'RUNNING')
        delay = min(900, 30 * 2 ** min(failures, 5))
    with database() as connection:
        connection.execute('BEGIN IMMEDIATE')
        current = connection.execute('SELECT generation FROM subtitle_jobs WHERE video_id=?', (job['video_id'],)).fetchone()
        if current is None or current['generation'] != job['generation']:
            return True
        if cues is not None:
            connection.execute("UPDATE videos SET subtitle_cues=? WHERE id=? AND media_url=? AND deleted_at IS NULL",
                               (json.dumps(cues, ensure_ascii=False), job['video_id'], job['source_url']))
        connection.execute("""UPDATE subtitle_jobs SET state=?,task_id=?,error_code=?,next_poll=?,
            lease_until=0,failures=?,updated_at=? WHERE video_id=?""",
            (state, task_id, error_code, time.time() + delay, failures, time.time(), job['video_id']))
    return True


def worker(database, stop):
    while not stop.is_set():
        try:
            worked = process_one(database)
        except Exception:
            worked = False  # Never log secrets, signed URLs, or provider response bodies.
        stop.wait(2 if worked else 15)
