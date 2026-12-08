import hashlib
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from app import app, create_detector_token
from jwt_utils import create_token


class TestNewSocFeatures(unittest.TestCase):
    def setUp(self):
        self.app = app
        self.client = self.app.test_client()
        self.app.config['TESTING'] = True
        self.user_token = create_token(1, 'demo', 'demo@example.com', role='user')
        self.detector_token = create_detector_token(1, 'demo@example.com')

    def test_agent_ps1_uses_concurrent_queue_and_localhost(self):
        res = self.client.get(f'/api/agent.ps1?token={self.detector_token}&server=http://127.0.0.1:5000')
        self.assertEqual(res.status_code, 200)
        body = res.data.decode('utf-8')
        self.assertIn('ConcurrentQueue', body)
        self.assertIn('http://127.0.0.1:5000', body)
        self.assertNotIn('Zero-Disk-Footprint', body)

    def test_action_otp_request_and_verify(self):
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = {
            'id': 1,
            'identifier': 'demo@example.com',
            'otp_hash': hashlib.sha256(b'246810').hexdigest(),
            'psk_hash': hashlib.sha256(b'learn_hub').hexdigest(),
            'attempts': 0,
            'expires_at': datetime.now(timezone.utc) + timedelta(minutes=5),
        }
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch('app.pool.get_connection', return_value=mock_conn):
            with patch('app.send_email_with_delivery_info', return_value=(True, True)):
                r1 = self.client.post(
                    '/api/otp/action/request',
                    headers={'Authorization': f'Bearer {self.user_token}'},
                    json={'action_type': 'learn_hub'},
                )
                self.assertEqual(r1.status_code, 200)
                self.assertTrue(r1.get_json().get('pending'))

            r2 = self.client.post(
                '/api/otp/action/verify',
                headers={'Authorization': f'Bearer {self.user_token}'},
                json={'action_type': 'learn_hub', 'otp': '246810'},
            )
            self.assertEqual(r2.status_code, 200)
            self.assertTrue(r2.get_json().get('verified'))

    def test_encryption_lab_key_generation_and_email(self):
        mock_cursor = MagicMock()
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch('app.pool.get_connection', return_value=mock_conn):
            with patch('app.send_email_with_delivery_info', return_value=(True, True)) as mock_mail:
                res = self.client.post(
                    '/api/encryption-lab/generate-key',
                    headers={'Authorization': f'Bearer {self.user_token}'},
                    json={'file_count': 7},
                )
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertTrue(data.get('emailed'))
                self.assertNotIn('dev_key', data)
                mock_mail.assert_called_once()


if __name__ == '__main__':
    unittest.main()
