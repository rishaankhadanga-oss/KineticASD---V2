import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

import main

VALID = {
    'setting': 'Home', 'discipline': 'Caregiver', 'antecedent': 'Sample transition',
    'behavior': 'Asked for help', 'consequence': 'Support offered',
    'context_notes': 'Synthetic test', 'created_by': 'Test user',
}


class KineticASDTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_path = main.DB_PATH
        main.DB_PATH = Path(self.tmp.name) / 'test.db'
        main.initialize_database()
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        main.DB_PATH = self.old_path
        self.tmp.cleanup()

    def post(self, **overrides):
        return self.client.post('/api/observations', json={**VALID, **overrides})

    # --- basics -----------------------------------------------------------
    def test_home_serves_index_html(self):
        r = self.client.get('/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('text/html', r.headers['content-type'])
        self.assertIn('KineticASD', r.text)

    def test_health(self):
        r = self.client.get('/api/health')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['status'], 'ok')

    def test_seed_data_is_demo(self):
        data = self.client.get('/api/observations').json()
        self.assertGreaterEqual(len(data), 6)
        self.assertTrue(all(x['is_demo'] == 1 for x in data))

    def test_create_and_persist_observation(self):
        r = self.post()
        self.assertEqual(r.status_code, 201)
        oid = r.json()['id']
        self.assertTrue(any(x['id'] == oid for x in self.client.get('/api/observations').json()))

    def test_summary_shape(self):
        s = self.client.get('/api/summary').json()
        for key in ('total_observations', 'by_setting', 'by_discipline', 'by_day'):
            self.assertIn(key, s)

    def test_filter(self):
        data = self.client.get('/api/observations', params={'setting': 'School'}).json()
        self.assertTrue(data)
        self.assertTrue(all(x['setting'] == 'School' for x in data))

    # --- validation -------------------------------------------------------
    def test_whitespace_only_fields_rejected(self):
        self.assertEqual(self.post(behavior='   ').status_code, 422)

    def test_text_is_trimmed(self):
        self.assertEqual(self.post(behavior='  padded  ').json()['behavior'], 'padded')

    def test_invalid_observed_at_rejected(self):
        self.assertEqual(self.post(observed_at='not a date').status_code, 422)

    def test_observed_at_normalized_to_utc(self):
        r = self.post(observed_at='2026-11-01T23:30:00-05:00')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()['observed_at'], '2026-11-02T04:30:00+00:00')

    # --- search -----------------------------------------------------------
    def test_search_finds_text(self):
        data = self.client.get('/api/observations', params={'search': 'visual schedule'}).json()
        self.assertTrue(data)

    def test_search_wildcards_are_literal(self):
        self.post(behavior='Completed 50% of the task')
        self.assertEqual(len(self.client.get('/api/observations', params={'search': '50%'}).json()), 1)
        # A bare '%' or '_' must not match everything.
        self.assertEqual(len(self.client.get('/api/observations', params={'search': '%'}).json()), 1)
        self.assertEqual(len(self.client.get('/api/observations', params={'search': '_'}).json()), 0)

    # --- audit ------------------------------------------------------------
    def test_create_writes_audit_event(self):
        oid = self.post().json()['id']
        events = self.client.get('/api/audit').json()
        self.assertTrue(any(e['action'] == 'observation_created' and str(oid) in e['detail'] for e in events))

    def test_restart_does_not_duplicate_init_audit_event(self):
        main.initialize_database()
        main.initialize_database()
        events = self.client.get('/api/audit', params={'limit': 100}).json()
        self.assertEqual(sum(e['action'] == 'database_initialized' for e in events), 1)

    # --- therapist applications ------------------------------------------
    def test_decision_is_simulation_and_persists(self):
        r = self.client.post('/api/therapist-applications/DEMO-001/decision', params={'decision': 'approve'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['simulation_only'])
        apps = {a['id']: a for a in self.client.get('/api/therapist-applications').json()}
        self.assertEqual(apps['DEMO-001']['status'], 'Approved (simulation)')

        self.client.post('/api/therapist-applications/DEMO-001/decision', params={'decision': 'reject'})
        apps = {a['id']: a for a in self.client.get('/api/therapist-applications').json()}
        self.assertEqual(apps['DEMO-001']['status'], 'Rejected (simulation)')

    def test_unknown_application_404(self):
        r = self.client.post('/api/therapist-applications/NOPE/decision', params={'decision': 'approve'})
        self.assertEqual(r.status_code, 404)

    def test_bad_decision_rejected(self):
        r = self.client.post('/api/therapist-applications/DEMO-001/decision', params={'decision': 'maybe'})
        self.assertEqual(r.status_code, 422)


if __name__ == '__main__':
    unittest.main()
