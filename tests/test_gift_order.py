import json
import secrets
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import test_video_batch_upload as fixture
from app import server


class GiftOrderTests(unittest.TestCase):
    setUp = fixture.VideoBatchTests.setUp
    tearDown = fixture.VideoBatchTests.tearDown

    def ids(self):
        return [item['id'] for item in self.client.request('GET', '/api/admin/gifts/order')['items']]

    def create(self, name, status='ACTIVE'):
        return self.client.request('POST', '/api/admin/gifts', {
            'name': name, 'description': '排序测试', 'pointsCost': 10,
            'storeId': 1, 'availableQuantity': 5, 'status': status,
        })['id']

    def save(self, ids, previous):
        return self.client.request('PATCH', '/api/admin/gifts/order', {'ids': ids, 'previousIds': previous})

    def test_order_reaches_mobile_and_preserves_inventory_and_price(self):
        second = self.create('第二件')
        hidden = self.create('已下架', 'INACTIVE')
        with server.database() as db:
            db.execute("INSERT INTO stores(id,name,address,contact_phone,business_hours) VALUES(2,'第二门店','测试地址','13800000000','09:00-18:00')")
            db.execute('INSERT OR IGNORE INTO store_gift_inventory(store_id,gift_id,available_quantity) VALUES(2,?,8)', (second,))
            before = [tuple(row) for row in db.execute('SELECT * FROM store_gift_inventory ORDER BY store_id,gift_id')]
            costs = [tuple(row) for row in db.execute('SELECT id,points_cost,coins_cost FROM gifts ORDER BY id')]
        previous = self.ids()
        self.assertEqual(len(previous), len(set(previous)))
        desired = list(reversed(previous))
        self.save(desired, previous)
        self.assertEqual(self.ids(), desired)
        for store in (1, 2):
            mobile = [item['id'] for item in server.snapshot(1, store)['gifts']]
            self.assertEqual(mobile, [value for value in desired if value != hidden])
        with server.database() as db:
            self.assertEqual(before, [tuple(row) for row in db.execute('SELECT * FROM store_gift_inventory ORDER BY store_id,gift_id')])
            self.assertEqual(costs, [tuple(row) for row in db.execute('SELECT id,points_cost,coins_cost FROM gifts ORDER BY id')])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM admin_operation_logs WHERE action='SORT' AND target_type='GIFT'").fetchone()[0], 1)
        appended = self.create('后来新增')
        self.assertEqual(self.ids(), desired + [appended])

    def test_conflict_invalid_input_and_deleted_gifts(self):
        second = self.create('第二件')
        previous = self.ids()
        for bad in (previous + previous, ['1'], [True], None):
            with self.assertRaises(Exception): self.save(bad, previous)
            self.assertEqual(self.ids(), previous)
        desired = list(reversed(previous))
        self.save(desired, previous)
        with self.assertRaises(Exception) as conflict: self.save(previous, previous)
        self.assertIn('409', str(conflict.exception))
        with server.database() as db:
            db.execute("UPDATE gifts SET deleted_at='2026-09-28' WHERE id=?", (second,))
        self.assertNotIn(second, self.ids())
        self.assertNotIn(second, [item['id'] for item in server.snapshot(1, 1)['gifts']])

    def test_requires_admin_on_read_and_write(self):
        password = secrets.token_urlsafe(20); salt = secrets.token_hex(16)
        with server.database() as db:
            db.execute("INSERT INTO staff_users(username,password_salt,password_hash,display_name,role,store_id) VALUES(?,?,?,'测试核销员','STORE_VERIFIER',1)",
                       ('sort-verifier', salt, server.password_hash(password, salt)))
        with urlopen(Request(self.client.base_url + '/api/admin/login', json.dumps({'username':'sort-verifier','password':password}).encode(), {'Content-Type':'application/json'})) as response:
            token = json.load(response)['token']
        for method in ('GET', 'PATCH'):
            for headers, code in (({}, 401), ({'Authorization':'Bearer '+token}, 403)):
                with self.assertRaises(HTTPError) as error:
                    urlopen(Request(self.client.base_url+'/api/admin/gifts/order', data=b'{}' if method=='PATCH' else None, headers={'Content-Type':'application/json', **headers}, method=method))
                self.assertEqual(error.exception.code, code)

    def test_upgrade_keeps_existing_order(self):
        self.create('第二件')
        previous = self.ids()
        with server.database() as db:
            db.execute('ALTER TABLE gifts DROP COLUMN sort_order')
        server.initialize_database()
        self.assertEqual(self.ids(), previous)
        server.initialize_database()
        self.assertEqual(self.ids(), previous)
