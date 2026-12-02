"""Prepare and upload reviewed video manifests. See docs/25-视频批量上传工具.md."""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import getpass
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import time
from urllib.parse import quote, urlsplit, unquote


MAX_VIDEO = 5 * 1024**3
CHUNK = 1024**2


class UploadError(Exception):
    pass


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@contextmanager
def batch_lock(path):
    """An OS lock releases automatically even when an upload process crashes."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0, 2)
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise UploadError("这个批次正在另一个进程中运行，请勿同时上传。") from error
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


class Client:
    def __init__(self, base_url, token="", timeout=900):
        parsed = urlsplit(base_url)
        if (parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path not in ("", "/") or not parsed.hostname):
            raise UploadError("服务器地址必须是完整站点地址，不含路径、密码或参数。")
        if parsed.scheme != "https" and not (
                parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1")):
            raise UploadError("远程后台必须使用 HTTPS；HTTP 只允许本机测试。")
        self.base_url = base_url.rstrip("/")
        self.parsed, self.token, self.timeout = parsed, token, timeout

    def connection(self):
        if self.parsed.scheme == "https":
            return http.client.HTTPSConnection(self.parsed.hostname, self.parsed.port,
                                              timeout=self.timeout, context=ssl.create_default_context())
        return http.client.HTTPConnection(self.parsed.hostname, self.parsed.port, timeout=self.timeout)

    def request(self, method, path, payload=None, file=None, headers=None, raw=False):
        if not path.startswith("/") or path.startswith("//"):
            raise UploadError("只允许向当前后台发送请求。")
        request_headers = dict(headers or {})
        if self.token:
            request_headers["Authorization"] = "Bearer " + self.token
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else b""
        request_headers.setdefault("Content-Type", "application/json")
        size = Path(file).stat().st_size if file else len(body)
        if method != "GET":
            request_headers["Content-Length"] = str(size)
        conn = self.connection()
        try:
            conn.putrequest(method, path)
            for key, value in request_headers.items():
                conn.putheader(key, value)
            conn.endheaders()
            if file:
                sent, last = 0, -1
                with Path(file).open("rb") as source:
                    while block := source.read(CHUNK):
                        conn.send(block)
                        sent += len(block)
                        percent = int(sent * 100 / size)
                        if percent // 10 > last:
                            last = percent // 10
                            print(f"  上传 {percent}% ({sent / 1024**2:.1f}/{size / 1024**2:.1f} MB)", flush=True)
            elif body:
                conn.send(body)
            response = conn.getresponse()
            status, response_headers = response.status, dict(response.getheaders())
            # Never follow redirects, forward credentials, or accidentally download a whole video.
            if raw and status != 206:
                raise UploadError(f"媒体分段读取失败：HTTP {status}")
            content = response.read(2 * CHUNK + 1) if raw else response.read(16 * CHUNK + 1)
            if len(content) > (2 * CHUNK if raw else 16 * CHUNK):
                raise UploadError("服务器响应超过预期大小。")
            if not 200 <= status < 300:
                try:
                    code = json.loads(content).get("code", "REQUEST_FAILED")
                except (ValueError, AttributeError):
                    code = "NON_JSON_RESPONSE"
                raise UploadError(f"{method} {path.split('?')[0]} 失败：HTTP {status}，{code}")
            if raw:
                return status, {k.lower(): v for k, v in response_headers.items()}, content
            return json.loads(content)
        except (OSError, http.client.HTTPException) as exc:
            raise UploadError(f"{method} {path.split('?')[0]} 请求未完成，请检查登录状态和网络连接。") from exc
        finally:
            conn.close()

    def login(self, username, password):
        data = self.request("POST", "/api/admin/login", {"username": username, "password": password})
        self.token = data["token"]
        if data["staff"]["role"] != "ADMIN":
            self.logout()
            raise UploadError("需要后台管理员账号，门店核销员不能上传视频。")

    def logout(self):
        if self.token:
            try:
                self.request("POST", "/api/admin/logout", {})
            finally:
                self.token = ""

    def videos(self):
        return self.request("GET", "/api/admin/videos")["items"]

    def signed_transfer(self, method, url, file=None, headers=None):
        """Send OSS tickets separately; the administrator token never leaves the API."""
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.hostname != 'your-oss-bucket.oss-cn-beijing.aliyuncs.com'
                or parsed.username or parsed.password or parsed.port not in (None, 443)
                or not re.fullmatch(r'/knowledge-points/videos/video-[A-Za-z0-9_.-]+\.(?:mp4|webm)', unquote(parsed.path))
                or method not in ('GET', 'PUT')):
            raise UploadError('上传授权地址无效。')
        outgoing = {key: value for key, value in (headers or {}).items()
                    if key.lower() in ('content-type', 'x-oss-forbid-overwrite', 'range')}
        if file:
            outgoing['Content-Length'] = str(Path(file).stat().st_size)
        conn = http.client.HTTPSConnection(parsed.hostname, timeout=self.timeout,
                                            context=ssl.create_default_context())
        try:
            conn.putrequest(method, parsed.path + ('?' + parsed.query if parsed.query else ''))
            for key, value in outgoing.items(): conn.putheader(key, value)
            conn.endheaders()
            if file:
                sent, previous = 0, -1
                size = Path(file).stat().st_size
                with Path(file).open('rb') as source:
                    while chunk := source.read(CHUNK):
                        conn.send(chunk); sent += len(chunk)
                        percent = int(sent * 100 / size)
                        if percent // 10 > previous:
                            previous = percent // 10
                            print(f'  上传 {percent}%', flush=True)
            response = conn.getresponse()
            if response.status != (206 if method == 'GET' else 200):
                raise UploadError(f'OSS {method} 失败：HTTP {response.status}，请重试或检查授权。')
            content = response.read(2 * CHUNK + 1)
            if len(content) > 2 * CHUNK: raise UploadError('OSS 响应超过预期大小。')
            return response.status, {k.lower(): v for k, v in response.getheaders()}, content
        except (OSError, http.client.HTTPException):
            raise UploadError('OSS 传输中断，请检查网络；不要删除已有上传进度。') from None
        finally:
            conn.close()

    def upload_video(self, file):
        file = Path(file)
        if self.request('GET', '/api/admin/uploads/video-capabilities')['directUpload']:
            ticket = self.request('POST', '/api/admin/uploads/oss/init',
                                  {'filename': file.name, 'size': file.stat().st_size})
            self.signed_transfer('PUT', ticket['uploadUrl'], file=file, headers=ticket['headers'])
            return self.request('POST', '/api/admin/uploads/oss/complete', {'uploadId': ticket['uploadId']})
        return self.request('POST', '/api/admin/uploads/videos?filename=' + quote(file.name),
                            file=file, headers={'Content-Type': 'video/mp4' if file.suffix.lower() == '.mp4' else 'video/webm'})

    def verify_media(self, media_url, local):
        if not media_url.startswith("/media/uploads/"):
            raise UploadError("返回的视频地址不是本站上传地址。")
        size = Path(local).stat().st_size
        cloud_url = self.request('GET', '/api/admin/uploads/oss/link?filename=' + quote(media_url.rsplit('/', 1)[-1]))['url']
        for start, end in [(0, min(4095, size - 1)), (max(0, size - 4096), size - 1)]:
            range_headers = {'Range': f'bytes={start}-{end}'}
            if cloud_url:
                _, headers, remote = self.signed_transfer('GET', cloud_url, headers=range_headers)
            else:
                _, headers, remote = self.request('GET', media_url, headers=range_headers, raw=True)
            if headers.get("content-range") != f"bytes {start}-{end}/{size}":
                raise UploadError("服务器视频大小或分段读取结果不匹配。")
            with Path(local).open("rb") as source:
                source.seek(start)
                if remote != source.read(end - start + 1):
                    raise UploadError("服务器视频首尾内容与本地不一致。")


def prepare(folder, manifest, cover_seconds, reward_interval=30, reward_points=1):
    folder, manifest = Path(folder).resolve(), Path(manifest).resolve()
    if manifest.exists():
        raise UploadError("清单已存在，不会覆盖人工整理的标题和分组。")
    if not folder.is_dir() or not math.isfinite(cover_seconds) or cover_seconds < 0:
        raise UploadError("请选择存在的文件夹和不小于0的封面时间。")
    items = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in (".mp4", ".webm"):
            continue
        if not 0 < path.stat().st_size <= MAX_VIDEO:
            raise UploadError(f"文件为空或超过5GB：{path.name}")
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "json", str(path)], check=True, capture_output=True, text=True, encoding="utf-8")
        duration = float(json.loads(probe.stdout)["format"]["duration"])
        if not math.isfinite(duration) or duration <= 0:
            raise UploadError(f"视频时长无效：{path.name}")
        sha = digest(path)
        cover = manifest.parent / "covers" / f"{sha[:20]}.jpg"
        cover.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-ss", str(min(cover_seconds, duration / 2)),
            "-i", str(path), "-frames:v", "1", "-vf", "scale=960:-2", "-q:v", "3", "-y", str(cover)],
            check=True, capture_output=True)
        items.append({"path": str(path), "sha256": sha, "sizeBytes": path.stat().st_size,
            "coverPath": str(cover), "title": path.stem[:80], "summary": "", "collection": "",
            "category": "氢氧知识", "status": "DRAFT", "durationSeconds": math.ceil(duration),
            "rewardIntervalSeconds": reward_interval, "rewardPoints": reward_points})
        print(f"已准备 {len(items)}：{path.name}", flush=True)
    if not items:
        raise UploadError("没有找到 MP4 或 WebM 视频。")
    save_json(manifest, {"version": 1, "reviewed": False, "items": items})
    print(f"清单：{manifest}；必须核对内容、填写简介与合集，然后设置 reviewed=true。")


FIELDS = ("title", "summary", "category", "status", "durationSeconds", "rewardIntervalSeconds", "rewardPoints")
DB_FIELDS = {"durationSeconds": "duration_seconds", "rewardIntervalSeconds": "reward_interval_seconds",
             "rewardPoints": "reward_points", "mediaUrl": "media_url", "coverUrl": "cover_url",
             "collectionId": "collection_id"}


def validate(manifest):
    if manifest.get("version") != 1 or manifest.get("reviewed") is not True:
        raise UploadError("清单尚未核对，不能上传。")
    items = manifest.get("items")
    if not isinstance(items, list) or not items:
        raise UploadError("清单没有视频。")
    seen_hashes, seen_titles = set(), set()
    for item in items:
        for key in ("title", "summary", "category"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise UploadError(f"{key} 不能为空。")
        if len(item["title"]) > 80 or item["title"] in seen_titles:
            raise UploadError("标题重复或超过80字。")
        seen_titles.add(item["title"])
        if len(item.get("collection", "")) > 80 or item["status"] not in ("DRAFT", "PUBLISHED", "OFFLINE"):
            raise UploadError("合集名称或发布状态无效。")
        for key, minimum in (("durationSeconds", 1), ("rewardIntervalSeconds", 30), ("rewardPoints", 1)):
            if type(item[key]) is not int or item[key] < minimum:
                raise UploadError(f"{key} 不符合后台规则。")
        path = Path(item["path"])
        if path.suffix.lower() not in (".mp4", ".webm") or not 0 < path.stat().st_size <= MAX_VIDEO:
            raise UploadError("视频类型或文件大小无效。")
        if path.stat().st_size != item["sizeBytes"] or digest(path) != item["sha256"]:
            raise UploadError(f"视频文件已发生变化：{path.name}")
        if item["sha256"] in seen_hashes:
            raise UploadError("清单包含内容相同的视频，请先去重。")
        seen_hashes.add(item["sha256"])
        cover = Path(item["coverPath"])
        if not 0 < cover.stat().st_size <= 3 * CHUNK or cover.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
            raise UploadError("封面类型无效或超过3MB。")
    return items


def signature(item):
    reviewed = {key: item[key] for key in FIELDS}
    reviewed.update(collection=item.get("collection", ""), sha256=item["sha256"], cover=digest(item["coverPath"]))
    return hashlib.sha256(json.dumps(reviewed, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def matches(video, payload):
    return all(video.get(DB_FIELDS.get(key, key)) == value for key, value in payload.items())


def run_batch(client, manifest, state_path, verify_only=False, limit=None):
    items = validate(manifest)
    state_path = Path(state_path)
    state = read_json(state_path) if state_path.exists() else {"version": 1, "baseUrl": client.base_url, "items": {}}
    if state.get("version") != 1 or state.get("baseUrl") != client.base_url:
        raise UploadError("进度文件属于其他服务器或版本，拒绝复用。")
    existing = client.videos()
    collections = client.request("GET", "/api/admin/video-collections")["items"]
    # Check every conflict before any write, including items beyond --limit.
    for item in items:
        record = state["items"].get(item["sha256"], {})
        if record.get("signature", signature(item)) != signature(item):
            raise UploadError("已开始上传的视频资料或封面发生变化，请人工核对进度后再处理。")
        title_matches = [v for v in existing if v["title"] == item["title"]]
        if any(v["media_url"] != record.get("mediaUrl") for v in title_matches):
            raise UploadError(f"线上已有同名视频，停止以避免重复：{item['title']}")
        if record.get("phase") in ("uploading_video", "uploading_cover"):
            raise UploadError("上次文件上传结果不确定。请先核对后台上传日志；不要盲目重新上传，见工具说明。")
        if verify_only and not record.get("mediaUrl"):
            raise UploadError("这个批次尚未上传完成，无法只验收。")
        names = [c for c in collections if c["name"] == item.get("collection")]
        if names and (len(names) != 1 or names[0]["status"] != "ACTIVE"):
            raise UploadError("同名合集不可用，请先在后台核对。")
    processed = 0
    for index, item in enumerate(items, 1):
        if limit is not None and processed >= limit:
            break
        key = item["sha256"]
        record = state["items"].setdefault(key, {"signature": signature(item), "title": item["title"]})
        print(f"[{index}/{len(items)}] {item['title']}", flush=True)
        collection_id = None
        if item.get("collection"):
            found = next((c for c in collections if c["name"] == item["collection"]), None)
            if not found:
                if verify_only:
                    raise UploadError("线上合集不存在。")
                found = client.request("POST", "/api/admin/video-collections", {"name": item["collection"]})
                collections.append(found)
            collection_id = found["id"]
        if not record.get("mediaUrl"):
            record["phase"] = "uploading_video"
            save_json(state_path, state)
            uploaded = client.upload_video(item['path'])
            record.update(mediaUrl=uploaded["url"], phase="video_uploaded")
            save_json(state_path, state)
        client.verify_media(record["mediaUrl"], item["path"])
        if not record.get("coverUrl"):
            if verify_only:
                raise UploadError("封面尚未上传。")
            record["phase"] = "uploading_cover"
            save_json(state_path, state)
            cover = Path(item["coverPath"])
            mime = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".webp": "webp"}[cover.suffix.lower()]
            data = "data:image/" + mime + ";base64," + base64.b64encode(cover.read_bytes()).decode()
            uploaded = client.request("POST", "/api/admin/uploads/images", {"dataUrl": data})
            record.update(coverUrl=uploaded["url"], phase="cover_uploaded")
            save_json(state_path, state)
        payload = {field: item[field] for field in FIELDS}
        payload.update(mediaUrl=record["mediaUrl"], coverUrl=record["coverUrl"], collectionId=collection_id)
        # A lost create response is reconciled by the already-recorded media URL.
        existing = client.videos()
        found = [v for v in existing if v["media_url"] == record["mediaUrl"]]
        if len(found) > 1:
            raise UploadError("同一视频地址存在多条记录，需要人工核对。")
        if not found:
            if verify_only or record.get("videoId"):
                raise UploadError("已记录的视频在线上不存在，停止以避免恢复已删除内容。")
            if any(v["title"] == item["title"] for v in existing):
                raise UploadError("上传期间出现同名视频，停止以避免重复。")
            record["phase"] = "creating_video"
            save_json(state_path, state)
            created = client.request("POST", "/api/admin/videos", payload)
        else:
            created = found[0]
        if not matches(created, payload):
            raise UploadError("线上资料与清单不同，不会擅自覆盖已有内容。")
        record.update(videoId=created["id"], phase="verified", verifiedAt=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        save_json(state_path, state)
        processed += 1
        print(f"  已核验：ID {created['id']}，{item['durationSeconds']}秒，{item.get('collection') or '未分组'}", flush=True)
    print(f"本次核验完成 {processed} 项；进度文件：{state_path}", flush=True)
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    scan = commands.add_parser("prepare", help="扫描视频并生成待核对清单和封面（不联网）")
    scan.add_argument("folder")
    scan.add_argument("--manifest", required=True)
    scan.add_argument("--cover-seconds", type=float, default=30)
    scan.add_argument("--reward-interval", type=int, default=30, help="清单的单视频周期；与后台新视频默认值核对")
    scan.add_argument("--reward-points", type=int, default=1)
    for name in ("upload", "verify", "check"):
        command = commands.add_parser(name)
        command.add_argument("--manifest", required=True)
        if name != "check":
            command.add_argument("--base-url", required=True)
            command.add_argument("--state", help="默认在清单旁保存 upload-state.json")
            command.add_argument("--username", default="admin")
            command.add_argument("--limit", type=int)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            if args.reward_interval < 30 or args.reward_points < 1:
                raise UploadError("积分周期至少30秒，每周期积分至少1分")
            prepare(args.folder, args.manifest, args.cover_seconds, args.reward_interval, args.reward_points)
            return
        manifest = read_json(args.manifest)
        if args.command == "check":
            print(f"清单检查通过：{len(validate(manifest))} 个视频（未连接服务器）。")
            return
        if args.limit is not None and args.limit < 1:
            raise UploadError("limit 必须大于0。")
        state_path = Path(args.state) if args.state else Path(args.manifest).resolve().with_name("upload-state.json")
        with batch_lock(state_path.with_suffix(".lock")):
            validate(manifest)
            client = Client(args.base_url)
            password = os.environ.get("VIDEO_UPLOAD_PASSWORD") or getpass.getpass("后台管理员密码（不会保存）：")
            client.login(args.username, password)
            password = None
            try:
                run_batch(client, manifest, state_path, args.command == "verify", args.limit)
            finally:
                try:
                    client.logout()
                except Exception:
                    print("提示：未能确认本次登录已退出；会话未写入文件。", file=sys.stderr)
    except (UploadError, OSError, ValueError, KeyError, subprocess.CalledProcessError, http.client.HTTPException) as error:
        # Do not print raw responses, credentials, environment, or subprocess stderr.
        message = str(error) if isinstance(error, UploadError) else type(error).__name__
        print("停止：" + message, file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
