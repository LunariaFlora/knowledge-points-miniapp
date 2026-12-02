import json
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import test_video_batch_upload as fixture
from app import server


class PickupBatchTests(unittest.TestCase):
    setUp = fixture.VideoBatchTests.setUp
    tearDown = fixture.VideoBatchTests.tearDown

    def create(self, store=1):
        with patch.object(server, 'DEV_ENDPOINTS_ENABLED', True):
            payload={'userId':1,'giftId':1,'storeId':store,'contactName':'隔离测试','contactMobile':'13800000000','privacyConsent':True,'requestId':secrets.token_hex(12)}
            with urlopen(Request(self.client.base_url+'/api/pickups',json.dumps(payload).encode(),{'Content-Type':'application/json'})) as response:
                return json.load(response)

    def account(self):
        with server.database() as db:
            return (tuple(db.execute('SELECT points,coins FROM users WHERE id=1').fetchone()),tuple(db.execute('SELECT available_quantity,locked_quantity,redeemed_quantity FROM store_gift_inventory WHERE gift_id=1 AND store_id=1').fetchone()))

    def batch(self, ids, action, key=None):
        return self.client.request('POST','/api/admin/pickups/batch',{'ids':ids,'action':action,'requestId':key or secrets.token_hex(12)})

    def test_approve_delete_refunds_once_and_preserves_audit(self):
        with server.database() as db:
            db.execute('UPDATE users SET coins=10,points=10000 WHERE id=1')
            db.execute('UPDATE gifts SET coins_cost=2 WHERE id=1')
        initial=self.account();a=self.create();b=self.create()
        result=self.batch([a['id'],b['id']],'approve')
        self.assertEqual(len(result['updatedIds']),2)
        request_id=secrets.token_hex(12)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _: self.batch([a['id'],b['id']],'delete',request_id),range(2)))
        self.assertEqual(results[0],results[1]);self.assertEqual(self.account(),initial)
        self.assertFalse(self.client.request('GET','/api/admin/pickups')['items'])
        with server.database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM pickup_requests WHERE deleted_at IS NOT NULL').fetchone()[0],2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM point_transactions WHERE transaction_type='PICKUP_REFUND'").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM coin_transactions WHERE transaction_type='PICKUP_REFUND'").fetchone()[0],2)
            self.assertGreaterEqual(db.execute('SELECT COUNT(*) FROM pickup_status_logs').fetchone()[0],6)

    def test_delete_completed_does_not_refund_or_restore_redeemed_stock(self):
        item=self.create()
        self.client.request('POST',f"/api/staff/pickups/{item['id']}/verify",{'voucherCode':item['voucherCode'],'requestId':secrets.token_hex(12)})
        before=self.account()
        self.batch([item['id']],'delete');self.assertEqual(self.account(),before)

    def test_reject_skips_already_processed_and_bad_batch_changes_nothing(self):
        item=self.create();before=self.account()
        with self.assertRaises(Exception): self.batch([item['id'],999999],'reject')
        self.assertEqual(self.account(),before)
        self.batch([item['id']],'reject');after=self.account()
        self.assertEqual(self.batch([item['id']],'reject')['skippedIds'],[item['id']])
        self.assertEqual(self.account(),after)

    def test_verifier_scope_is_checked_for_entire_batch_and_cannot_delete(self):
        item=self.create()
        password=secrets.token_urlsafe(18);salt=secrets.token_hex(16)
        with server.database() as db:
            store_id=db.execute("INSERT INTO stores(name,address,contact_phone,business_hours) VALUES('异地门店','测试地址','13800000000','09:00-18:00')").lastrowid
            db.execute("INSERT INTO staff_users(username,password_salt,password_hash,display_name,role,store_id) VALUES(?,?,?,'隔离核销员','STORE_VERIFIER',?)",('batch-verifier',salt,server.password_hash(password,salt),store_id))
        # A separate authenticated client avoids changing the fixture admin session.
        with urlopen(Request(self.client.base_url+'/api/admin/login',json.dumps({'username':'batch-verifier','password':password}).encode(),{'Content-Type':'application/json'})) as response:
            token=json.load(response)['token']
        before=self.account()
        for action in ['approve','reject','delete']:
            payload={'ids':[item['id']],'action':action,'requestId':secrets.token_hex(12)}
            with self.assertRaises(HTTPError) as failure:
                urlopen(Request(self.client.base_url+'/api/admin/pickups/batch',json.dumps(payload).encode(),{'Content-Type':'application/json','Authorization':'Bearer '+token}))
            self.assertEqual(failure.exception.code,403)
        self.assertEqual(self.account(),before)
