#!/usr/bin/env python3
"""Real Agent/Server: scoped integration tokens, shared RAM cache and durable cursors."""
import json
import sqlite3
import secrets
import time
import unittest
from sdk_web import WebTests


class IntegrationTests(WebTests):
    def credential(self, admin=None, stations='BASE_A'):
        admin = admin or self.login()
        code, data, _ = self.web('/api/v1/integration-credentials',
                                {'name':'home-assistant', 'stations':stations}, admin)
        self.assertEqual(code, 200, data)
        return admin, data

    def test_credentials_are_scoped_revocable_and_not_sessions(self):
        admin, credential = self.credential()
        token = credential['token']
        code, directory, _ = self.web('/api/v1/integration', token=token)
        self.assertEqual(code, 200, directory)
        self.assertEqual([d['id'] for d in directory['devices']], ['BASE_A'])
        instance = directory['instance']
        self.assertEqual(self.web('/api/v1/integration/BASE_B/state', token=token)[0], 403)
        self.assertEqual(self.web('/api/v1/integration', token=admin)[0], 401)
        self.assertEqual(self.web('/api/v1/session', token=token)[0], 401)
        self.assertEqual(self.web('/api/v1/integration/BASE_A/state', {}, token)[0], 405)
        self.assertEqual(self.web('/api/v1/integration', token=token, headers={'Origin':'http://localhost'})[0], 403)
        listing = self.web('/api/v1/integration-credentials', token=admin)[1]
        self.assertNotIn(token, json.dumps(listing))
        self.assertNotIn(token.encode(), (self.root/'server/web.sqlite3').read_bytes())
        self.stop_proc(self.server); self.server = self.start_server(); self.online()
        self.assertEqual(self.web('/api/v1/integration', token=token)[1]['instance'], instance)
        self.assertEqual(self.web('/api/v1/integration-credentials/revoke', {'id':credential['id']}, admin)[0], 200)
        self.assertEqual(self.web('/api/v1/integration', token=token)[0], 401)

    def test_native_permissions_guarded_settings_and_media_auth(self):
        admin, read = self.credential()
        self.connect_camera()
        def credential(permissions):
            code,data,_=self.web('/api/v1/integration-credentials',{'name':'native','stations':'BASE_A','permissions':permissions},admin)
            self.assertEqual(code,200,data)
            return data['token']
        control=credential(5);media=credential(3)
        def submit(token,name,args,revision=None):
            directory=self.web('/api/v1/integration',token=token)[1]
            base=directory['devices'][0]
            command={'command':name,'args':args,'camera_serial':'SIM-EVENT-0001'}
            if revision is not None:command['expected_revision']=revision
            return self.web('/api/v1/integration/BASE_A/commands',{'boot':base['boot'],'epoch':directory['epoch'],
                'request_key':directory['request_prefix']+secrets.token_hex(8),'command':command},token)
        def result(token,task):
            return self.wait(lambda:(r:=self.web('/api/v1/integration/BASE_A/tasks/'+task['epoch']+'/'+task['id'],token=token)[1]).get('state')=='completed' and r)
        self.assertEqual(submit(read['token'],'configure',['0','mirror','1'],0)[0],403)
        self.assertEqual(submit(control,'reset',['0'])[0],403)
        self.assertEqual(submit(control,'configure',['0','osd','0'],0)[0],400)
        self.assertEqual(submit(control,'configure',['0','mirror','1'])[0],403)
        code,task,_=submit(control,'settings',['0']);self.assertEqual(code,200,task)
        settings=json.loads(result(control,task)['result']);revision=settings['desired']['revision']
        code,task,_=submit(control,'configure',['0','mirror','1'],revision);self.assertEqual(code,200,task)
        response=json.loads(result(control,task)['result']);self.assertTrue(response['ok'],response)
        code,task,_=submit(control,'configure',['0','mirror','0'],revision);self.assertEqual(code,200,task)
        self.assertFalse(json.loads(result(control,task)['result'])['ok'])
        camera='/api/v1/integration/BASE_A/cameras/0/SIM-EVENT-0001/'
        self.assertEqual(self.web(camera+'snapshot',token=read['token'])[0],403)
        self.assertEqual(self.web(camera+'snapshot',token=control)[0],403)
        self.assertEqual(self.web(camera+'snapshot',token=media)[0],404)
        self.assertEqual(self.web('/api/v1/session',token=media)[0],401)
        self.assertEqual(self.web('/api/v1/integration/BASE_B/cameras/0/SIM-EVENT-0001/live',token=media)[0],403)

    def test_cache_refresh_is_coalesced_and_reboot_invalidates_snapshot(self):
        _, credential = self.credential()
        token = credential['token']
        state = lambda:self.web('/api/v1/integration/BASE_A/state', token=token)[1]
        for _ in range(12):
            self.assertTrue(state()['ok'])
        snapshot = self.wait(lambda:(s:=state())['status_json'] is not None and s)
        self.assertFalse(snapshot['stale'])
        self.assertLess(snapshot['cache_age_ms'], 5000)
        with sqlite3.connect(self.root/'server/tasks.sqlite3') as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tasks WHERE command='status'").fetchone()[0], 1)
        self.proxy.drop_all = True
        self.crash_station(); self.station = self.start_station()
        self.proxy.drop_all = False; self.online()
        s = state()
        # The old boot's cache is never returned as current; the refreshed result
        # may already have arrived by this request.
        self.assertTrue(s['status_json'] is None or s['cache_age_ms'] < 5000)

    def test_cursor_order_pruning_gap_and_replay_dedup(self):
        _, credential = self.credential()
        token = credential['token']
        self.connect_camera(); self.drain_events()
        baseline = self.web('/api/v1/integration/BASE_A/state', token=token)[1]['cursor']
        feed = lambda cursor:self.web('/api/v1/integration/BASE_A/events/'+cursor, token=token)[1]
        for _ in range(3):
            self.report(1, 5)
        page = self.wait(lambda:len((p:=feed(baseline))['events']) >= 3 and p)
        self.assertFalse(page['gap'])
        ids = [r['id'] for r in page['events']]
        self.assertEqual(ids, sorted(set(ids)))
        self.assertEqual(feed(page['cursor'])['events'], [])
        self.proxy.replay_responses(); self.drain_events()
        self.assertEqual([e['id'] for e in feed(baseline)['events']], ids)
        self.stop_proc(self.server)
        self.event_history_limit = 16
        self.server = self.start_server(); self.online()
        for _ in range(20):
            self.report(1, 1)
        gap = self.wait(lambda:(p:=feed(baseline))['gap'] and p)
        self.assertEqual(gap['events'], [])
        self.assertEqual(gap['cursor'], gap['tip'])
        self.assertFalse(feed(gap['cursor'])['gap'])


if __name__ == '__main__':
    suite = unittest.TestSuite(IntegrationTests(n) for n in sorted(IntegrationTests.__dict__) if n.startswith('test_'))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
