from __future__ import annotations

import json
import base64
import io
import secrets
from contextlib import closing
import os
import re
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["ENABLE_DEV_ENDPOINTS"] = "1"
os.environ.setdefault("LOCAL_ADMIN_PASSWORD", f"test-admin-{secrets.token_urlsafe(24)}")
os.environ.setdefault("LOCAL_VERIFIER_PASSWORD", f"test-verifier-{secrets.token_urlsafe(24)}")
TEST_ADMIN_PASSWORD = os.environ["LOCAL_ADMIN_PASSWORD"]
TEST_VERIFIER_PASSWORD = os.environ["LOCAL_VERIFIER_PASSWORD"]
TEST_CREATED_ADMIN_PASSWORD = f"created-admin-{secrets.token_urlsafe(24)}"

from app.server import AppHandler, ThreadingHTTPServer, connect, expire_due_pickups_once, find_or_create_wechat_user, generate_wechat_mini_code, initialize_database  # noqa: E402


class BusinessFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        initialize_database(reset=True)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def request(
        self,
        method: str,
        path: str,
        payload: dict | None = None,
        headers: dict | None = None,
    ) -> tuple[int, dict]:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))

    def raw_request(
        self,
        method: str,
        path: str,
        data: bytes | None = None,
        headers: dict | None = None,
    ) -> tuple[int, dict, bytes]:
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, method=method, headers=headers or {},
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), error.read()

    def snapshot(self, user_id: int) -> dict:
        status, data = self.request("GET", f"/api/snapshot?userId={user_id}")
        self.assertEqual(status, 200)
        return data

    def admin_auth(self) -> dict:
        status, login = self.request(
            "POST", "/api/admin/login", {"username": "admin", "password": TEST_ADMIN_PASSWORD}
        )
        self.assertEqual(status, 200)
        return {"Authorization": f"Bearer {login['token']}"}

    def test_coins_adjustment_redemption_atomicity_and_original_price_refund(self):
        self.request('POST','/api/dev/reset',{})
        auth=self.admin_auth()
        patch_body={'coinsCost':2}
        self.assertEqual(self.request('PATCH','/api/admin/gifts/1',patch_body,auth)[0],200)
        initial=self.snapshot(1)
        payload={'userId':1,'giftId':1,'storeId':1,'contactName':'测试','contactMobile':'13800000000','privacyConsent':True,'requestId':'coins-pickup'}
        status,error=self.request('POST','/api/pickups',payload)
        self.assertEqual((status,error['code']),(409,'INSUFFICIENT_COINS'))
        self.assertEqual(self.snapshot(1)['user']['points'],initial['user']['points'])
        self.assertEqual(self.snapshot(1)['inventory'],initial['inventory'])
        adjustment={'userId':1,'amount':3,'reason':'金币验证','requestId':'coins-add'}
        first=self.request('POST','/api/admin/coins/adjust',adjustment,auth)
        self.assertEqual(first,self.request('POST','/api/admin/coins/adjust',adjustment,auth))
        self.assertEqual(self.snapshot(1)['user']['coins'],3)
        self.assertEqual(self.request('POST','/api/admin/coins/adjust',{**adjustment,'requestId':'unauth'})[0],401)
        self.assertEqual(self.request('POST','/api/admin/coins/adjust',{**adjustment,'amount':-4,'requestId':'overdraw'},auth)[0],409)
        status,pickup=self.request('POST','/api/pickups',payload)
        self.assertEqual(status,201)
        self.assertEqual(self.request('POST','/api/pickups',payload),(status,pickup))
        self.assertEqual(self.snapshot(1)['user']['coins'],1)
        self.request('PATCH','/api/admin/gifts/1',{'coinsCost':5},auth)
        self.assertEqual(self.request('POST',f'/api/pickups/{pickup["id"]}/cancel',{'userId':1,'requestId':'coin-cancel'})[0],200)
        after=self.snapshot(1)
        self.assertEqual(after['user']['coins'],3)
        self.assertEqual(after['user']['points'],initial['user']['points'])
        self.assertEqual([t['amount'] for t in after['coinTransactions']],[2,-2,3])
        self.assertEqual(len(self.request('GET','/api/admin/point-transactions?userId=1',headers=auth)[1]['coinItems']),3)

    def test_coin_pickup_rejection_refunds_but_verification_does_not_double_debit(self):
        self.request('POST','/api/dev/reset',{})
        auth=self.admin_auth()
        self.request('PATCH','/api/admin/gifts/1',{'coinsCost':1,'pointsCost':1},auth)
        self.request('POST','/api/admin/coins/adjust',{'userId':1,'amount':2,'reason':'核销验证','requestId':'verify-coins'},auth)
        payload={'userId':1,'giftId':1,'storeId':1,'contactName':'测试','contactMobile':'13800000000','privacyConsent':True}
        _,first=self.request('POST','/api/pickups',{**payload,'requestId':'reject-coin'})
        self.assertEqual(self.request('POST',f'/api/staff/pickups/{first["id"]}/reject',{'requestId':'reject','reason':'测试拒绝'},auth)[0],200)
        self.assertEqual(self.snapshot(1)['user']['coins'],2)
        _,second=self.request('POST','/api/pickups',{**payload,'requestId':'verify-coin'})
        body={'requestId':'verify','voucherCode':second['voucherCode']}
        endpoint=f'/api/staff/pickups/{second["id"]}/verify'
        result=self.request('POST',endpoint,body,auth)
        self.assertEqual(result[0],200)
        self.assertEqual(self.request('POST',endpoint,body,auth),result)
        self.assertEqual(self.snapshot(1)['user']['coins'],1)
        self.assertEqual(self.snapshot(1)['inventory']['locked_quantity'],0)
        self.assertEqual(self.snapshot(1)['inventory']['redeemed_quantity'],1)

    def test_coins_last_coin_concurrency_and_expiry_refund(self):
        self.request('POST','/api/dev/reset',{})
        auth=self.admin_auth()
        self.request('PATCH','/api/admin/gifts/1',{'coinsCost':1,'pointsCost':1},auth)
        self.request('POST','/api/admin/coins/adjust',{'userId':1,'amount':1,'reason':'并发验证','requestId':'one-coin'},auth)
        payload={'userId':1,'giftId':1,'storeId':1,'contactName':'测试','contactMobile':'13800000000','privacyConsent':True}
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda i:self.request('POST','/api/pickups',{**payload,'requestId':f'last-coin-{i}'}),range(2)))
        self.assertEqual(sorted(r[0] for r in results),[201,409])
        pickup=next(r[1] for r in results if r[0]==201)
        with closing(connect()) as db:
            db.execute("UPDATE pickup_requests SET expires_at='2000-01-01' WHERE id=?",(pickup['id'],));db.commit()
        expire_due_pickups_once();expire_due_pickups_once()
        self.assertEqual(self.snapshot(1)['user']['coins'],1)
        self.assertEqual(len([t for t in self.snapshot(1)['coinTransactions'] if t['transaction_type']=='PICKUP_REFUND']),1)

    def test_new_invitation_coins_awarded_once_without_retroactive_old_user_rewards(self):
        from app.server import database,maybe_reward_invitation,bind_invitation_relation
        self.request('POST','/api/dev/reset',{})
        with database() as db:
            db.execute("UPDATE system_configs SET config_value='0' WHERE config_key IN ('invite_inviter_points','invite_invitee_points')")
            code=db.execute('SELECT invite_code FROM users WHERE id=1').fetchone()[0]
            user_id,_=find_or_create_wechat_user(db,'coin-new-invitee',code)
            maybe_reward_invitation(db,user_id);maybe_reward_invitation(db,user_id)
            self.assertEqual(db.execute('SELECT coins FROM users WHERE id=1').fetchone()[0],1)
            old_id,_=find_or_create_wechat_user(db,'coin-old-user','')
            db.execute("UPDATE users SET created_at='2000-01-01' WHERE id=?",(old_id,))
            bind_invitation_relation(db,old_id,code,True);maybe_reward_invitation(db,old_id)
            self.assertEqual(db.execute('SELECT coins FROM users WHERE id=1').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM coin_transactions WHERE user_id=1').fetchone()[0],1)

    def test_collection_rename_delete_preserve_videos_and_restart(self):
        from app.server import sync_video_collections
        auth = self.admin_auth()
        name = "待管理合集-" + secrets.token_hex(4)
        status, created = self.request("POST", "/api/admin/video-collections", {"name": name}, auth)
        self.assertEqual(status, 201)
        cid = created["id"]
        with closing(connect()) as connection:
            original = dict(connection.execute("SELECT * FROM videos WHERE id=1").fetchone())
            connection.execute("UPDATE videos SET collection_id=?, category=? WHERE id=1", (cid, name))
            connection.commit()
        try:
            self.assertEqual(self.request("PATCH", f"/api/admin/video-collections/{cid}", {"name": "匿名"})[0], 401)
            _, verifier = self.request("POST", "/api/admin/login", {"username": "verifier", "password": TEST_VERIFIER_PASSWORD})
            verifier_auth = {"Authorization": f"Bearer {verifier['token']}"}
            for method in ["PATCH", "DELETE"]:
                self.assertEqual(self.request(method, f"/api/admin/video-collections/{cid}", {"name": "越权"}, verifier_auth)[0], 403)
            self.assertEqual(self.request("PATCH", f"/api/admin/video-collections/{cid}", {"name": ""}, auth)[0], 400)
            renamed = name + "修改"
            self.assertEqual(self.request("PATCH", f"/api/admin/video-collections/{cid}", {"name": renamed}, auth)[0], 200)
            current = next(item for item in self.snapshot(1)["videos"] if item["id"] == 1)
            self.assertEqual(current["collection_name"], renamed)
            self.assertEqual(self.request("DELETE", f"/api/admin/video-collections/{cid}", headers=auth)[0], 200)
            self.assertEqual(self.request("DELETE", f"/api/admin/video-collections/{cid}", headers=auth)[0], 404)
            with closing(connect()) as connection:
                sync_video_collections(connection)
                self.assertIsNone(connection.execute("SELECT 1 FROM video_collections WHERE name=?", (renamed,)).fetchone())
                video = dict(connection.execute("SELECT * FROM videos WHERE id=1").fetchone())
                self.assertIsNone(video["collection_id"])
                self.assertEqual(video["category"], "未分组")
                for field in ["title", "media_url", "status", "deleted_at", "reward_points"]:
                    self.assertEqual(video[field], original[field])
                connection.commit()
        finally:
            with closing(connect()) as connection:
                connection.execute("UPDATE videos SET collection_id=?, category=? WHERE id=1", (original["collection_id"], original["category"]))
                connection.commit()

    def test_collection_sort_permissions_validation_and_snapshot(self):
        auth = self.admin_auth()
        status, data = self.request("GET", "/api/admin/video-collections", headers=auth)
        self.assertEqual(status, 200)
        original = [item["id"] for item in data["items"] if item["status"] == "ACTIVE"]
        desired = list(reversed(original))
        self.assertEqual(self.request("PATCH", "/api/admin/video-collections/order", {"ids": desired})[0], 401)
        status, verifier = self.request("POST", "/api/admin/login", {"username": "verifier", "password": TEST_VERIFIER_PASSWORD})
        self.assertEqual(status, 200)
        self.assertEqual(self.request("PATCH", "/api/admin/video-collections/order", {"ids": desired}, {"Authorization": f"Bearer {verifier['token']}"})[0], 403)
        for invalid in [[True], ["1"], desired + desired, None]:
            self.assertEqual(self.request("PATCH", "/api/admin/video-collections/order", {"ids": invalid}, auth)[0], 400)
        self.assertEqual(self.request("PATCH", "/api/admin/video-collections/order", {"ids": [999999]}, auth)[0], 409)
        try:
            self.assertEqual(self.request("PATCH", "/api/admin/video-collections/order", {"ids": desired}, auth)[0], 200)
            self.assertEqual([item["id"] for item in self.snapshot(1)["videoCollections"]], desired)
            self.assertEqual(self.request("PATCH", "/api/admin/video-collections/order", {"ids": desired}, auth)[0], 200)
            with closing(connect()) as connection:
                self.assertTrue(connection.execute("SELECT 1 FROM admin_operation_logs WHERE target_type='VIDEO_COLLECTION' AND action='SORT'").fetchone())
        finally:
            self.request("PATCH", "/api/admin/video-collections/order", {"ids": original}, auth)

    def watch_30_seconds(self, user_id: int, prefix: str) -> dict:
        result = {}
        for index in range(6):
            status, result = self.request(
                "POST",
                "/api/dev/watch-step",
                {"userId": user_id, "videoId": 1, "requestId": f"{prefix}-{index}"},
            )
            self.assertEqual(status, 200)
        return result

    def test_admin_uploads_video_and_server_supports_range_playback(self) -> None:
        status, _ = self.request("POST", "/api/dev/reset", {})
        self.assertEqual(status, 200)
        auth = self.admin_auth()
        video_bytes = b"\x00\x00\x00\x18ftypisom" + b"test-video-data" * 8
        status, _, response_body = self.raw_request(
            "POST", "/api/admin/uploads/videos?filename=sample.mp4", video_bytes,
            {**auth, "Content-Type": "video/mp4"},
        )
        self.assertEqual(status, 201)
        uploaded = json.loads(response_body.decode("utf-8"))
        self.assertTrue(uploaded["url"].startswith("/media/uploads/video-"))
        try:
            status, headers, partial = self.raw_request(
                "GET", uploaded["url"], headers={"Range": "bytes=4-11"},
            )
            self.assertEqual(status, 206)
            self.assertEqual(headers["Accept-Ranges"], "bytes")
            self.assertEqual(headers["Content-Range"], f"bytes 4-11/{len(video_bytes)}")
            self.assertEqual(partial, video_bytes[4:12])
            payload = {
                "title": "服务器上传视频", "summary": "验证上传、保存与分段播放。",
                "mediaUrl": uploaded["url"], "coverUrl": "/media/uploads/test-cover.jpg",
                "category": "氢氧知识", "durationSeconds": 61,
                "rewardIntervalSeconds": 30, "rewardPoints": 1, "status": "DRAFT",
            }
            status, created = self.request("POST", "/api/admin/videos", payload, auth)
            self.assertEqual(status, 201)
            self.assertEqual(created["media_url"], uploaded["url"])
            self.assertEqual(created["cover_url"], payload["coverUrl"])
        finally:
            (ROOT / "storage" / uploaded["url"].removeprefix("/media/")).unlink(missing_ok=True)

    def test_three_business_loops(self) -> None:
        status, _ = self.request("POST", "/api/dev/reset", {})
        self.assertEqual(status, 200)
        initial_state = self.snapshot(1)
        staff_auth = self.admin_auth()
        self.assertEqual(len(initial_state["videos"]), 4)
        self.assertEqual(len(initial_state["gifts"]), 4)

        # A. 30秒有效观看产生1积分；重复请求返回原结果，但余额不重复变化。
        watch_result = self.watch_30_seconds(1, "main-watch")
        self.assertEqual(watch_result["validSeconds"], 30)
        self.assertEqual(watch_result["awardedPoints"], 1)
        self.assertEqual(watch_result["balance"], 6)
        status, replay = self.request(
            "POST",
            "/api/dev/watch-step",
            {"userId": 1, "videoId": 1, "requestId": "main-watch-5"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(replay, watch_result)
        watched_state = self.snapshot(1)
        self.assertEqual(watched_state["user"]["points"], 6)
        self.assertEqual(watched_state["totalValidWatchSeconds"], 30)

        # B1. 申请到店领取后扣积分、锁库存，门店联系并核销。
        pickup_payload = {
            "userId": 1,
            "giftId": 1,
            "storeId": 1,
            "contactName": "王阿姨",
            "contactMobile": "13800000001",
            "privacyConsent": True,
            "requestId": "pickup-create-1",
        }
        status, pickup = self.request("POST", "/api/pickups", pickup_payload)
        self.assertEqual(status, 201)
        status, dashboard = self.request("GET", "/api/admin/dashboard", headers=staff_auth)
        self.assertEqual(status, 200)
        self.assertEqual(dashboard["contactPickups"][0]["request_no"], pickup["requestNo"])
        self.assertEqual(dashboard["contactPickups"][0]["contact_mobile"], "13800000001")
        self.assertIsNotNone(dashboard["contactPickups"][0]["contact_consent_at"])
        status, pickup_replay = self.request("POST", "/api/pickups", pickup_payload)
        self.assertEqual(status, 201)
        self.assertEqual(pickup_replay["id"], pickup["id"])
        state = self.snapshot(1)
        self.assertEqual(state["user"]["points"], 3)
        self.assertEqual(state["user"]["mobile"], "13800000001")
        self.assertEqual(state["inventory"]["available_quantity"], 7)
        self.assertEqual(state["inventory"]["locked_quantity"], 1)

        status, contacted = self.request(
            "POST",
            f"/api/staff/pickups/{pickup['id']}/contacted",
            {"staffStoreId": 1, "requestId": "contact-1"},
            staff_auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(contacted["status"], "WAIT_ARRIVAL")
        status, verified = self.request(
            "POST",
            f"/api/staff/pickups/{pickup['id']}/verify",
            {
                "staffStoreId": 1,
                "voucherCode": pickup["voucherCode"],
                "requestId": "verify-1",
            },
            staff_auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(verified["status"], "PICKED_UP")
        state = self.snapshot(1)
        self.assertEqual(state["inventory"]["locked_quantity"], 0)
        self.assertEqual(state["inventory"]["redeemed_quantity"], 1)

        # B2. 取消另一条申请后，积分和库存均恢复，并保留退款流水。
        second_payload = dict(pickup_payload, requestId="pickup-create-2")
        status, second_pickup = self.request("POST", "/api/pickups", second_payload)
        self.assertEqual(status, 201)
        balance_after_debit = self.snapshot(1)["user"]["points"]
        status, cancelled = self.request(
            "POST",
            f"/api/pickups/{second_pickup['id']}/cancel",
            {"userId": 1, "requestId": "pickup-cancel-2", "reason": "验收取消"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(cancelled["status"], "CANCELLED")
        self.assertEqual(self.snapshot(1)["user"]["points"], balance_after_debit + 3)

        # C. 新用户绑定邀请人，首次获得观看积分后双方只奖励一次。
        status, invitation = self.request(
            "POST",
            "/api/invitations/create-invitee",
            {"inviterId": 1, "name": "李叔叔（受邀用户）", "requestId": "invite-create-1"},
        )
        self.assertEqual(status, 201)
        invitee_id = invitation["inviteeUserId"]
        invited_watch = self.watch_30_seconds(invitee_id, "invitee-watch")
        self.assertIsNotNone(invited_watch["invitationReward"])
        self.assertEqual(self.snapshot(invitee_id)["user"]["points"], 11)
        inviter_state = self.snapshot(1)
        self.assertEqual(inviter_state["user"]["points"], 53)
        status, invite_admin = self.request("GET", "/api/admin/invitations", headers=staff_auth)
        self.assertEqual(status, 200)
        self.assertEqual(invite_admin["summary"]["rewarded"], 1)
        self.assertEqual(invite_admin["policy"]["trigger"], "FIRST_BIND")
        self.assertEqual(invite_admin["policy"]["inviterPoints"], 50)
        self.assertEqual(invite_admin["policy"]["inviteePoints"], 10)

        # 额外的5秒不会重复触发邀请奖。
        status, _ = self.request(
            "POST",
            "/api/dev/watch-step",
            {"userId": invitee_id, "videoId": 1, "requestId": "invitee-extra"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.snapshot(1)["user"]["points"], 53)

        # 核销员不能处理其他门店数据。
        status, store_status = self.request(
            "POST", "/api/admin/stores",
            {"name": "城东门店", "address": "北京市朝阳区健康路18号", "contactPhone": "400-123-4567", "businessHours": "09:00-18:00", "status": "ACTIVE"},
            staff_auth,
        )
        self.assertEqual(status, 201)
        status, other_store_gift = self.request(
            "POST", "/api/admin/gifts",
            {"name": "城东礼品", "description": "仅限城东门店领取。", "pointsCost": 1,
             "marketPrice": 10, "imageKey": "gift", "status": "ACTIVE",
             "storeId": store_status["id"], "availableQuantity": 1}, staff_auth,
        )
        self.assertEqual(status, 201)
        third_payload = dict(pickup_payload, giftId=other_store_gift["id"], storeId=store_status["id"], requestId="pickup-create-3")
        status, third_pickup = self.request("POST", "/api/pickups", third_payload)
        self.assertEqual(status, 201)
        status, verifier_login = self.request(
            "POST", "/api/admin/login", {"username": "verifier", "password": TEST_VERIFIER_PASSWORD}
        )
        self.assertEqual(status, 200)
        verifier_auth = {"Authorization": f"Bearer {verifier_login['token']}"}
        status, error = self.request(
            "POST",
            f"/api/staff/pickups/{third_pickup['id']}/contacted",
            {"requestId": "wrong-store"},
            verifier_auth,
        )
        self.assertEqual(status, 403)
        self.assertEqual(error["code"], "FORBIDDEN")

    def test_admin_publishes_video_to_user_app(self) -> None:
        status, _ = self.request("POST", "/api/dev/reset", {})
        self.assertEqual(status, 200)

        status, login = self.request(
            "POST", "/api/admin/login", {"username": "admin", "password": TEST_ADMIN_PASSWORD}
        )
        self.assertEqual(status, 200)
        auth = {"Authorization": f"Bearer {login['token']}"}

        status, result = self.request("GET", "/api/admin/videos", headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(len(result["items"]), 4)

        status, video = self.request(
            "POST",
            "/api/admin/videos",
            {
                "title": "后台新发布的知识课",
                "summary": "用于验证后台与用户端共享同一份数据。",
                "mediaUrl": "/media/knowledge-demo.mp4",
                "category": "后台联调",
                "durationSeconds": 3600,
                "rewardIntervalSeconds": 30,
                "rewardPoints": 2,
                "status": "PUBLISHED",
            },
            auth,
        )
        self.assertEqual(status, 201)
        self.assertIn("后台新发布的知识课", [item["title"] for item in self.snapshot(1)["videos"]])

        status, _ = self.request(
            "PATCH", f"/api/admin/videos/{video['id']}", {"status": "OFFLINE"}, auth
        )
        self.assertEqual(status, 200)
        self.assertNotIn("后台新发布的知识课", [item["title"] for item in self.snapshot(1)["videos"]])

        status, error = self.request("GET", "/api/admin/videos")
        self.assertEqual(status, 401)
        self.assertEqual(error["code"], "UNAUTHORIZED")

    def test_admin_point_adjustment_is_auditable_and_idempotent(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        _, login = self.request(
            "POST", "/api/admin/login", {"username": "admin", "password": TEST_ADMIN_PASSWORD}
        )
        auth = {"Authorization": f"Bearer {login['token']}"}
        payload = {"userId": 1, "amount": 7, "reason": "线下活动补录", "requestId": "adjust-once"}
        status, first = self.request("POST", "/api/admin/points/adjust", payload, auth)
        self.assertEqual(status, 200)
        status, replay = self.request("POST", "/api/admin/points/adjust", payload, auth)
        self.assertEqual(status, 200)
        self.assertEqual(first, replay)
        self.assertEqual(self.snapshot(1)["user"]["points"], 12)
        status, ledger = self.request("GET", "/api/admin/point-transactions?userId=1", headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(ledger["items"][0]["description"], "线下活动补录")

    def test_admin_gift_and_inventory_sync_to_user_app(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        auth = self.admin_auth()
        status, gift = self.request(
            "POST", "/api/admin/gifts",
            {"name": "到店体验礼", "description": "只在门店领取", "pointsCost": 9,
             "marketPrice": 30, "imageKey": "gift", "status": "ACTIVE",
             "storeId": 1, "availableQuantity": 2}, auth,
        )
        self.assertEqual(status, 201)
        self.assertIn("到店体验礼", [item["name"] for item in self.snapshot(1)["gifts"]])
        status, inventory = self.request(
            "PATCH", f"/api/admin/inventory/1/{gift['id']}", {"availableQuantity": 6}, auth
        )
        self.assertEqual(status, 200)
        self.assertEqual(inventory["availableQuantity"], 6)
        status, adjusted = self.request(
            "PATCH", f"/api/admin/inventory/1/{gift['id']}", {"adjustment": 2}, auth
        )
        self.assertEqual(status, 200)
        self.assertEqual(adjusted["availableQuantity"], 8)
        self.assertEqual(adjusted["adjustment"], 2)
        status, rejected = self.request(
            "PATCH", f"/api/admin/inventory/1/{gift['id']}", {"adjustment": -9}, auth
        )
        self.assertEqual(status, 400)
        self.assertEqual(rejected["code"], "INVALID_INVENTORY")

    def test_staff_admin_only_and_nine_character_passwords(self) -> None:
        self.request('POST','/api/dev/reset',{})
        admin = self.admin_auth()
        _, login = self.request('POST','/api/admin/login',{'username':'verifier','password':TEST_VERIFIER_PASSWORD})
        verifier = {'Authorization':'Bearer '+login['token']}
        for method,path,body in [('GET','/api/admin/staff',None),('POST','/api/admin/staff',{}),('PATCH','/api/admin/staff/1',{})]:
            self.assertEqual(self.request(method,path,body,verifier)[0],403)
        payload = {'username':'ninechars','displayName':'测试人员','role':'ADMIN','initialPassword':'12345678'}
        self.assertEqual(self.request('POST','/api/admin/staff',payload,admin)[0],400)
        payload['initialPassword']='123456789'
        status,staff = self.request('POST','/api/admin/staff',payload,admin)
        self.assertEqual(status,201)
        _,login = self.request('POST','/api/admin/login',{'username':'ninechars','password':'123456789'})
        second = {'Authorization':'Bearer '+login['token']}
        self.assertEqual(self.request('GET','/api/admin/staff',headers=second)[0],200)
        self.assertEqual(self.request('PATCH',f"/api/admin/staff/{staff['id']}",{'newPassword':'12345678'},admin)[0],400)
        self.assertEqual(self.request('PATCH',f"/api/admin/staff/{staff['id']}",{'newPassword':'abcdefghi'},admin)[0],200)
        _,login = self.request('POST','/api/admin/login',{'username':'ninechars','password':'abcdefghi'})
        second = {'Authorization':'Bearer '+login['token']}
        self.assertEqual(self.request('PATCH','/api/staff/account',{'currentPassword':'abcdefghi','newPassword':'12345678'},second)[0],400)
        self.assertEqual(self.request('PATCH','/api/staff/account',{'currentPassword':'abcdefghi','newPassword':'987654321'},second)[0],200)

    def test_independent_staff_sessions_and_self_service_credentials(self) -> None:
        self.request('POST','/api/dev/reset',{})
        admin = self.admin_auth()
        auths = []
        for _ in range(2):
            status, login = self.request('POST','/api/admin/login',{'username':'verifier','password':TEST_VERIFIER_PASSWORD})
            self.assertEqual(status,200)
            auths.append({'Authorization':'Bearer '+login['token']})
        for auth in [admin,*auths]:
            self.assertEqual(self.request('GET','/api/admin/pickups',headers=auth)[0],200)
        status,_ = self.request('PATCH','/api/staff/account',{'username':'personalstaff','currentPassword':'wrong','newPassword':'NewPersonal123!'},auths[0])
        self.assertEqual(status,403)
        status,_ = self.request('PATCH','/api/staff/account',{'username':'personalstaff','currentPassword':TEST_VERIFIER_PASSWORD,'newPassword':'NewPersonal123!','role':'ADMIN'},auths[0])
        self.assertEqual(status,200)
        for auth in auths:
            self.assertEqual(self.request('GET','/api/admin/pickups',headers=auth)[0],401)
        self.assertEqual(self.request('GET','/api/admin/pickups',headers=admin)[0],200)
        status,login = self.request('POST','/api/admin/login',{'username':'personalstaff','password':'NewPersonal123!'})
        self.assertEqual(status,200)
        self.assertEqual(login['staff']['role'],'STORE_VERIFIER')

    def test_staff_member_binding_unassigned_store_password_and_walkin(self) -> None:
        self.request('POST', '/api/dev/reset', {})
        auth = self.admin_auth()
        with closing(connect()) as connection:
            connection.execute("UPDATE users SET wechat_openid='linked-test-user' WHERE id=1")
            connection.commit()
        status, staff = self.request('POST','/api/admin/staff', {'username':'13800001111','displayName':'店员','initialPassword':'StaffPassword123!','memberId':1,'storeId':None},auth)
        self.assertEqual(status,201)
        self.assertIsNone(staff['store_id'])
        _, login = self.request('POST','/api/auth/dev-login',{'userId':1})
        user_auth = {'Authorization':'Bearer '+login['token']}
        status, access = self.request('GET','/api/staff/profile',headers=user_auth)
        self.assertEqual((status,access['canVerify']),(200,False))
        status, linked = self.request('POST','/api/staff/wechat-login',{},user_auth)
        self.assertEqual(status,200)
        staff_auth = {'Authorization':'Bearer '+linked['token']}
        _, pickup = self.request('POST','/api/pickups',{'userId':1,'giftId':1,'storeId':1,'contactName':'顾客','contactMobile':'13800000001','privacyConsent':True,'requestId':'walkin-test'})
        code = {'voucherCode':pickup['voucherCode']}
        status,_ = self.request('POST','/api/staff/pickups/preview',code,staff_auth)
        self.assertEqual(status,403)
        status,_ = self.request('POST',f"/api/staff/pickups/{pickup['id']}/verify",{**code,'requestId':'unassigned'},staff_auth)
        self.assertEqual(status,403)
        status,_ = self.request('PATCH',f"/api/admin/staff/{staff['id']}",{'storeId':1,'memberId':1,'newPassword':'ChangedPassword123!'},auth)
        self.assertEqual(status,200)
        status,_ = self.request('GET','/api/admin/pickups',headers=staff_auth)
        self.assertEqual(status,401)
        status,_ = self.request('POST','/api/admin/login',{'username':'13800001111','password':'StaffPassword123!'})
        self.assertEqual(status,401)
        status, linked = self.request('POST','/api/admin/login',{'username':'13800001111','password':'ChangedPassword123!'})
        self.assertEqual(status,200)
        staff_auth = {'Authorization':'Bearer '+linked['token']}
        status, preview = self.request('POST','/api/staff/pickups/preview',code,staff_auth)
        self.assertEqual(status,200)
        self.assertEqual(preview['status'],'WAIT_CONTACT')
        _, access = self.request('GET','/api/staff/profile',headers=user_auth)
        self.assertTrue(access['canVerify'])
        for _ in range(2):
            status,result = self.request('POST',f"/api/staff/pickups/{pickup['id']}/verify",{**code,'requestId':'walkin-verify'},staff_auth)
            self.assertEqual(status,200)
            self.assertEqual(result['status'],'PICKED_UP')
        status,_ = self.request('POST','/api/staff/pickups/preview',code,staff_auth)
        self.assertEqual(status,409)
        with closing(connect()) as connection:
            inventory = connection.execute('SELECT available_quantity,locked_quantity,redeemed_quantity FROM store_gift_inventory WHERE store_id=1 AND gift_id=1').fetchone()
            self.assertEqual(tuple(inventory),(7,0,1))
            self.assertEqual(connection.execute('SELECT status FROM pickup_requests WHERE id=?',(pickup['id'],)).fetchone()[0],'PICKED_UP')
        status,_ = self.request('PATCH',f"/api/admin/staff/{staff['id']}",{'role':'ADMIN','storeId':None},auth)
        self.assertEqual(status,200)
        _, access = self.request('GET','/api/staff/profile',headers=user_auth)
        self.assertTrue(access['canVerify'])
        self.request('PATCH',f"/api/admin/staff/{staff['id']}",{'status':'DISABLED'},auth)
        _, access = self.request('GET','/api/staff/profile',headers=user_auth)
        self.assertFalse(access['canVerify'])

    def test_inventory_add_store_and_reject_stale_counts(self) -> None:
        self.request('POST', '/api/dev/reset', {})
        auth = self.admin_auth()
        _, store = self.request('POST', '/api/admin/stores', {'name': '第二门店', 'address': '北京市朝阳区健康路18号', 'contactPhone': '13800000001', 'businessHours': '09:00-18:00', 'status': 'ACTIVE'}, auth)
        store_id = store['id']
        with closing(connect()) as connection:
            connection.execute('DELETE FROM store_gift_inventory WHERE store_id=? AND gift_id=1', (store_id,))
            connection.commit()
        path = f'/api/admin/inventory/{store_id}/1'
        status, _ = self.request('PATCH', path, {'availableQuantity': 10, 'expectedAvailable': 0}, auth)
        self.assertEqual(status, 200)
        status, error = self.request('PATCH', path, {'availableQuantity': 20, 'expectedAvailable': 0}, auth)
        self.assertEqual((status, error['code']), (409, 'INVENTORY_CHANGED'))
        status, _ = self.request('PATCH', path, {'availableQuantity': 1.5}, auth)
        self.assertEqual(status, 400)
        with closing(connect()) as connection:
            self.assertEqual(connection.execute('SELECT available_quantity FROM store_gift_inventory WHERE store_id=? AND gift_id=1', (store_id,)).fetchone()[0], 10)
            self.assertEqual(connection.execute('SELECT available_quantity FROM store_gift_inventory WHERE store_id=1 AND gift_id=1').fetchone()[0], 8)

    def test_multiple_stores_have_independent_gift_inventory_and_pickup_selection(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        auth = self.admin_auth()
        status, stores = self.request("GET", "/api/admin/stores", headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(len(stores["items"]), 1)

        status, store = self.request(
            "POST", "/api/admin/stores",
            {"name": "城东体验中心", "address": "北京市朝阳区健康路18号城东广场一层", "contactPhone": "400-123-4567", "businessHours": "09:00-18:00", "status": "ACTIVE"},
            auth,
        )
        self.assertEqual(status, 201)
        store_id = store["id"]
        self.assertEqual(store["address"], "北京市朝阳区健康路18号城东广场一层")
        self.assertNotIn("latitude", store)
        self.assertNotIn("longitude", store)

        status, second_store_snapshot = self.request("GET", f"/api/snapshot?userId=1&storeId={store_id}")
        self.assertEqual(status, 200)
        self.assertEqual(second_store_snapshot["selectedStoreId"], store_id)
        self.assertEqual(second_store_snapshot["store"]["name"], "城东体验中心")
        self.assertEqual(second_store_snapshot["gifts"][0]["available_quantity"], 0)

        status, gift = self.request(
            "POST", "/api/admin/gifts",
            {"name": "城东专属体验礼", "description": "仅限城东门店到店领取。", "pointsCost": 1,
             "marketPrice": 20, "imageKey": "gift", "status": "ACTIVE",
             "storeId": store_id, "availableQuantity": 1}, auth,
        )
        self.assertEqual(status, 201)
        status, refreshed = self.request("GET", f"/api/snapshot?userId=1&storeId={store_id}")
        self.assertEqual(status, 200)
        selected_gift = next(item for item in refreshed["gifts"] if item["id"] == gift["id"])
        self.assertEqual(selected_gift["available_quantity"], 1)

        status, pickup = self.request(
            "POST", "/api/pickups",
            {"userId": 1, "giftId": gift["id"], "storeId": store_id,
             "contactName": "王阿姨", "contactMobile": "13800000001",
             "privacyConsent": True, "requestId": "multi-store-pickup"},
        )
        self.assertEqual(status, 201)
        status, after_pickup = self.request("GET", f"/api/snapshot?userId=1&storeId={store_id}")
        self.assertEqual(status, 200)
        selected_gift = next(item for item in after_pickup["gifts"] if item["id"] == gift["id"])
        self.assertEqual(selected_gift["available_quantity"], 0)

        status, no_stock = self.request(
            "POST", "/api/pickups",
            {"userId": 1, "giftId": gift["id"], "storeId": store_id,
             "contactName": "王阿姨", "contactMobile": "13800000001",
             "privacyConsent": True, "requestId": "multi-store-no-stock"},
        )
        self.assertEqual(status, 409)
        self.assertEqual(no_stock["message"], "您选择的门店暂时没有库存")

    def test_comprehensive_admin_watch_member_and_gift_image_management(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        auth = self.admin_auth()
        self.watch_30_seconds(1, "admin-detail")

        status, watch = self.request("GET", "/api/admin/watch-details", headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(watch["mode"], "users")
        self.assertEqual(watch["summary"]["totalValidSeconds"], 30)
        self.assertEqual(watch["pagination"]["total"], 1)
        self.assertEqual(watch["items"][0]["total_valid_seconds"], 30)
        self.assertEqual(watch["items"][0]["watched_video_count"], 1)
        self.assertEqual(watch["items"][0]["earned_points"], 1)
        self.assertIsNotNone(watch["items"][0]["last_watched_at"])
        status, watch_detail = self.request(
            "GET", "/api/admin/watch-details?mode=details&userId=1&page=1&pageSize=10", headers=auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(watch_detail["user"]["id"], 1)
        self.assertEqual(watch_detail["items"][0]["valid_seconds"], 30)
        self.assertEqual(watch_detail["items"][0]["earned_points"], 1)
        self.assertEqual(watch_detail["items"][0]["completion_percent"], 66.7)
        self.assertNotIn("heartbeat_count", watch_detail["items"][0])
        status, no_match = self.request(
            "GET", "/api/admin/watch-details?q=definitely-not-a-user", headers=auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(no_match["pagination"]["total"], 0)
        self.assertEqual(no_match["items"], [])

        status, member = self.request(
            "PATCH", "/api/admin/users/1",
            {"name": "王阿姨", "mobile": "13800000000", "tags": "重点邀约,已到店",
             "notes": "下周回访", "status": "ACTIVE"}, auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(member["mobile"], "13800000000")
        status, member_detail = self.request("GET", "/api/admin/users/1", headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(member_detail["user"]["tags"], "重点邀约,已到店")

        png = b"\x89PNG\r\n\x1a\n" + b"test-image"
        status, uploaded = self.request(
            "POST", "/api/admin/uploads/images",
            {"dataUrl": "data:image/png;base64," + base64.b64encode(png).decode("ascii")}, auth,
        )
        self.assertEqual(status, 201)
        self.assertTrue(uploaded["url"].startswith("/media/uploads/gift-"))
        status, gift = self.request(
            "POST", "/api/admin/gifts",
            {"name": "图片可更换礼品", "description": "到店领取", "pointsCost": 6,
             "marketPrice": 20, "imageKey": "gift", "imageUrl": uploaded["url"],
             "status": "ACTIVE", "storeId": 1, "availableQuantity": 3}, auth,
        )
        self.assertEqual(status, 201)
        online = next(item for item in self.snapshot(1)["gifts"] if item["id"] == gift["id"])
        self.assertEqual(online["image_url"], uploaded["url"])
        status, _ = self.request("PATCH", f"/api/admin/gifts/{gift['id']}", {"status": "INACTIVE"}, auth)
        self.assertEqual(status, 200)
        self.assertNotIn(gift["id"], [item["id"] for item in self.snapshot(1)["gifts"]])
        (ROOT / "web" / uploaded["url"].lstrip("/")).unlink(missing_ok=True)

    def test_public_snapshot_does_not_expose_operations_data(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        public = self.snapshot(1)
        for forbidden_key in ["users", "staffPickups", "adminLogs"]:
            self.assertNotIn(forbidden_key, public)
        self.assertEqual(public["invitations"], [])

    def test_user_session_identifies_user_without_frontend_user_id(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        status, login = self.request("POST", "/api/auth/dev-login", {"userId": 1})
        self.assertEqual(status, 200)
        user_auth = {"Authorization": f"Bearer {login['token']}"}
        status, data = self.request("GET", "/api/snapshot", headers=user_auth)
        self.assertEqual(status, 200)
        self.assertEqual(data["user"]["id"], 1)
        status, error = self.request("GET", "/api/admin/videos", headers=user_auth)
        self.assertEqual(status, 401)
        self.assertEqual(error["code"], "UNAUTHORIZED")

    def test_user_can_logout_only_the_current_session(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        status, first_login = self.request("POST", "/api/auth/dev-login", {"userId": 1})
        self.assertEqual(status, 200)
        status, second_login = self.request("POST", "/api/auth/dev-login", {"userId": 1})
        self.assertEqual(status, 200)
        first_auth = {"Authorization": f"Bearer {first_login['token']}"}
        second_auth = {"Authorization": f"Bearer {second_login['token']}"}

        status, result = self.request("POST", "/api/account/logout", {}, first_auth)
        self.assertEqual(status, 200)
        self.assertTrue(result["ok"])
        status, error = self.request("GET", "/api/snapshot", headers=first_auth)
        self.assertEqual(status, 401)
        status, snapshot = self.request("GET", "/api/snapshot", headers=second_auth)
        self.assertEqual(status, 200)
        self.assertEqual(snapshot["user"]["id"], 1)

    def test_user_profile_saves_avatar_and_nickname_after_authorized_action(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        status, login = self.request("POST", "/api/auth/dev-login", {"userId": 1})
        self.assertEqual(status, 200)
        auth = {"Authorization": f"Bearer {login['token']}"}
        status, before = self.request("GET", "/api/snapshot", headers=auth)
        self.assertEqual(status, 200)
        self.assertFalse(before["user"]["profile_completed"])
        status, updated = self.request(
            "PATCH", "/api/profile",
            {"name": "测试用户", "avatarUrl": "https://thirdwx.qlogo.cn/test-avatar"}, auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["user"]["name"], "测试用户")
        self.assertEqual(updated["user"]["avatar_url"], "https://thirdwx.qlogo.cn/test-avatar")
        self.assertFalse(updated["user"]["profile_completed"])
        status, error = self.request("POST", "/api/profile/phone", {}, auth)
        self.assertEqual(status, 400)
        self.assertEqual(error["code"], "PHONE_CODE_REQUIRED")

    def test_user_authorized_avatar_and_phone_sync_to_admin_member_record(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        status, login = self.request("POST", "/api/auth/dev-login", {"userId": 1})
        self.assertEqual(status, 200)
        auth = {"Authorization": f"Bearer {login['token']}"}
        jpeg = base64.b64encode(b"\xff\xd8\xff\xe0authorized-avatar").decode("ascii")
        status, uploaded = self.request(
            "POST", "/api/profile/avatar", {"dataUrl": f"data:image/jpeg;base64,{jpeg}"}, auth,
        )
        self.assertEqual(status, 201)
        self.assertTrue(uploaded["url"].startswith("/media/uploads/avatar-1-"))
        status, _ = self.request("PATCH", "/api/profile", {"name": "微信授权用户"}, auth)
        self.assertEqual(status, 200)

        class FakeResponse:
            def __init__(self, payload):
                self.payload = json.dumps(payload).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return self.payload

        responses = [
            FakeResponse({"access_token": "phone-test-token"}),
            FakeResponse({"errcode": 0, "phone_info": {"purePhoneNumber": "13800001234"}}),
        ]
        with patch.dict(os.environ, {"WX_APPID": "test-appid", "WX_APPSECRET": "test-secret"}), patch(
            "app.server.urlopen", side_effect=responses
        ) as mocked_urlopen:
            status, phone = self.request("POST", "/api/profile/phone", {"code": "one-time-code"}, auth)
        self.assertEqual(status, 200)
        phone_request = mocked_urlopen.call_args_list[1].args[0]
        self.assertIn("/wxa/business/getuserphonenumber?access_token=", phone_request.full_url)
        self.assertEqual(phone["mobile"], "13800001234")
        self.assertTrue(phone["user"]["profile_completed"])

        status, members = self.request("GET", "/api/admin/users", headers=self.admin_auth())
        self.assertEqual(status, 200)
        member = next(item for item in members["items"] if item["id"] == 1)
        self.assertEqual(member["name"], "微信授权用户")
        self.assertEqual(member["mobile"], "13800001234")
        self.assertEqual(member["avatar_url"], uploaded["url"])
        self.assertTrue(member["profile_completed"])
        (ROOT / "storage" / uploaded["url"].removeprefix("/media/")).unlink(missing_ok=True)

    def test_admin_can_unpublish_and_delete_legacy_video_with_invalid_media_url(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        auth = self.admin_auth()
        with connect() as connection:
            cursor = connection.execute(
                """INSERT INTO videos
                   (title, summary, media_url, category, duration_seconds,
                    reward_interval_seconds, reward_points, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    "失效旧视频",
                    "用于验证坏地址不会阻塞下架和删除。",
                    "oss://expired/video.mp4",
                    "兼容测试",
                    120,
                    30,
                    1,
                    "PUBLISHED",
                ),
            )
            video_id = int(cursor.lastrowid)
            connection.execute(
                "INSERT INTO watch_progress (user_id, video_id, valid_seconds, rewarded_units) VALUES (1, ?, 30, 1)",
                (video_id,),
            )

        status, updated = self.request(
            "PATCH", f"/api/admin/videos/{video_id}", {"status": "OFFLINE"}, auth
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["status"], "OFFLINE")
        self.assertEqual(updated["media_url"], "oss://expired/video.mp4")

        status, deleted = self.request("DELETE", f"/api/admin/videos/{video_id}", headers=auth)
        self.assertEqual(status, 200)
        self.assertTrue(deleted["ok"])

        status, videos = self.request("GET", "/api/admin/videos", headers=auth)
        self.assertEqual(status, 200)
        self.assertNotIn(video_id, [item["id"] for item in videos["items"]])
        with connect() as connection:
            stored = connection.execute(
                "SELECT status, deleted_at FROM videos WHERE id=?", (video_id,)
            ).fetchone()
            self.assertEqual(stored["status"], "OFFLINE")
            self.assertTrue(stored["deleted_at"])
            self.assertEqual(
                connection.execute(
                    "SELECT valid_seconds FROM watch_progress WHERE user_id=1 AND video_id=?",
                    (video_id,),
                ).fetchone()[0],
                30,
            )
            delete_log = connection.execute(
                "SELECT action FROM admin_operation_logs WHERE target_type='VIDEO' AND target_id=? ORDER BY id DESC LIMIT 1",
                (str(video_id),),
            ).fetchone()
            self.assertEqual(delete_log["action"], "DELETE")

    def test_pickup_mini_code_is_generated_for_owner_and_not_exposed_to_others(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        status, login = self.request("POST", "/api/auth/dev-login", {"userId": 1})
        self.assertEqual(status, 200)
        auth = {"Authorization": f"Bearer {login['token']}"}
        status, pickup = self.request(
            "POST", "/api/pickups",
            {"giftId": 1, "storeId": 1, "contactName": "王阿姨", "contactMobile": "13800000001",
             "privacyConsent": True, "requestId": "mini-code-pickup"}, auth,
        )
        self.assertEqual(status, 201)
        with patch("app.server.generate_wechat_mini_code", return_value=b"\x89PNG\r\n\x1a\n") as generator:
            status, result = self.request("GET", f"/api/pickups/{pickup['id']}/mini-code?envVersion=trial", headers=auth)
        self.assertEqual(status, 200)
        self.assertTrue(result["imageData"].startswith("data:image/png;base64,"))
        generator.assert_called_once_with(f"p{pickup['id']}v{pickup['voucherCode']}", "pages/verifier/verifier", "trial")

        with connect() as connection:
            other_user_id, _ = find_or_create_wechat_user(connection, "mini-code-other-openid", "")
        status, other_login = self.request("POST", "/api/auth/dev-login", {"userId": other_user_id})
        self.assertEqual(status, 200)
        other_auth = {"Authorization": f"Bearer {other_login['token']}"}
        with patch("app.server.generate_wechat_mini_code", return_value=b"\x89PNG\r\n\x1a\n") as generator:
            status, error = self.request("GET", f"/api/pickups/{pickup['id']}/mini-code", headers=other_auth)
        self.assertEqual(status, 404)
        self.assertEqual(error["code"], "PICKUP_NOT_FOUND")
        generator.assert_not_called()

    def test_wechat_mini_code_accepts_jpeg_response_from_provider(self) -> None:
        class FakeHeaders:
            def get_content_type(self):
                return "image/jpeg"

        class FakeResponse:
            def __init__(self, body, headers=None):
                self.body = body
                self.headers = headers or FakeHeaders()

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return self.body

        token_response = FakeResponse(b'{"access_token":"test-token"}')
        jpeg_response = FakeResponse(b"\xff\xd8\xff\xe0test-jpeg")
        with patch.dict(os.environ, {"WX_APPID": "test-appid", "WX_APPSECRET": "test-secret"}), patch(
            "app.server.urlopen", side_effect=[token_response, jpeg_response]
        ) as mocked_urlopen:
            image_bytes = generate_wechat_mini_code("i=TEST0001", "pages/home/home")
        self.assertTrue(image_bytes.startswith(b"\xff\xd8\xff"))
        mini_code_request = mocked_urlopen.call_args_list[1].args[0]
        request_payload = json.loads(mini_code_request.data.decode("utf-8"))
        self.assertTrue(request_payload["is_hyaline"])
        self.assertEqual(request_payload["env_version"], "release")

    def test_unbound_user_can_bind_invite_code_once(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        initial_inviter_points = self.snapshot(1)["user"]["points"]
        status, created = self.request(
            "POST", "/api/invitations/create-invitee",
            {"inviterId": 1, "name": "待绑定用户", "requestId": "bind-test-create"},
        )
        self.assertEqual(status, 201)
        invitee_id = created["inviteeUserId"]
        with closing(connect()) as connection:
            connection.execute("DELETE FROM invitations WHERE invitee_user_id=?", (invitee_id,))
            inviter_code = connection.execute("SELECT invite_code FROM users WHERE id=1").fetchone()[0]
            connection.commit()
        status, login = self.request("POST", "/api/auth/dev-login", {"userId": invitee_id})
        self.assertEqual(status, 200)
        auth = {"Authorization": f"Bearer {login['token']}"}
        status, result = self.request("POST", "/api/invitations/bind", {"inviteCode": inviter_code}, auth)
        self.assertEqual(status, 201)
        self.assertTrue(result["bound"])
        self.assertIsNotNone(result["invitationReward"])
        self.assertEqual(self.snapshot(1)["user"]["points"], initial_inviter_points + 50)
        self.assertEqual(self.snapshot(invitee_id)["user"]["points"], 10)
        status, duplicate = self.request("POST", "/api/invitations/bind", {"inviteCode": inviter_code}, auth)
        self.assertEqual(status, 409)
        self.assertEqual(duplicate["code"], "INVITATION_ALREADY_BOUND")

    def invitation_test_users(self, count: int) -> list:
        users = []
        with closing(connect()) as connection:
            for _ in range(count):
                user_id, _ = find_or_create_wechat_user(connection, secrets.token_hex(16))
                code = connection.execute("SELECT invite_code FROM users WHERE id=?", (user_id,)).fetchone()[0]
                users.append((user_id, code))
            connection.commit()
        result = []
        for user_id, code in users:
            status, login = self.request("POST", "/api/auth/dev-login", {"userId": user_id})
            self.assertEqual(status, 200)
            result.append((user_id, code, {"Authorization": f"Bearer {login['token']}"}))
        return result

    def test_invitation_rejects_indirect_cycle_without_issuing_points(self) -> None:
        a, b, c = self.invitation_test_users(3)
        for inviter, invitee in [(a, b), (b, c)]:
            status, _ = self.request("POST", "/api/invitations/bind", {"inviteCode": inviter[1]}, invitee[2])
            self.assertEqual(status, 201)
        before = [self.snapshot(user[0])["user"]["points"] for user in (a, b, c)]
        status, error = self.request("POST", "/api/invitations/bind", {"inviteCode": c[1]}, a[2])
        self.assertEqual((status, error["code"]), (409, "INVITATION_CYCLE"))
        self.assertEqual(before, [self.snapshot(user[0])["user"]["points"] for user in (a, b, c)])
        status, error = self.request("POST", "/api/invitations/bind", {"inviteCode": c[1]}, b[2])
        self.assertEqual((status, error["code"]), (409, "INVITATION_ALREADY_BOUND"))

    def test_simultaneous_reciprocal_invites_only_reward_one_relation(self) -> None:
        a, b = self.invitation_test_users(2)
        barrier = threading.Barrier(2)
        def bind(pair):
            inviter, invitee = pair
            barrier.wait(timeout=5)
            return self.request("POST", "/api/invitations/bind", {"inviteCode": inviter[1]}, invitee[2])
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(bind, [(a, b), (b, a)]))
        self.assertEqual(sorted(status for status, _ in results), [201, 409])
        self.assertEqual(next(body["code"] for status, body in results if status == 409), "INVITATION_CYCLE")
        with closing(connect()) as connection:
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM invitations WHERE invitee_user_id IN (?,?)", (a[0], b[0])
            ).fetchone()[0], 1)
        self.assertEqual(sum(self.snapshot(user[0])["user"]["points"] for user in (a, b)), 60)

    def test_wechat_login_binds_and_rewards_immediately(self) -> None:
        class FakeWechatResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b'{"openid":"wechat-immediate-reward"}'

        self.request("POST", "/api/dev/reset", {})
        with closing(connect()) as connection:
            inviter_code = connection.execute(
                "SELECT invite_code FROM users WHERE id=1"
            ).fetchone()[0]
        with patch.dict(os.environ, {"WX_APPID": "test-appid", "WX_APPSECRET": "test-secret"}), patch(
            "app.server.urlopen", return_value=FakeWechatResponse()
        ):
            status, login = self.request(
                "POST", "/api/auth/wechat-login",
                {"code": "valid-code", "inviteCode": inviter_code, "inviteSource": "SHARE_LINK"},
            )
        self.assertEqual(status, 200)
        self.assertTrue(login["invitationBound"])
        self.assertIsNotNone(login["invitationReward"])
        invitee_auth = {"Authorization": f"Bearer {login['token']}"}
        status, invitee_snapshot = self.request("GET", "/api/snapshot", headers=invitee_auth)
        self.assertEqual(status, 200)
        self.assertEqual(invitee_snapshot["user"]["points"], 10)
        self.assertEqual(self.snapshot(1)["user"]["points"], 55)

    def test_wechat_login_ignores_cycle_and_still_logs_in(self) -> None:
        a, b = self.invitation_test_users(2)
        status, _ = self.request("POST", "/api/invitations/bind", {"inviteCode": a[1]}, b[2])
        self.assertEqual(status, 201)
        with closing(connect()) as connection:
            openid = connection.execute("SELECT wechat_openid FROM users WHERE id=?", (a[0],)).fetchone()[0]
        response = io.BytesIO(json.dumps({"openid": openid}).encode())
        before = self.snapshot(a[0])["user"]["points"]
        with patch.dict(os.environ, {"WX_APPID": "test-appid", "WX_APPSECRET": "test-secret"}), patch(
            "app.server.urlopen", return_value=response
        ):
            status, login = self.request("POST", "/api/auth/wechat-login", {"code": "valid", "inviteCode": b[1]})
        self.assertEqual(status, 200)
        self.assertFalse(login["invitationBound"])
        self.assertIsNone(login["invitationReward"])
        self.assertEqual(self.snapshot(a[0])["user"]["points"], before)

    def test_real_watch_session_increments_video_view_count(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        status, login = self.request("POST", "/api/auth/dev-login", {"userId": 1})
        self.assertEqual(status, 200)
        user_auth = {"Authorization": f"Bearer {login['token']}"}
        before = self.snapshot(1)["videos"][0]["view_count"]
        status, session = self.request("POST", "/api/watch/sessions", {"videoId": 1}, user_auth)
        self.assertEqual(status, 201)
        self.assertTrue(session["sessionToken"])
        self.assertEqual(self.snapshot(1)["videos"][0]["view_count"], before + 1)

    def test_pickup_requires_privacy_consent_and_account_can_be_deactivated(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        status, login = self.request("POST", "/api/auth/dev-login", {"userId": 1})
        self.assertEqual(status, 200)
        user_auth = {"Authorization": f"Bearer {login['token']}"}
        status, error = self.request(
            "POST", "/api/pickups",
            {"giftId": 1, "storeId": 1, "contactName": "测试用户",
             "contactMobile": "13800000000", "requestId": "privacy-required"},
            user_auth,
        )
        self.assertEqual(status, 400)
        self.assertEqual(error["code"], "PRIVACY_CONSENT_REQUIRED")

        status, error = self.request("POST", "/api/account/deactivate", {"confirm": False}, user_auth)
        self.assertEqual(status, 400)
        self.assertEqual(error["code"], "CONFIRMATION_REQUIRED")
        status, result = self.request("POST", "/api/account/deactivate", {"confirm": True}, user_auth)
        self.assertEqual(status, 200)
        self.assertTrue(result["ok"])
        status, error = self.request("GET", "/api/snapshot", headers=user_auth)
        self.assertEqual(status, 401)

    def test_concurrent_duplicate_point_adjustment_only_applies_once(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        auth = self.admin_auth()
        payload = {"userId": 1, "amount": 4, "reason": "并发测试", "requestId": "same-key"}
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(lambda _: self.request("POST", "/api/admin/points/adjust", payload, auth), range(2))
            )
        self.assertTrue(all(status == 200 for status, _ in results))
        self.assertEqual(self.snapshot(1)["user"]["points"], 9)

    def test_appearance_save_accepts_bundled_image_and_rejects_invalid_defaults(self) -> None:
        from app import server
        self.request("POST", "/api/dev/reset", {})
        auth = self.admin_auth()
        folder = server.MEDIA_ROOT / "defaults"
        folder.mkdir(exist_ok=True)
        image = folder / "appearance-test.png"
        Image.new("RGB", (2, 2), "white").save(image)
        try:
            values = {"mini_home_background_url": "/media/defaults/appearance-test.png",
                      "mini_videos_title": "看视频 懂健康"}
            for _ in range(2):
                status, result = self.request("PATCH", "/api/admin/configs", {"values": values}, auth)
                self.assertEqual(status, 200, result)
                self.assertEqual(result["values"], values)
            self.assertEqual(self.snapshot(1)["mobileConfig"]["videosTitle"], "看视频 懂健康")
            for url in ["/media/defaults/missing.png", "/media/defaults/../appearance-test.png",
                        "/media/defaults/%2e%2e/appearance-test.png", "/media/defaults/config.txt",
                        "http://example.com/banner.png"]:
                status, error = self.request("PATCH", "/api/admin/configs", {"values": {
                    "mini_videos_title": "不应写入", "mini_home_background_url": url}}, auth)
                self.assertEqual(status, 400, url)
                self.assertIn("首页背景图", error["message"])
                self.assertEqual(self.snapshot(1)["mobileConfig"]["videosTitle"], "看视频 懂健康")
        finally:
            image.unlink(missing_ok=True)

    def test_dashboard_config_logs_and_simple_roles(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        auth = self.admin_auth()
        status, dashboard = self.request("GET", "/api/admin/dashboard", headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(dashboard["counts"]["users"], 1)
        status, updated = self.request(
            "PATCH", "/api/admin/configs",
            {"values": {
                "pickup_valid_days": 10,
                "admin_description_dashboard": "查看今日运营重点。",
                "customer_service_phone": "400-123-4567",
                "mini_home_subtitle": "到店领取体验礼",
                "mini_home_background_url": "https://cdn.example.com/home.webp",
            }}, auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["values"]["pickup_valid_days"], "10")
        self.assertEqual(updated["values"]["admin_description_dashboard"], "查看今日运营重点。")
        self.assertEqual(updated["values"]["customer_service_phone"], "400-123-4567")
        self.assertEqual(updated["values"]["mini_home_subtitle"], "到店领取体验礼")
        status, user_snapshot = self.request("GET", "/api/snapshot?userId=1")
        self.assertEqual(status, 200)
        self.assertNotIn("homeTitle", user_snapshot["mobileConfig"])
        self.assertEqual(user_snapshot["mobileConfig"]["homeSubtitle"], "到店领取体验礼")
        self.assertEqual(user_snapshot["mobileConfig"]["homeBackgroundUrl"], "https://cdn.example.com/home.webp")
        status, configs = self.request("GET", "/api/admin/configs", headers=auth)
        self.assertEqual(status, 200)
        background_config = next(item for item in configs["items"] if item["config_key"] == "mini_home_background_url")
        self.assertEqual(background_config["default_value"], "")
        status, restored = self.request(
            "PATCH", "/api/admin/configs", {"values": {"mini_home_background_url": background_config["default_value"]}}, auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(restored["values"]["mini_home_background_url"], "")
        status, logs = self.request("GET", "/api/admin/logs", headers=auth)
        self.assertEqual(status, 200)
        self.assertTrue(any(item["target_type"] == "CONFIG" for item in logs["items"]))

        status, verifier = self.request(
            "POST", "/api/admin/login", {"username": "verifier", "password": TEST_VERIFIER_PASSWORD}
        )
        self.assertEqual(status, 200)
        verifier_auth = {"Authorization": f"Bearer {verifier['token']}"}
        status, error = self.request("GET", "/api/admin/configs", headers=verifier_auth)
        self.assertEqual(status, 403)
        self.assertEqual(error["code"], "FORBIDDEN")
        status, _ = self.request("GET", "/api/admin/pickups", headers=verifier_auth)
        self.assertEqual(status, 200)

        status, created_staff = self.request(
            "POST", "/api/admin/staff",
            {
                "username": "realverifier",
                "displayName": "真实核销员",
                "initialPassword": "StrongTest123!",
                "storeId": 1,
                "wechatName": "真实核销员微信",
                "wechatOpenid": "staff-openid-realverifier",
                "wechatMobile": "13900000001",
            }, auth,
        )
        self.assertEqual(status, 201)
        self.assertEqual(created_staff["role"], "STORE_VERIFIER")
        self.assertEqual(created_staff["wechat_name"], "真实核销员微信")
        self.assertEqual(created_staff["wechat_mobile"], "13900000001")
        self.assertNotIn("password_hash", created_staff)
        status, new_verifier = self.request(
            "POST", "/api/admin/login",
            {"username": "realverifier", "password": "StrongTest123!"},
        )
        self.assertEqual(status, 200)
        new_verifier_auth = {"Authorization": f"Bearer {new_verifier['token']}"}
        status, _ = self.request("GET", "/api/admin/pickups", headers=new_verifier_auth)
        self.assertEqual(status, 200)
        status, error = self.request("GET", "/api/admin/configs", headers=new_verifier_auth)
        self.assertEqual(status, 403)
        self.assertEqual(error["code"], "FORBIDDEN")

        status, created_admin = self.request(
            "POST", "/api/admin/staff",
            {
                "username": "secondadmin",
                "displayName": "第二管理员",
                "initialPassword": TEST_CREATED_ADMIN_PASSWORD,
                "role": "ADMIN",
            }, auth,
        )
        self.assertEqual(status, 201)
        self.assertEqual(created_admin["role"], "ADMIN")
        self.assertIsNone(created_admin["store_id"])
        status, transferred = self.request(
            "PATCH", f"/api/admin/staff/{created_admin['id']}",
            {"role": "STORE_VERIFIER", "storeId": 1, "status": "ACTIVE"}, auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(transferred["role"], "STORE_VERIFIER")
        self.assertEqual(transferred["store_id"], 1)

        status, updated_staff = self.request(
            "PATCH", f"/api/admin/staff/{created_staff['id']}", {"status": "DISABLED"}, auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated_staff["status"], "DISABLED")
        status, _ = self.request("GET", "/api/admin/pickups", headers=new_verifier_auth)
        self.assertEqual(status, 401)
        status, _ = self.request(
            "POST", "/api/admin/login",
            {"username": "realverifier", "password": "StrongTest123!"},
        )
        self.assertEqual(status, 401)

    def test_poster_templates_are_admin_managed_and_public_active_only(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        with connect() as connection:
            connection.execute("DELETE FROM poster_templates")
            connection.commit()
        auth = self.admin_auth()
        png = base64.b64encode(
            b"\x89PNG\r\n\x1a\n" + b"poster-template-test"
        ).decode("ascii")
        status, uploaded = self.request(
            "POST", "/api/admin/uploads/images",
            {"kind": "poster", "dataUrl": f"data:image/png;base64,{png}"}, auth,
        )
        self.assertEqual(status, 201)
        self.assertTrue(uploaded["url"].startswith("/media/uploads/poster-"))
        template_payload = {
            "name": "清新叶影",
            "imageUrl": uploaded["url"],
            "width": 720,
            "height": 1112,
            "qrX": 0.68,
            "qrY": 0.77,
            "qrSize": 0.2,
            "codeColor": "#176f61",
            "status": "ACTIVE",
            "sortOrder": 10,
            "sourceNote": "独立海报工具入选模板",
        }
        status, created = self.request("POST", "/api/admin/poster-templates", template_payload, auth)
        self.assertEqual(status, 201)
        self.assertEqual(created["name"], "清新叶影")
        status, public = self.request("GET", "/api/posters/templates")
        self.assertEqual(status, 200)
        self.assertEqual(len(public["items"]), 1)
        self.assertEqual(public["items"][0]["qr_x"], 0.68)

        status, updated = self.request(
            "PATCH", f"/api/admin/poster-templates/{created['id']}", {"status": "INACTIVE"}, auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["status"], "INACTIVE")
        status, public = self.request("GET", "/api/posters/templates")
        self.assertEqual(status, 200)
        self.assertEqual(public["items"], [])

        status, error = self.request(
            "POST", "/api/admin/poster-templates",
            {**template_payload, "qrX": 0.9, "qrSize": 0.2}, auth,
        )
        self.assertEqual(status, 400)
        self.assertEqual(error["code"], "INVALID_POSTER_TEMPLATE")
        status, removed = self.request("DELETE", f"/api/admin/poster-templates/{created['id']}", headers=auth)
        self.assertEqual(status, 200)
        self.assertTrue(removed["removed"])
        (ROOT / "storage" / uploaded["url"].removeprefix("/media/")).unlink(missing_ok=True)

    def test_default_invite_poster_is_ready_with_fixed_mini_code_position(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        status, public = self.request("GET", "/api/posters/templates")
        self.assertEqual(status, 200)
        self.assertEqual(len(public["items"]), 1)
        template = public["items"][0]
        self.assertEqual(template["image_url"], "/media/defaults/invite-poster-v1.jpg")
        self.assertAlmostEqual(template["qr_x"], 0.690)
        self.assertAlmostEqual(template["qr_y"], 0.725)
        self.assertAlmostEqual(template["qr_size"], 0.235)
        status, headers, body = self.raw_request("GET", template["image_url"])
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "image/jpeg")
        self.assertTrue(body.startswith(b"\xff\xd8\xff"))

    def test_server_composes_full_resolution_invitation_poster(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        status, templates = self.request("GET", "/api/posters/templates")
        self.assertEqual(status, 200)
        template = templates["items"][0]
        status, login = self.request("POST", "/api/auth/dev-login", {"userId": 1})
        self.assertEqual(status, 200)
        auth = {"Authorization": f"Bearer {login['token']}"}
        mini_code_buffer = io.BytesIO()
        sample_code = Image.new("RGB", (430, 430), "#ffffff")
        ImageDraw.Draw(sample_code).rectangle((90, 90, 340, 340), fill="#dd2233")
        sample_code.save(mini_code_buffer, format="PNG")
        with patch("app.server.generate_wechat_mini_code", return_value=mini_code_buffer.getvalue()) as generator:
            status, result = self.request(
                "GET", f"/api/invitations/poster?templateId={template['id']}", headers=auth,
            )
        self.assertEqual(status, 200)
        generator.assert_called_once_with(f"i={result['inviteCode']}", "pages/home/home", "release")
        self.assertEqual(result["mimeType"], "image/jpeg")
        encoded = result["imageData"].split(",", 1)[1]
        qr_x = round(1024 * 0.690)
        qr_y = round(1536 * 0.725)
        qr_size = round(1024 * 0.235)
        with Image.open(ROOT / "storage" / "defaults" / "invite-poster-v1.jpg") as source_poster:
            source_background = source_poster.convert("RGB").getpixel((qr_x + 8, qr_y + 8))
        with Image.open(io.BytesIO(base64.b64decode(encoded))) as poster:
            self.assertEqual(poster.size, (1024, 1536))
            transparent_corner = poster.getpixel((qr_x + 8, qr_y + 8))
            center = poster.getpixel((round(qr_x + qr_size / 2), round(qr_y + qr_size / 2)))
        self.assertLess(max(abs(actual - expected) for actual, expected in zip(transparent_corner, source_background)), 30)
        self.assertGreater(center[0], 180)
        self.assertLess(center[1], 90)
        self.assertLess(center[2], 100)

    def test_mini_code_failure_returns_safe_trace_id(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        status, login = self.request("POST", "/api/auth/dev-login", {"userId": 1})
        self.assertEqual(status, 200)
        auth = {"Authorization": f"Bearer {login['token']}"}
        with patch.dict(os.environ, {"WX_APPID": "test-appid", "WX_APPSECRET": "test-secret"}), \
             patch("app.server.urlopen", side_effect=urllib.error.URLError("test-only network failure")):
            status, error = self.request("GET", "/api/invitations/mini-code", headers=auth)
        self.assertEqual(status, 502)
        self.assertEqual(error["code"], "MINI_CODE_FAILED")
        self.assertRegex(error["message"], r"记录号 [A-F0-9]{12}")
        self.assertNotIn("test-only network failure", error["message"])

    def test_catalog_delete_blocks_pending_and_preserves_completed_pickups(self) -> None:
        self.request('POST', '/api/dev/reset', {})
        auth = self.admin_auth()
        status, pickup = self.request('POST', '/api/pickups', {
            'userId': 1, 'giftId': 1, 'storeId': 1, 'contactName': '测试顾客',
            'contactMobile': '13800000001', 'privacyConsent': True, 'requestId': 'delete-history'})
        self.assertEqual(status, 201)
        for path in ('gifts', 'stores'):
            status, error = self.request('DELETE', f'/api/admin/{path}/1', headers=auth)
            self.assertEqual((status, error['code']), (409, 'PENDING_PICKUPS'))
        for action, extra in [('contacted', {}), ('verify', {'voucherCode': pickup['voucherCode']})]:
            status, _ = self.request('POST', f"/api/staff/pickups/{pickup['id']}/{action}",
                                     {'requestId': 'delete-' + action, **extra}, auth)
            self.assertEqual(status, 200)
        points = self.snapshot(1)['user']['points']
        for path in ('gifts', 'stores'):
            for _ in range(2):
                status, result = self.request('DELETE', f'/api/admin/{path}/1', headers=auth)
                self.assertEqual(status, 200)
                self.assertTrue(result['deleted'])
            status, _ = self.request('PATCH', f'/api/admin/{path}/1', {'status': 'ACTIVE'}, auth)
            self.assertEqual(status, 404)
            status, data = self.request('GET', f'/api/admin/{path}', headers=auth)
            self.assertEqual(status, 200)
            self.assertNotIn(1, [item['id'] for item in data['items']])
        after = self.snapshot(1)
        self.assertEqual(after['user']['points'], points)
        self.assertEqual(next(p for p in after['pickups'] if p['id'] == pickup['id'])['status'], 'PICKED_UP')
        with closing(connect()) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM admin_operation_logs WHERE action='DELETE' AND target_type IN ('GIFT','STORE')").fetchone()[0], 2)

    def test_deleted_last_store_does_not_break_video_browsing(self) -> None:
        self.request('POST', '/api/dev/reset', {})
        auth = self.admin_auth()
        _, stores = self.request('GET', '/api/admin/stores', headers=auth)
        for store in stores['items']:
            status, _ = self.request('DELETE', f"/api/admin/stores/{store['id']}", headers=auth)
            self.assertEqual(status, 200)
        after = self.snapshot(1)
        self.assertEqual(after['stores'], [])
        self.assertEqual(after['gifts'], [])
        self.assertTrue(after['videos'])
        status, _ = self.request('PATCH', '/api/admin/inventory/1/1', {'availableQuantity': 5}, auth)
        self.assertEqual(status, 404)

    def test_catalog_delete_requires_admin(self) -> None:
        self.request('POST', '/api/dev/reset', {})
        status, login = self.request('POST', '/api/admin/login', {'username': 'verifier', 'password': TEST_VERIFIER_PASSWORD})
        self.assertEqual(status, 200)
        auth = {'Authorization': 'Bearer ' + login['token']}
        for path in ('gifts', 'stores'):
            status, _ = self.request('DELETE', f'/api/admin/{path}/1', headers=auth)
            self.assertEqual(status, 403)

    def test_expired_pickup_refunds_points_and_restores_inventory(self) -> None:
        status, _ = self.request("POST", "/api/dev/reset", {})
        self.assertEqual(status, 200)
        self.watch_30_seconds(1, "expiry-watch")
        before = self.snapshot(1)
        pickup_payload = {
            "userId": 1,
            "giftId": 1,
            "storeId": 1,
            "contactName": "王阿姨",
            "contactMobile": "13800000001",
            "privacyConsent": True,
            "requestId": "expiry-pickup-create",
        }
        status, pickup = self.request("POST", "/api/pickups", pickup_payload)
        self.assertEqual(status, 201)
        after_debit = self.snapshot(1)
        with closing(connect()) as connection:
            connection.execute(
                "UPDATE pickup_requests SET expires_at=? WHERE id=?",
                ("2000-01-01T00:00:00+00:00", pickup["id"]),
            )
            connection.commit()
        self.assertEqual(expire_due_pickups_once("2026-09-02T00:00:00+00:00"), 1)
        after_expiry = self.snapshot(1)
        self.assertEqual(after_expiry["user"]["points"], after_debit["user"]["points"] + 3)
        self.assertEqual(after_expiry["inventory"]["available_quantity"], before["inventory"]["available_quantity"])
        self.assertEqual(after_expiry["inventory"]["locked_quantity"], before["inventory"]["locked_quantity"])
        expired = next(item for item in after_expiry["pickups"] if item["id"] == pickup["id"])
        self.assertEqual(expired["status"], "EXPIRED")
        connection = connect()
        try:
            log = connection.execute(
                "SELECT operator_type, to_status FROM pickup_status_logs WHERE pickup_id=? ORDER BY id DESC LIMIT 1",
                (pickup["id"],),
            ).fetchone()
        finally:
            connection.close()
        self.assertEqual(dict(log), {"operator_type": "SYSTEM", "to_status": "EXPIRED"})

    def test_fifty_concurrent_viewers_create_sessions_and_record_views(self) -> None:
        status, _ = self.request("POST", "/api/dev/reset", {})
        self.assertEqual(status, 200)
        connection = connect()
        try:
            user_ids = []
            for index in range(50):
                user_id, _ = find_or_create_wechat_user(connection, f"stress-viewer-{index}")
                user_ids.append(user_id)
            connection.commit()
        finally:
            connection.close()

        def create_session(user_id: int) -> tuple[int, dict]:
            return self.request("POST", "/api/watch/sessions", {"userId": user_id, "videoId": 1})

        with ThreadPoolExecutor(max_workers=50) as pool:
            session_results = list(pool.map(create_session, user_ids))
        self.assertTrue(all(status == 201 for status, _ in session_results))
        session_tokens = [result["sessionToken"] for _, result in session_results]
        time.sleep(5)

        def heartbeat(item: tuple[int, str]) -> tuple[int, dict]:
            user_id, token = item
            return self.request(
                "POST",
                "/api/watch/heartbeat",
                {"userId": user_id, "sessionToken": token, "positionSeconds": 5, "playing": True,
                 "pageVisible": True, "playbackRate": 1, "requestId": f"stress-heartbeat-{user_id}"},
            )

        with ThreadPoolExecutor(max_workers=50) as pool:
            heartbeat_results = list(pool.map(heartbeat, zip(user_ids, session_tokens)))
        self.assertTrue(all(status == 200 for status, _ in heartbeat_results))
        self.assertTrue(all(result["acceptedSeconds"] == 5 for _, result in heartbeat_results))
        connection = connect()
        try:
            view_count = connection.execute("SELECT view_count FROM videos WHERE id=1").fetchone()[0]
            recorded_users = connection.execute(
                "SELECT COUNT(*) FROM watch_progress WHERE video_id=1 AND valid_seconds=5"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(view_count, 50)
        self.assertEqual(recorded_users, 50)

    def test_fifty_concurrent_pickups_cannot_oversell_one_gift(self) -> None:
        status, _ = self.request("POST", "/api/dev/reset", {})
        self.assertEqual(status, 200)
        connection = connect()
        try:
            user_ids = []
            for index in range(50):
                user_id, _ = find_or_create_wechat_user(connection, f"stress-buyer-{index}")
                user_ids.append(user_id)
                connection.execute("UPDATE users SET points=10 WHERE id=?", (user_id,))
            connection.commit()
        finally:
            connection.close()
        auth = self.admin_auth()
        status, gift = self.request(
            "POST", "/api/admin/gifts",
            {"name": "并发库存礼", "description": "并发测试", "pointsCost": 3,
             "marketPrice": 1, "imageKey": "stress", "status": "ACTIVE",
             "storeId": 1, "availableQuantity": 1}, auth,
        )
        self.assertEqual(status, 201)

        def submit(user_id: int) -> tuple[int, dict]:
            return self.request(
                "POST", "/api/pickups",
                {"userId": user_id, "giftId": gift["id"], "storeId": 1,
                 "contactName": f"测试用户{user_id}", "contactMobile": "13800000001",
                 "privacyConsent": True, "requestId": f"stress-pickup-{user_id}"},
            )

        with ThreadPoolExecutor(max_workers=50) as pool:
            results = list(pool.map(submit, user_ids))
        success = [(user_id, data) for user_id, (status, data) in zip(user_ids, results) if status == 201]
        conflicts = [(user_id, data) for user_id, (status, data) in zip(user_ids, results) if status == 409]
        self.assertEqual(len(success), 1)
        self.assertEqual(len(conflicts), 49)
        with closing(connect()) as connection:
            inventory = connection.execute(
                "SELECT available_quantity, locked_quantity FROM store_gift_inventory WHERE gift_id=? AND store_id=1",
                (gift["id"],),
            ).fetchone()
            pickup_count = connection.execute(
                "SELECT COUNT(*) FROM pickup_requests WHERE gift_id=? AND status IN ('WAIT_CONTACT','WAIT_ARRIVAL')",
                (gift["id"],),
            ).fetchone()[0]
        self.assertEqual(dict(inventory), {"available_quantity": 0, "locked_quantity": 1})
        self.assertEqual(pickup_count, 1)

    def test_six_wechat_users_bind_only_once_and_reward_after_first_30_seconds(self) -> None:
        self.request("POST", "/api/dev/reset", {})
        connection = connect()
        try:
            user_ids = []
            inviter_code = ""
            for index, name in enumerate("ABCDEF"):
                user_id, bound = find_or_create_wechat_user(connection, f"wechat-test-{name}", inviter_code)
                user_ids.append(user_id)
                self.assertEqual(bound, index > 0)
                inviter_code = connection.execute(
                    "SELECT invite_code FROM users WHERE id=?", (user_id,)
                ).fetchone()[0]
            # A 已经是老用户，即使后来从 F 的分享入口进入，也不能反向绑定。
            existing_a, reverse_bound = find_or_create_wechat_user(connection, "wechat-test-A", inviter_code)
            self.assertEqual(existing_a, user_ids[0])
            self.assertFalse(reverse_bound)
            relations = connection.execute(
                "SELECT inviter_user_id, invitee_user_id FROM invitations ORDER BY id"
            ).fetchall()
            self.assertEqual(
                [(row[0], row[1]) for row in relations],
                list(zip(user_ids, user_ids[1:])),
            )
            connection.commit()
        finally:
            connection.close()

        # B 累计满首个 30 秒后只给 A 和 B 各发一次邀请积分。
        for tick in range(1, 7):
            status, _ = self.request(
                "POST", "/api/dev/watch-step",
                {"userId": user_ids[1], "videoId": 1, "requestId": f"six-users-{tick}"},
            )
            self.assertEqual(status, 200)
        connection = connect()
        try:
            invitation = connection.execute(
                "SELECT status FROM invitations WHERE inviter_user_id=? AND invitee_user_id=?",
                (user_ids[0], user_ids[1]),
            ).fetchone()
            self.assertEqual(invitation["status"], "REWARDED")
            points = [connection.execute("SELECT points FROM users WHERE id=?", (user_id,)).fetchone()[0] for user_id in user_ids[:2]]
            self.assertEqual(points, [50, 11])
        finally:
            connection.close()

    def test_store_map_point_roundtrip_validation_and_address_change(self):
        self.request('POST', '/api/dev/reset', {})
        auth = self.admin_auth()
        point = '113.123456,34.123456'
        status, store = self.request('PATCH', '/api/admin/stores/1', {'mapLocation': point}, auth)
        self.assertEqual(status, 200)
        self.assertEqual(store['map_location'], '113.12345600,34.12345600')
        for invalid in ('NaN,34', '113,91', '0,0', '123', 'abc,abc'):
            status, _ = self.request('PATCH', '/api/admin/stores/1', {'mapLocation': invalid}, auth)
            self.assertEqual(status, 400)
        status, _ = self.request('PATCH', '/api/admin/stores/1', {'address': '新地址', 'mapLocation': point}, auth)
        self.assertEqual(status, 400)
        status, store = self.request('PATCH', '/api/admin/stores/1', {'address': '新地址'}, auth)
        self.assertEqual(status, 200)
        self.assertEqual(store['map_location'], '')
        _, login = self.request('POST', '/api/admin/login', {'username':'verifier', 'password':TEST_VERIFIER_PASSWORD})
        status, _ = self.request('PATCH', '/api/admin/stores/1', {'mapLocation': point}, {'Authorization':'Bearer '+login['token']})
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main(verbosity=2)
