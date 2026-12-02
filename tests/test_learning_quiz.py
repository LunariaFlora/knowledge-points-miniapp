"""Real HTTP and isolated ledger tests for the opt-in learning release."""
import json
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import test_video_batch_upload as fixture
from app import server, quiz


QUESTION = {'id':'q1','type':'single','prompt':'选择正确答案','options':[{'id':'a','text':'甲'},{'id':'b','text':'乙'}],'answers':['a']}


class LearningQuizTests(unittest.TestCase):
    setUp = fixture.VideoBatchTests.setUp
    tearDown = fixture.VideoBatchTests.tearDown

    def activate(self):
        with server.database() as db:
            db.execute('BEGIN IMMEDIATE')
            server.activate_learning_rules(db)
            db.execute('UPDATE videos SET duration_seconds=480,reward_interval_seconds=60,reward_points=1 WHERE id=1')

    def user_request(self, method='GET', body=None, user_id=1):
        url = self.client.base_url + f'/api/videos/1/quiz?userId={user_id}'
        body = {**(body or {}), 'userId':user_id} if method == 'POST' else None
        request = Request(url, data=json.dumps(body).encode() if body is not None else None, method=method, headers={'Content-Type':'application/json'})
        with patch.object(server, 'DEV_ENDPOINTS_ENABLED', True):
            try:
                with urlopen(request) as response: return response.status, json.load(response)
            except HTTPError as error: return error.code, json.load(error)

    def configure(self, questions=None, revision=0):
        return self.client.request('PUT','/api/admin/videos/1/quiz', {'revision':revision,'unlockPercent':80,'questions':questions if questions is not None else [QUESTION]})

    def watch(self, count):
        with server.database() as db:
            for tick in range(1,count+1): server.apply_watch_tick(db,1,1,tick)

    def test_subminute_reward_boundaries_and_custom_points(self):
        for duration, expected in [(1,1),(29,1),(59,1),(60,1),(61,1),(119,1),(120,2)]:
            with self.subTest(duration=duration):
                video = dict(duration_seconds=duration, reward_interval_seconds=60, reward_points=1, reward_revision=1)
                self.assertEqual(server.video_total_points(video), expected)
                progress = dict(valid_seconds=duration, reward_base_seconds=0, reward_base_points=0, rewarded_units=0)
                self.assertEqual(server.reward_progress(video, progress)['pendingPoints'], expected)
                if duration < 60:
                    progress['valid_seconds'] = duration-1
                    self.assertEqual(server.reward_progress(video, progress)['pendingPoints'], 0)
                    video['reward_points'] = 3
                    self.assertEqual(server.video_total_points(video), 3)
        video.update(duration_seconds=50, reward_interval_seconds=30, reward_points=2)
        self.assertEqual(server.video_reward_interval(video),30)
        self.assertEqual(server.video_total_points(video),2)

    def test_short_video_late_quiz_and_replay_award_once(self):
        self.activate()
        with server.database() as db:
            db.execute('UPDATE videos SET duration_seconds=20 WHERE id=1')
        self.watch(4)
        self.assertEqual(self.user_request()[1]['rewardProgress']['pendingPoints'],1)
        self.assertEqual(self.user_request('POST', {'revision':0,'requestId':'missing','answers':{}})[0],409)
        with server.database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM point_transactions WHERE transaction_type='VIDEO_REWARD'").fetchone()[0],0)
        self.configure()
        self.assertFalse(self.user_request('POST', {'revision':1,'requestId':'wrong','answers':{'q1':['b']}})[1]['correct'])
        result=self.user_request('POST', {'revision':1,'requestId':'correct','answers':{'q1':['a']}})[1]
        self.assertEqual(result['awardedPoints'],1)
        self.watch(4)
        self.assertEqual(self.user_request('POST', {'revision':1,'requestId':'again','answers':{'q1':['a']}})[1]['awardedPoints'],0)

    def test_short_video_pass_before_completion_waits_for_valid_time(self):
        self.activate(); self.configure()
        with server.database() as db:
            db.execute('UPDATE videos SET duration_seconds=25 WHERE id=1')
        self.watch(4)
        result=self.user_request('POST', {'revision':1,'requestId':'early','answers':{'q1':['a']}})[1]
        self.assertTrue(result['correct'])
        self.assertEqual(result['awardedPoints'],0)
        self.watch(5)
        self.assertEqual(self.user_request()[1]['rewardProgress']['earnedPoints'],1)

    def test_edit_short_reward_preserves_paid_and_pending_progress(self):
        self.activate(); self.configure()
        with server.database() as db:
            db.execute('UPDATE videos SET duration_seconds=20 WHERE id=1')
        self.watch(4)
        self.client.request('PATCH','/api/admin/videos/1',{'rewardPoints':3})
        self.assertEqual(self.user_request()[1]['rewardProgress']['pendingPoints'],3)
        self.assertEqual(self.user_request('POST', {'revision':1,'requestId':'claim','answers':{'q1':['a']}})[1]['awardedPoints'],3)
        updated=self.client.request('PATCH','/api/admin/videos/1',{'rewardPoints':5})
        state=self.user_request()[1]['rewardProgress']
        self.assertEqual(state['earnedPoints'],3)
        self.assertEqual(state['pendingPoints'],0)
        self.assertEqual(state['totalPoints'],3)
        self.assertEqual(self.user_request(user_id=2)[1]['rewardProgress']['totalPoints'],5)
        unchanged=self.client.request('PATCH','/api/admin/videos/1',{'rewardPoints':5})
        self.assertEqual(updated['reward_revision'],unchanged['reward_revision'])
        with self.assertRaises(fixture.batch.UploadError):
            self.client.request('PATCH','/api/admin/videos/1',{'durationSeconds':21})
        with server.database() as db:
            server.synchronize_reward_rules(db,60,2)
            progress=db.execute('SELECT * FROM watch_progress WHERE user_id=1 AND video_id=1').fetchone()
            self.assertEqual(progress['reward_base_seconds'],20)
            self.assertEqual(progress['reward_base_points'],3)
        self.assertEqual(self.user_request('POST', {'revision':1,'requestId':'after-edit','answers':{'q1':['a']}})[1]['awardedPoints'],0)

    def test_pending_unlock_late_questions_wrong_correct_and_replay(self):
        self.activate()
        self.watch(76)
        status, state = self.user_request()
        self.assertEqual(status,200)
        self.assertEqual(state['rewardProgress']['pendingPoints'],6)
        self.assertFalse(state['unlocked'])
        self.configure()
        status, _ = self.user_request('POST', {'revision':1,'requestId':'locked','answers':{'q1':['a']}})
        self.assertEqual(status,409)
        self.watch(77)
        state = self.user_request()[1]
        self.assertTrue(state['unlocked'])
        self.assertNotIn('answers', json.dumps(state['questions']))
        status, wrong = self.user_request('POST', {'revision':1,'requestId':'wrong','answers':{'q1':['b']}})
        self.assertEqual(status,200)
        self.assertFalse(wrong['correct'])
        request={'revision':1,'requestId':'correct','answers':{'q1':['a']}}
        status, correct = self.user_request('POST', request)
        self.assertEqual(status,200)
        self.assertEqual(correct['awardedPoints'],6)
        self.assertEqual(self.user_request('POST', request)[1],correct)
        self.watch(96)
        with server.database() as db:
            self.assertEqual(db.execute("SELECT SUM(amount) FROM point_transactions WHERE user_id=1 AND transaction_type='VIDEO_REWARD'").fetchone()[0],8)
            self.assertEqual(server.video_quiz_state(db,db.execute('SELECT * FROM videos WHERE id=1').fetchone(),1)['rewardProgress']['pendingPoints'],0)

    def test_closed_video_can_claim_after_late_configuration_without_extra_credit(self):
        self.activate(); self.watch(96)
        with server.database() as db: db.execute('UPDATE watch_progress SET reward_closed=1 WHERE user_id=1 AND video_id=1')
        self.assertEqual(self.user_request('POST', {'revision':0,'requestId':'missing','answers':{}})[0],409)
        self.configure()
        result=self.user_request('POST',{'revision':1,'requestId':'late','answers':{'q1':['a']}})[1]
        self.assertEqual(result['awardedPoints'],8)
        self.assertEqual(self.user_request('POST',{'revision':1,'requestId':'again','answers':{'q1':['a']}})[1]['awardedPoints'],0)

    def test_admin_revision_validation_and_private_answers(self):
        self.configure()
        with self.assertRaises(fixture.batch.UploadError): self.configure(revision=0)
        self.assertEqual(self.client.request('GET','/api/admin/videos/1/quiz')['revision'],1)
        with self.assertRaises(fixture.batch.UploadError): self.configure([dict(QUESTION,answers=['missing'])],revision=1)
        request=Request(self.client.base_url+'/api/admin/videos/1/quiz')
        with self.assertRaises(HTTPError) as caught: urlopen(request)
        self.assertEqual(caught.exception.code,401)

    def test_profile_and_five_qualified_invites_preserve_history(self):
        self.activate()
        with server.database() as db:
            baseline=dict(db.execute('SELECT * FROM users WHERE id=1').fetchone())
            old_max=server.config_int(db,'learning_v2_existing_user_id',0)
            server.reward_completed_profile(db,1)
            self.assertFalse(db.execute("SELECT 1 FROM point_transactions WHERE business_key='profile:1:complete'").fetchone())
            for index in range(5):
                uid=db.execute("INSERT INTO users(name,avatar_url,mobile,invite_code) VALUES ('新人','https://example.com/avatar','13800000000',?)",(secrets.token_hex(4).upper(),)).lastrowid
                db.execute('INSERT INTO invitations(inviter_user_id,invitee_user_id) VALUES (1,?)',(uid,))
                server.reward_completed_profile(db,uid);server.reward_completed_profile(db,uid)
                self.assertEqual(server.eligible_learning_points(db,uid),30)
                server.add_points(db,uid,100,'ADMIN_ADJUST',f'admin:{uid}','测试')
                self.assertIsNone(server.maybe_reward_invitation(db,uid))
                server.add_points(db,uid,39,'VIDEO_REWARD',f'video:{uid}:39','测试')
                self.assertIsNone(server.maybe_reward_invitation(db,uid))
                server.add_points(db,uid,-100,'PICKUP_DEBIT',f'spend:{uid}','测试')
                server.add_points(db,uid,1,'VIDEO_REWARD',f'video:{uid}:40','测试')
                self.assertIsNotNone(server.maybe_reward_invitation(db,uid))
                self.assertIsNone(server.maybe_reward_invitation(db,uid))
            current=db.execute('SELECT * FROM users WHERE id=1').fetchone()
            self.assertEqual(current['coins'],baseline['coins']+5)
            self.assertEqual(current['points'],baseline['points']+350)
            server.activate_learning_rules(db)
            self.assertEqual(server.config_int(db,'learning_v2_existing_user_id',0),old_max)
        server.initialize_database()
        with server.database() as db:
            self.assertEqual(db.execute('SELECT coins FROM users WHERE id=1').fetchone()[0],baseline['coins']+5)

    def test_fill_in_unicode_and_multiple_exact_match(self):
        parsed=quiz.normalize({'unlockPercent':80,'questions':[{'id':'t','type':'text','prompt':'填空','answers':['ABC 氢氧']},dict(QUESTION,id='m',type='multiple',answers=['a','b'])]})
        self.assertTrue(quiz.correct(parsed['questions'],{'t':'ＡＢＣ  氢氧','m':['b','a']}))
        self.assertFalse(quiz.correct(parsed['questions'],{'t':'ABC 氢氧','m':['a']}))
        self.assertFalse(quiz.correct(parsed['questions'],{'t':{'value':'ABC 氢氧'},'m':['a','b']}))

    def test_concurrent_correct_submissions_credit_once(self):
        self.activate(); self.watch(96); self.configure()
        with patch.object(server,'DEV_ENDPOINTS_ENABLED',True):
            def submit(index):
                request=Request(self.client.base_url+'/api/videos/1/quiz',data=json.dumps({'userId':1,'revision':1,'requestId':f'parallel-{index}','answers':{'q1':['a']}}).encode(),headers={'Content-Type':'application/json'})
                with urlopen(request) as response: return json.load(response)
            with ThreadPoolExecutor(max_workers=4) as pool: results=list(pool.map(submit,range(4)))
        self.assertEqual(sum(item['awardedPoints'] for item in results),8)
        with server.database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM quiz_passes').fetchone()[0],1)

    def test_daily_limit_allows_playback_but_no_more_credit(self):
        self.activate()
        with server.database() as db:
            db.execute('INSERT INTO daily_watch_usage(user_id,day,seconds) VALUES (1,?,7200)',(server.watch_day(),))
        def request(path, body):
            with urlopen(Request(self.client.base_url+path,data=json.dumps({'userId':1,**body}).encode(),headers={'Content-Type':'application/json'})) as response: return json.load(response)
        with patch.object(server,'DEV_ENDPOINTS_ENABLED',True):
            session=request('/api/watch/sessions',{'videoId':1,'positionSeconds':0})
            with server.database() as db: db.execute('UPDATE watch_sessions SET last_heartbeat_at=last_heartbeat_at-5 WHERE token=?',(session['sessionToken'],))
            result=request('/api/watch/heartbeat',{'sessionToken':session['sessionToken'],'requestId':'after-limit','positionSeconds':5,'playing':True,'pageVisible':True,'playbackRate':1})
            self.assertTrue(result['dailyLimitReached']);self.assertEqual(result['acceptedSeconds'],0)
            self.assertEqual(result['rewardProgress']['pendingPoints'],0)

    def test_seek_position_alone_never_unlocks_and_other_accounts_stay_locked(self):
        self.activate(); self.configure()
        with server.database() as db:
            db.execute('INSERT INTO watch_progress(user_id,video_id,position_seconds) VALUES (1,1,480)')
        self.assertFalse(self.user_request()[1]['unlocked'])
        self.watch(77)
        self.assertTrue(self.user_request()[1]['unlocked'])
        self.assertEqual(self.user_request('POST',{'revision':1,'requestId':'other','answers':{'q1':['a']}},user_id=2)[0],409)

    def test_final_short_interval_unlocks_hundred_percent(self):
        self.activate(); self.watch(96)
        with server.database() as db:
            db.execute('UPDATE videos SET duration_seconds=483 WHERE id=1')
            db.execute("INSERT INTO video_quizzes(video_id,unlock_percent,questions_json) VALUES (1,100,?)",(json.dumps([QUESTION]),))
        def post(path,body):
            with urlopen(Request(self.client.base_url+path,data=json.dumps({'userId':1,**body}).encode(),headers={'Content-Type':'application/json'})) as response:return json.load(response)
        with patch.object(server,'DEV_ENDPOINTS_ENABLED',True):
            session=post('/api/watch/sessions',{'videoId':1,'positionSeconds':480})
            with server.database() as db:db.execute('UPDATE watch_sessions SET last_heartbeat_at=last_heartbeat_at-3,heartbeat_count=1 WHERE token=?',(session['sessionToken'],))
            result=post('/api/watch/heartbeat',{'sessionToken':session['sessionToken'],'requestId':'tail','positionSeconds':483,'playing':True,'pageVisible':True,'playbackRate':1,'ended':True})
        self.assertEqual(result['acceptedSeconds'],3)
        self.assertTrue(result['quizState']['unlocked'])
        self.assertEqual(result['quizState']['validSeconds'],483)
