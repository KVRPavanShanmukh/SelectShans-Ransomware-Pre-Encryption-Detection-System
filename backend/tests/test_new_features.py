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
            'email': 'demo@example.com',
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
        mock_cursor.fetchone.return_value = {'email': 'demo@example.com'}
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

    def test_shikikan_architecture_health_and_limited_processes(self):
        import jwt as pyjwt
        from app import _agent_folders, _folder_snapshots
        jwt_secret = os.getenv('JWT_SECRET')
        signed_beta = pyjwt.encode({'user_id': 1, 'beta_access': True}, jwt_secret, algorithm='HS256')

        # Send realistic snapshot via /api/detector/ping
        mock_cursor = MagicMock()
        mock_cursor.fetchone.side_effect = [
            # detector_ping user select
            {'agent_enabled': True, 'lockdown_active': False, 'monitored_folder': 'D:\\DemoFolder'},
            # architecture: users query
            {
                'monitored_folder': 'D:\\DemoFolder',
                'folder_snapshot': {
                    'root': 'D:\\DemoFolder',
                    'captured_at': '2026-12-08T15:00:00Z',
                    'items': [
                        {'path': 'finance', 'kind': 'dir', 'size': 0, 'ext': '', 'entropy': None, 'is_canary': False},
                        {'path': 'finance/ledger.xlsx', 'kind': 'file', 'size': 4096, 'ext': '.xlsx', 'entropy': 4.12, 'is_canary': False},
                        {'path': 'payload.locked', 'kind': 'file', 'size': 8192, 'ext': '.locked', 'entropy': 7.89, 'is_canary': False},
                        {'path': '.selectshans_canary_decoy.xlsx', 'kind': 'file', 'size': 49, 'ext': '.xlsx', 'entropy': 3.50, 'is_canary': True},
                    ],
                },
                'agent_enabled': True,
                'lockdown_active': False,
            },
            # architecture: unresolved alerts count
            {'cnt': 1},
            # status: users query
            {
                'monitored_folder': 'D:\\DemoFolder',
                'folder_snapshot': {
                    'root': 'D:\\DemoFolder',
                    'captured_at': '2026-12-08T15:00:00Z',
                    'items': [
                        {'path': 'finance/ledger.xlsx', 'kind': 'file', 'size': 4096, 'ext': '.xlsx', 'entropy': 4.12, 'is_canary': False},
                        {'path': 'payload.locked', 'kind': 'file', 'size': 8192, 'ext': '.locked', 'entropy': 7.89, 'is_canary': False},
                    ],
                },
                'agent_enabled': True,
                'lockdown_active': False,
            },
            # status: unresolved alerts count
            {'cnt': 1},
        ]
        mock_cursor.fetchall.side_effect = [
            # architecture: detector_activities
            [],
            # status: detector_activities
            [
                {'event_type': 'entropy_surge', 'severity': 'CRITICAL', 'score': 90, 'event_count': 1, 'target_file': 'payload.locked', 'details': 'High Shannon entropy'},
                {'event_type': 'canary_tamper', 'severity': 'CRITICAL', 'score': 95, 'event_count': 1, 'target_file': '.selectshans_canary_decoy.xlsx', 'details': 'Canary tampered'},
            ],
            # processes: limited whitelist rows
            [
                {'process_name': 'systemd', 'description': 'System daemon'},
                {'process_name': 'sshd', 'description': 'SSH daemon'},
            ],
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        try:
            with patch('app.pool.get_connection', return_value=mock_conn):
                ping_res = self.client.post('/api/detector/ping', json={
                    'token': self.detector_token,
                    'folder': 'D:\\DemoFolder',
                    'authorize': True,
                    'snapshot': {
                        'root': 'D:\\DemoFolder',
                        'items': [
                            {'path': 'finance', 'kind': 'dir'},
                            {'path': 'finance/ledger.xlsx', 'kind': 'file', 'size': 4096, 'ext': '.xlsx', 'entropy': 4.12, 'is_canary': False},
                            {'path': 'payload.locked', 'kind': 'file', 'size': 8192, 'ext': '.locked', 'entropy': 7.89, 'is_canary': False},
                            {'path': '.selectshans_canary_decoy.xlsx', 'kind': 'file', 'size': 49, 'ext': '.xlsx', 'entropy': 3.50, 'is_canary': True},
                        ],
                    },
                })
                self.assertEqual(ping_res.status_code, 200)
                self.assertEqual(ping_res.get_json().get('snapshot_items'), 4)

                headers = {'Authorization': f'Bearer {self.user_token}', 'X-Beta-Token': signed_beta}

                arch_res = self.client.post('/api/beta/terminal', headers=headers, json={'command': 'architecture'})
                self.assertEqual(arch_res.status_code, 200)
                arch_out = arch_res.get_json()['output']
                self.assertIn('MONITORED FOLDER ARCHITECTURE', arch_out)
                self.assertIn('finance/', arch_out)
                self.assertIn('payload.locked', arch_out)
                self.assertIn('RANSOM-EXT', arch_out)

                health_res = self.client.post('/api/beta/terminal', headers=headers, json={'command': 'status'})
                self.assertEqual(health_res.status_code, 200)
                health_out = health_res.get_json()['output']
                self.assertIn('SYSTEM HEALTH', health_out)
                self.assertIn('ENTROPY COLLECTION', health_out)
                self.assertIn('ANOMALIES FOUND', health_out)
                self.assertIn('ENTROPY SURGE', health_out)
                self.assertIn('CANARY TAMPER', health_out)
                self.assertIn('Safety Score', health_out)

                proc_res = self.client.post('/api/beta/terminal', headers=headers, json={'command': 'processes'})
                self.assertEqual(proc_res.status_code, 200)
                proc_out = proc_res.get_json()['output']
                self.assertIn('Limited Shiki-kan Processes', proc_out)
                self.assertIn('FolderGuard-Agent', proc_out)
        finally:
            _agent_folders.pop(1, None)
            _folder_snapshots.pop(1, None)

    def test_pdf_report_has_multiple_visualizations_and_elaborated_processes(self):
        from app import generate_pdf_report, _agent_folders, _folder_snapshots
        mock_cursor = MagicMock()
        mock_cursor.fetchall.side_effect = [
            # 1. detector_logs grouped
            [{'event_type': 'entropy_surge', 'count': 2, 'last_seen': datetime.now(timezone.utc)}],
            # 2. alerts rows
            [{'id': 9, 'severity': 'CRITICAL', 'process_name': 'locker.exe', 'trigger_reason': 'Canary tripped', 'action_taken': 'Flagged', 'resolved': False, 'timestamp': datetime.now(timezone.utc)}],
            # 3. detector_activities rows
            [
                {'event_type': 'entropy_surge', 'directory': 'D:\\DemoFolder', 'target_file': 'data.locked', 'severity': 'CRITICAL', 'score': 92, 'event_count': 1, 'action_taken': 'Flagged', 'process_name': 'locker.exe', 'details': 'Shannon entropy 7.89', 'created_at': datetime.now(timezone.utc)},
                {'event_type': 'mass_rename', 'directory': 'D:\\DemoFolder', 'target_file': 'notes.locked', 'severity': 'HIGH', 'score': 80, 'event_count': 4, 'action_taken': 'Flagged', 'process_name': 'FolderGuard-Agent', 'details': 'Burst rename', 'created_at': datetime.now(timezone.utc)},
            ],
            # 4. process_whitelist rows
            [
                {'id': 1, 'process_name': 'explorer.exe', 'description': 'Windows Explorer'},
                {'id': 2, 'process_name': 'custom_backup.exe', 'description': 'Nightly archival sync'},
            ],
        ]
        mock_cursor.fetchone.side_effect = [
            {'count': 1},  # unresolved alerts
            {'count': 2},  # whitelist count
            {
                'monitored_folder': 'D:\\DemoFolder',
                'folder_snapshot': {
                    'root': 'D:\\DemoFolder',
                    'captured_at': '2026-12-08T15:20:00Z',
                    'items': [
                        {'path': 'docs', 'kind': 'dir'},
                        {'path': 'docs/report.docx', 'kind': 'file', 'size': 12000, 'ext': '.docx', 'entropy': 4.85, 'is_canary': False},
                        {'path': 'data.locked', 'kind': 'file', 'size': 4096, 'ext': '.locked', 'entropy': 7.89, 'is_canary': False},
                        {'path': '.selectshans_canary_decoy.xlsx', 'kind': 'file', 'size': 49, 'ext': '.xlsx', 'entropy': 3.40, 'is_canary': True},
                    ],
                },
                'agent_enabled': True,
                'lockdown_active': False,
            },
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        _agent_folders.pop(99, None)
        _folder_snapshots.pop(99, None)
        pdf_path = None
        try:
            with patch('app.pool.get_connection', return_value=mock_conn):
                pdf_path = generate_pdf_report(user_id=99, user_email='audit@example.com')
                self.assertTrue(os.path.exists(pdf_path))
                with open(pdf_path, 'rb') as f:
                    pdf_bytes = f.read()
                self.assertTrue(pdf_bytes.startswith(b'%PDF-'))
                # 4 embedded chart PNGs render as >= 4 Image XObjects in the PDF
                image_count = pdf_bytes.count(b'/Subtype /Image')
                self.assertGreaterEqual(image_count, 4)
                self.assertGreater(len(pdf_bytes), 40000)
        finally:
            if pdf_path and os.path.exists(pdf_path):
                os.remove(pdf_path)


if __name__ == '__main__':
    unittest.main()
