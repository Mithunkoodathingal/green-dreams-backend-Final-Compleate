from rest_framework.test import APIClient
from .tests import Base
from .models import Route


class RouteAPITests(Base):
    def payload(self, **changes):
        return {"name": "Cross boundary", "detail": "Coverage description", "status": "Active",
                "agentId": str(self.a1.id), "wardIds": [str(self.w1.id), str(self.w2.id)],
                "panchayathIds": [str(self.p1.id), str(self.p2.id)], **changes}

    def test_manager_creates_and_reloads_route(self):
        client = self.client_for(self.mgr)
        res = client.post('/api/routes/', self.payload(), format='json')
        self.assertEqual(res.status_code, 201)
        saved = client.get('/api/routes/' + res.json()['id'] + '/').json()
        self.assertEqual(saved['detail'], 'Coverage description')
        self.assertEqual(saved['agentId'], str(self.a1.id))
        self.assertEqual(set(saved['wardIds']), {str(self.w1.id), str(self.w2.id)})
        self.assertEqual(set(saved['panchayathIds']), {str(self.p1.id), str(self.p2.id)})

    def test_update_assignment_name_and_coverage_persist(self):
        client = self.client_for(self.mgr)
        url = f'/api/routes/{self.r1.id}/'
        res = client.patch(url, self.payload(agentId=str(self.a2.id)), format='json')
        self.assertEqual(res.status_code, 200)
        saved = client.get('/api/workspace/').json()['masters']['routes']
        route = next(r for r in saved if r['id'] == str(self.r1.id))
        self.assertEqual(route['name'], 'Cross boundary')
        self.assertEqual(route['agentId'], str(self.a2.id))
        self.assertEqual(len(route['wardIds']), 2)

    def test_assignment_can_be_cleared(self):
        res = self.client_for(self.sa).patch(f'/api/routes/{self.r1.id}/', {'agentId': ''}, format='json')
        self.assertEqual(res.status_code, 200)
        self.r1.refresh_from_db()
        self.assertIsNone(self.r1.agent_id)

    def test_coverage_mismatch_rolls_back_update(self):
        res = self.client_for(self.sa).patch(f'/api/routes/{self.r1.id}/', self.payload(panchayathIds=[str(self.p1.id)]), format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('wardIds', res.json())
        self.r1.refresh_from_db()
        self.assertEqual(self.r1.name, 'R1')
        self.assertEqual(list(self.r1.wards.all()), [self.w1])

    def test_ineligible_and_inactive_agents_rejected(self):
        self.a2.is_active = False; self.a2.save()
        for agent in (self.mgr, self.a2):
            res = self.client_for(self.sa).post('/api/routes/', self.payload(agentId=str(agent.id)), format='json')
            self.assertEqual(res.status_code, 400)
            self.assertIn('agentId', res.json())

    def test_malformed_and_inactive_coverage_rejected(self):
        for body in ({'wardIds': 'bad'}, {'wardIds': ['bad']}, {'agentId': 'bad'}, {'status': 'Typo'}, {'wardIds': []}):
            self.assertEqual(self.client_for(self.sa).post('/api/routes/', self.payload(**body), format='json').status_code, 400)
        self.p2.is_active = False; self.p2.save()
        self.assertEqual(self.client_for(self.sa).post('/api/routes/', self.payload(), format='json').status_code, 400)
        self.assertEqual(Route.objects.count(), 2)

    def test_unauthorized_create_and_update_denied(self):
        for client in (APIClient(), self.client_for(self.a1), self.client_for(self.pu)):
            self.assertIn(client.post('/api/routes/', self.payload(), format='json').status_code, (401, 403))
            self.assertIn(client.patch(f'/api/routes/{self.r1.id}/', {'agentId': str(self.a2.id)}, format='json').status_code, (401, 403))

    def test_active_customer_coverage_and_deactivation_guard(self):
        self.assertEqual(self.customer(self.sa, self.w1, self.r1).status_code, 201)
        client = self.client_for(self.mgr)
        url = f'/api/routes/{self.r1.id}/'
        self.assertEqual(client.patch(url, {'wardIds': [str(self.w2.id)]}, format='json').status_code, 400)
        self.assertEqual(client.patch(url, {'status': 'Inactive'}, format='json').status_code, 400)

    def test_duplicate_name_rejected(self):
        self.assertEqual(self.client_for(self.sa).post('/api/routes/', self.payload(name='r1'), format='json').status_code, 400)