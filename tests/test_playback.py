import math
import unittest
from unittest.mock import patch
from test_video_batch_upload import VideoBatchTests
from app import server
from scripts.video_batch_upload import UploadError, Client


class PlaybackTests(VideoBatchTests):
    def setUp(self):
        super().setUp()
        self.patches.append(patch.object(server, 'DEV_ENDPOINTS_ENABLED', True))
        self.patches[-1].start()
        self.user = Client(self.client.base_url)

    # Inherit the isolated backend fixture, not the uploader test cases.
    def test_single_video_has_all_player_context_without_snapshot(self):
        self.client.request('PATCH','/api/admin/configs',{'values':{'watch_speed_enabled':1,'mini_brand_name':'测试品牌'}})
        with patch.object(server, 'snapshot', side_effect=AssertionError('Full snapshot is unnecessary')):
            video = self.user.request('GET','/api/videos/1?userId=2')
        self.assertEqual(video['playerContext'], {'userId':2,'speedEnabled':True,'brandName':'测试品牌'})
        self.assertIn('subtitleCues', video)
        self.assertIn('resume_position_seconds', video)
        self.assertNotIn('gifts', video)

    def test_total_points_and_per_video_progress(self):
        with server.database() as db:
            db.execute("UPDATE videos SET duration_seconds=600,reward_interval_seconds=30,reward_points=1 WHERE id=1")
            for tick in range(1,7): server.apply_watch_tick(db,1,1,tick)
        video=self.user.request('GET','/api/videos/1?userId=1')
        self.assertEqual(video['total_points'],20)
        self.assertEqual(video['user_rewarded_points'],1)
        with server.database() as db: db.execute('UPDATE videos SET reward_interval_seconds=60 WHERE id=1')
        self.assertEqual(self.user.request('GET','/api/videos/1?userId=1')['total_points'],10)

    def test_reward_cap_short_tail_and_replay(self):
        with server.database() as db:
            db.execute('UPDATE videos SET duration_seconds=59,reward_interval_seconds=30,reward_points=2 WHERE id=1')
            for tick in range(1,13): server.apply_watch_tick(db,1,1,tick)
            again=server.apply_watch_tick(db,1,1,12)
            self.assertEqual(again['awardedPoints'],0)
            progress=db.execute('SELECT * FROM watch_progress WHERE video_id=1 AND user_id=1').fetchone()
            self.assertEqual(progress['valid_seconds'],59)
            self.assertEqual(progress['rewarded_units'],1)
            db.execute('UPDATE videos SET duration_seconds=20 WHERE id=2')
            self.assertEqual(server.video_total_points(db.execute('SELECT * FROM videos WHERE id=2').fetchone()),1)

    def test_position_does_not_award_and_separate_users(self):
        session=self.user.request('POST','/api/watch/sessions',{'userId':1,'videoId':1,'positionSeconds':20})
        self.user.request('POST','/api/watch/position',{'userId':1,'sessionToken':session['sessionToken'],'positionSeconds':25})
        video=self.user.request('GET','/api/videos/1?userId=1')
        self.assertEqual(video['resume_position_seconds'],25)
        self.assertEqual(video['user_valid_seconds'],0)
        self.assertEqual(self.user.request('GET','/api/videos/1?userId=2')['resume_position_seconds'],0)
        with self.assertRaises(UploadError):
            self.user.request('POST','/api/watch/position',{'userId':2,'sessionToken':session['sessionToken'],'positionSeconds':25})

    def test_two_speed_real_time_and_seek_recovery(self):
        self.client.request('PATCH','/api/admin/configs',{'values':{'watch_speed_enabled':1}})
        session=self.user.request('POST','/api/watch/sessions',{'userId':1,'videoId':1})['sessionToken']
        with server.database() as db: db.execute('UPDATE watch_sessions SET last_heartbeat_at=? WHERE token=?',(server.time.time()-5,session))
        body={'userId':1,'sessionToken':session,'requestId':'speed-1','positionSeconds':10,'playing':True,'pageVisible':True,'playbackRate':2}
        result=self.user.request('POST','/api/watch/heartbeat',body)
        self.assertEqual(result['acceptedSeconds'],5)

        self.assertEqual(self.user.request('POST','/api/watch/heartbeat',body),result)
        with server.database() as db: db.execute('UPDATE watch_sessions SET last_heartbeat_at=? WHERE token=?',(server.time.time()-5,session))
        with self.assertRaises(UploadError): self.user.request('POST','/api/watch/heartbeat',{**body,'requestId':'seek','positionSeconds':40})
        with server.database() as db: db.execute('UPDATE watch_sessions SET last_heartbeat_at=? WHERE token=?',(server.time.time()-5,session))
        result=self.user.request('POST','/api/watch/heartbeat',{**body,'requestId':'afterseek','positionSeconds':45,'playbackRate':1})
        self.assertEqual(result['acceptedSeconds'],5)

    def test_speed_default_and_daily_limit_persist_across_sessions(self):
        session=self.user.request('POST','/api/watch/sessions',{'userId':1,'videoId':1})
        self.assertFalse(session['speedEnabled'])
        token=session['sessionToken']
        body={'userId':1,'sessionToken':token,'requestId':'daily-last','positionSeconds':5,'playing':True,'pageVisible':True,'playbackRate':1}
        with server.database() as db:
            db.execute('UPDATE watch_sessions SET last_heartbeat_at=? WHERE token=?',(server.time.time()-5,token))
            db.execute('INSERT INTO daily_watch_usage VALUES (?,?,7195)',(1,server.watch_day()))
        with self.assertRaises(UploadError):
            self.user.request('POST','/api/watch/heartbeat',{**body,'playbackRate':2,'positionSeconds':10})
        result=self.user.request('POST','/api/watch/heartbeat',body)
        self.assertTrue(result['dailyLimitReached'])
        self.assertEqual(result['dailyWatchSeconds'],7200)
        self.assertEqual(self.user.request('POST','/api/watch/heartbeat',body),result)
        with self.assertRaises(UploadError):
            self.user.request('POST','/api/watch/sessions',{'userId':1,'videoId':2})
        with patch.object(server,'watch_day',return_value='2099-01-02'):
            self.assertIn('sessionToken',self.user.request('POST','/api/watch/sessions',{'userId':1,'videoId':2}))

    def test_attention_checkpoint_survives_video_switch_and_rejects_replay(self):
        with server.database() as db:
            db.execute("INSERT INTO watch_attention(user_id,seconds) VALUES (1,600)")
        for video_id in (1,2):
            token=self.user.request('POST','/api/watch/sessions',{'userId':1,'videoId':video_id})['sessionToken']
            with server.database() as db:
                db.execute('UPDATE watch_sessions SET last_heartbeat_at=? WHERE token=?',(server.time.time()-5,token))
            with self.assertRaises(UploadError):
                self.user.request('POST','/api/watch/heartbeat',{'userId':1,'sessionToken':token,'requestId':f'attention-{video_id}','positionSeconds':5,'playing':True,'pageVisible':True,'playbackRate':1})
        with server.database() as db:
            challenge=db.execute('SELECT challenge FROM watch_attention WHERE user_id=1').fetchone()[0]
            self.assertTrue(challenge)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM watch_ticks').fetchone()[0],0)
        with self.assertRaises(UploadError):
            self.user.request('POST','/api/watch/attention/confirm',{'userId':2,'challenge':challenge})
        self.user.request('POST','/api/watch/attention/confirm',{'userId':1,'challenge':challenge})
        with self.assertRaises(UploadError):
            self.user.request('POST','/api/watch/attention/confirm',{'userId':1,'challenge':challenge})
        with server.database() as db:
            self.assertEqual(db.execute('SELECT seconds FROM watch_attention WHERE user_id=1').fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM watch_sessions WHERE user_id=1 AND status='ACTIVE'").fetchone()[0],0)

    def test_completed_first_pass_cannot_earn_on_new_ticks_or_rule_change(self):
        with server.database() as db:
            db.execute('UPDATE videos SET duration_seconds=60 WHERE id=1')
            for tick in range(1,7): server.apply_watch_tick(db,1,1,tick)
        token=self.user.request('POST','/api/watch/sessions',{'userId':1,'videoId':1})['sessionToken']
        self.user.request('POST','/api/watch/position',{'userId':1,'sessionToken':token,'positionSeconds':60,'ended':True})
        self.client.request('PATCH','/api/admin/configs',{'values':{'watch_reward_interval_seconds':30,'watch_reward_points':10}})
        with server.database() as db:
            for tick in range(7,13):
                result=server.apply_watch_tick(db,1,1,tick)
                self.assertEqual(result['awardedPoints'],0)
                self.assertEqual(result['acceptedSeconds'],0)

    def test_store_photos_and_editable_rules(self):
        urls=['/media/uploads/store-one.png','https://example.com/store-two.jpg']
        self.client.request('PATCH','/api/admin/stores/1',{'imageUrls':urls})
        self.client.request('PATCH','/api/admin/stores/1',{'businessHours':'09:00-19:00'})
        self.client.request('PATCH','/api/admin/configs',{'values':{'mini_activity_rules':'测试规则\n第二段'}})
        data=server.snapshot(1)
        self.assertEqual(next(s for s in data['stores'] if s['id']==1)['image_urls'],urls)
        self.assertEqual(data['mobileConfig']['activityRules'],'测试规则\n第二段')
        with self.assertRaises(UploadError):
            self.client.request('PATCH','/api/admin/stores/1',{'imageUrls':['javascript:alert(1)']})

    def test_reward_edit_guard_and_subtitle_validation(self):
        with server.database() as db: server.apply_watch_tick(db,1,1,1)
        updated=self.client.request('PATCH','/api/admin/videos/1',{'rewardIntervalSeconds':60})
        self.assertEqual(updated['reward_interval_seconds'],60)
        with server.database() as db:
            self.assertEqual(db.execute('SELECT valid_seconds FROM watch_progress WHERE user_id=1 AND video_id=1').fetchone()[0],5)
        with self.assertRaises(UploadError): self.client.request('PATCH','/api/admin/videos/1',{'durationSeconds':123})
        self.client.request('PATCH','/api/admin/videos/1',{'subtitleCues':[{'start':0,'end':5,'text':'测试字幕'}]})
        self.assertEqual(self.user.request('GET','/api/videos/1?userId=1')['subtitleCues'][0]['text'],'测试字幕')
        with self.assertRaises(UploadError): self.client.request('PATCH','/api/admin/videos/1',{'subtitleCues':[{'start':10,'end':1,'text':'错误'}]})

    def test_global_rules_apply_to_existing_and_new_videos(self):
        self.client.request('PATCH','/api/admin/configs',{'values':{'watch_reward_interval_seconds':60,'watch_reward_points':2}})
        result=self.client.request('POST','/api/admin/videos',{'title':'新视频','summary':'测试','category':'知识','mediaUrl':'/media/uploads/test.mp4','durationSeconds':600})
        self.assertEqual(result['reward_interval_seconds'],60)
        self.assertEqual(result['reward_points'],2)
        old=self.user.request('GET','/api/videos/1?userId=1')
        self.assertEqual(old['reward_interval_seconds'],60)
        items=self.client.request('GET','/api/admin/videos')
        self.assertEqual(next(v for v in items['items'] if v['id']==result['id'])['total_points'],20)

    def test_global_switch_preserves_awards_and_uncredited_seconds(self):
        with server.database() as db:
            db.execute('UPDATE videos SET duration_seconds=600 WHERE id=1')
            for tick in range(1,8): server.apply_watch_tick(db,1,1,tick)
        self.client.request('PATCH','/api/admin/configs',{'values':{'watch_reward_interval_seconds':60,'watch_reward_points':2}})
        video=self.user.request('GET','/api/videos/1?userId=1')
        self.assertEqual(video['user_rewarded_points'],1)
        self.assertEqual(video['rewardProgress']['cycleSeconds'],5)
        self.assertEqual(video['total_points'],19)
        with server.database() as db:
            for tick in range(8,19): result=server.apply_watch_tick(db,1,1,tick)
            self.assertEqual(result['awardedPoints'],2)
            self.assertEqual(result['rewardProgress']['earnedPoints'],3)
            self.assertEqual(server.apply_watch_tick(db,1,1,18)['awardedPoints'],0)
        repeated=self.client.request('PATCH','/api/admin/configs',{'values':{'watch_reward_interval_seconds':60,'watch_reward_points':2}})
        self.assertEqual(repeated['rewardVideosUpdated'],0)
        self.client.request('PATCH','/api/admin/configs',{'values':{'watch_reward_interval_seconds':30,'watch_reward_points':3}})
        with server.database() as db:
            for tick in range(19,25): result=server.apply_watch_tick(db,1,1,tick)
            self.assertEqual(result['awardedPoints'],3)
            self.assertEqual(result['rewardProgress']['earnedPoints'],6)
            for tick in range(25,121): result=server.apply_watch_tick(db,1,1,tick)
            self.assertEqual(result['rewardProgress']['earnedPoints'],result['rewardProgress']['totalPoints'])
            self.assertTrue(result['rewardProgress']['complete'])
            ledger=db.execute("SELECT SUM(amount) FROM point_transactions WHERE user_id=1 AND transaction_type='VIDEO_REWARD'").fetchone()[0]
            self.assertEqual(ledger,result['rewardProgress']['earnedPoints'])

    def test_global_rule_and_heartbeat_transactions_do_not_lose_awards(self):
        from concurrent.futures import ThreadPoolExecutor
        with server.database() as db:
            db.execute('UPDATE videos SET duration_seconds=600 WHERE id=1')
            for tick in range(1,6): server.apply_watch_tick(db,1,1,tick)
        def change():
            return self.client.request('PATCH','/api/admin/configs',{'values':{'watch_reward_interval_seconds':60,'watch_reward_points':2}})
        def watch():
            with server.database() as db:
                db.execute('BEGIN IMMEDIATE')
                return server.apply_watch_tick(db,1,1,6)
        with ThreadPoolExecutor(max_workers=2) as pool:
            changes, heartbeat=pool.submit(change),pool.submit(watch)
            changes.result(); heartbeat.result()
        with server.database() as db:
            for tick in range(7,121): result=server.apply_watch_tick(db,1,1,tick)
            ledger=db.execute("SELECT SUM(amount) FROM point_transactions WHERE user_id=1 AND transaction_type='VIDEO_REWARD'").fetchone()[0]
            self.assertEqual(ledger,result['rewardProgress']['earnedPoints'])
            self.assertEqual(ledger,result['rewardProgress']['totalPoints'])

    def test_lower_cycle_carries_pending_time_without_rewriting_ledger(self):
        self.client.request('PATCH','/api/admin/configs',{'values':{'watch_reward_interval_seconds':60,'watch_reward_points':2}})
        with server.database() as db:
            db.execute('UPDATE videos SET duration_seconds=120 WHERE id=1')
            for tick in range(1,12): server.apply_watch_tick(db,1,1,tick)
        self.client.request('PATCH','/api/admin/configs',{'values':{'watch_reward_interval_seconds':30,'watch_reward_points':1}})
        video=self.user.request('GET','/api/videos/1?userId=1')
        self.assertEqual(video['user_rewarded_points'],0)
        self.assertEqual(video['rewardProgress']['cycleSeconds'],55)
        with server.database() as db:
            result=server.apply_watch_tick(db,1,1,12)
            self.assertEqual(result['awardedPoints'],2)
            self.assertEqual(result['rewardProgress']['cycleSeconds'],0)


# unittest also discovers imported/inherited test methods; keep just this module's five tests.
for _name in tuple(dir(VideoBatchTests)):
    if _name.startswith('test_'): setattr(PlaybackTests,_name,None)
del VideoBatchTests
