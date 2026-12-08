import base64
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import jwt
from werkzeug.security import generate_password_hash

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from app import app, create_detector_token
from jwt_utils import create_token, verify_token
from security_utils import mask_email, mask_dob


class TestSecurityAuditFixes(unittest.TestCase):
    def setUp(self):
        self.app = app
        self.client = self.app.test_client()
        self.app.config['TESTING'] = True
        self.secret = os.getenv('JWT_SECRET')
        self.user_token = create_token(1, 'operator1', role='user')
        self.admin_token = create_token(2, 'soc_admin', role='admin')

    def _mint_action_token(self, user_id, action_type):
        return jwt.encode(
            {
                'token_type': 'action_otp',
                'user_id': user_id,
                'action_type': action_type,
                'iat': datetime.now(timezone.utc),
                'exp': datetime.now(timezone.utc) + timedelta(minutes=15),
            },
            self.secret,
            algorithm='HS256',
        )

    def test_scoped_non_session_jwts_cannot_bypass_session_auth(self):
        reset_tok = jwt.encode(
            {'token_type': 'mandatory_password_reset', 'user_id': 1, 'purpose': 'mandatory_password_reset', 'exp': datetime.now(timezone.utc) + timedelta(minutes=10)},
            self.secret, algorithm='HS256',
        )
        beta_tok = jwt.encode(
            {'token_type': 'beta_access', 'user_id': 1, 'beta_access': True, 'exp': datetime.now(timezone.utc) + timedelta(minutes=10)},
            self.secret, algorithm='HS256',
        )
        action_tok = self._mint_action_token(1, 'active_shield')

        self.assertIsNone(verify_token(reset_tok))
        self.assertIsNone(verify_token(beta_tok))
        self.assertIsNone(verify_token(action_tok))

        for bad_tok in (reset_tok, beta_tok, action_tok):
            res = self.client.get('/api/password/status', headers={'Authorization': f'Bearer {bad_tok}'})
            self.assertEqual(res.status_code, 401)

    def test_agent_ps1_rejects_server_injection_and_masks_email(self):
        dtok = create_detector_token(1, 'alice@example.com')
        bad = self.client.get(f'/api/agent.ps1?token={dtok}&server=http://evil.com";whoami;"')
        self.assertEqual(bad.status_code, 400)

        good = self.client.get(f'/api/agent.ps1?token={dtok}&server=http://127.0.0.1:5000')
        self.assertEqual(good.status_code, 200)
        body = good.data.decode('utf-8')
        self.assertNotIn('alice@example.com', body)
        self.assertIn(mask_email('alice@example.com'), body)

    def test_otp_gated_endpoints_require_server_action_token(self):
        r_shield = self.client.get('/api/shield/status', headers={'Authorization': f'Bearer {self.user_token}'})
        self.assertEqual(r_shield.status_code, 403)

        r_learn = self.client.get('/api/learn/topics', headers={'Authorization': f'Bearer {self.user_token}'})
        self.assertEqual(r_learn.status_code, 403)

        r_alerts = self.client.get('/api/alerts', headers={'Authorization': f'Bearer {self.user_token}'})
        self.assertEqual(r_alerts.status_code, 403)

        # Wrong action_type must also fail
        wrong_act = self._mint_action_token(1, 'learn_hub')
        r_shield_wrong = self.client.get('/api/shield/status', headers={'Authorization': f'Bearer {self.user_token}', 'X-Action-Token': wrong_act})
        self.assertEqual(r_shield_wrong.status_code, 403)

        valid_learn = self._mint_action_token(1, 'learn_hub')
        r_learn_ok = self.client.get('/api/learn/topics', headers={'Authorization': f'Bearer {self.user_token}', 'X-Action-Token': valid_learn})
        self.assertEqual(r_learn_ok.status_code, 200)
        self.assertTrue(r_learn_ok.get_json().get('authorized'))

    def test_analyze_file_requires_authentication(self):
        res = self.client.post('/api/analyze-file', data={})
        self.assertEqual(res.status_code, 401)

    def test_send_email_restricted_to_admin(self):
        res = self.client.post(
            '/api/send-email',
            headers={'Authorization': f'Bearer {self.user_token}'},
            json={'to': 'victim@example.com', 'subject': 'Test', 'body': 'Hello'},
        )
        self.assertEqual(res.status_code, 403)

    def test_beta_terminal_rejects_other_users_beta_token(self):
        other_beta = jwt.encode(
            {'token_type': 'beta_access', 'user_id': 999, 'beta_access': True, 'exp': datetime.now(timezone.utc) + timedelta(minutes=10)},
            self.secret, algorithm='HS256',
        )
        res = self.client.post(
            '/api/beta/terminal',
            headers={'Authorization': f'Bearer {self.user_token}', 'X-Beta-Token': other_beta},
            json={'command': 'help'},
        )
        self.assertEqual(res.status_code, 403)

    def test_detector_ping_authorize_cannot_clear_lockdown(self):
        dtok = create_detector_token(1, 'alice@example.com')
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = {'agent_enabled': False, 'lockdown_active': True, 'monitored_folder': 'D:\\Demo'}
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch('app.pool.get_connection', return_value=mock_conn):
            res = self.client.post('/api/detector/ping', json={'token': dtok, 'folder': 'D:\\Demo', 'authorize': True})
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertFalse(data.get('enabled'))
            self.assertTrue(data.get('lockdown_active'))

    def test_profile_masks_pii_and_requires_current_password(self):
        pw_hash = generate_password_hash('SecretPass@123')
        mock_cursor = MagicMock()
        mock_cursor.fetchone.side_effect = [
            # GET /api/admin/profile -> users + profiles
            {'id': 1, 'username': 'alice', 'email': 'alice.personal@example.com', 'dob': '010299'},
            {'full_name': 'Alice Smith', 'phone': '+919876543210', 'organization': 'SOC Corp', 'address': '221B Baker St', 'notification_email': 'alice.alert@example.com'},
            # POST /api/admin/profile without current_password -> existing_user
            {'id': 1, 'username': 'alice', 'email': 'alice.personal@example.com', 'dob': '010299', 'password_hash': pw_hash},
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch('app.pool.get_connection', return_value=mock_conn):
            g_res = self.client.get('/api/admin/profile', headers={'Authorization': f'Bearer {self.user_token}'})
            self.assertEqual(g_res.status_code, 200)
            pdata = g_res.get_json()
            # Only username, email, and full_name stay readable; all sensitive profile fields + dob stay hidden
            self.assertEqual(pdata['username'], 'alice')
            self.assertEqual(pdata['email'], 'alice.personal@example.com')
            self.assertEqual(pdata['full_name'], 'Alice Smith')
            self.assertEqual(pdata['dob'], mask_dob('010299'))
            self.assertEqual(pdata['phone'], '[ENCRYPTED]')
            self.assertEqual(pdata['organization'], '[ENCRYPTED]')
            self.assertEqual(pdata['address'], '[ENCRYPTED]')
            self.assertEqual(pdata['notification_email'], '[ENCRYPTED]')
            self.assertNotIn('010299', json.dumps(pdata))
            self.assertNotIn('9876543210', json.dumps(pdata))
            self.assertNotIn('SOC Corp', json.dumps(pdata))
            self.assertNotIn('221B Baker St', json.dumps(pdata))
            self.assertNotIn('alice.alert@example.com', json.dumps(pdata))

            p_res = self.client.post(
                '/api/admin/profile',
                headers={'Authorization': f'Bearer {self.user_token}'},
                json={'new_password': 'AnotherStrong@456'},
            )
            self.assertEqual(p_res.status_code, 401)

    def test_profile_post_encrypts_pii_and_keeps_full_name_normal(self):
        from security_utils import encrypt_pii_value, decrypt_pii_value, is_encrypted_pii
        captured = []

        def fake_exec(sql, params=None):
            captured.append((sql, params))

        mock_cursor = MagicMock()
        mock_cursor.execute.side_effect = fake_exec
        mock_cursor.fetchone.side_effect = [
            {'id': 1, 'username': 'alice', 'email': 'alice@example.com', 'dob': None, 'password_hash': generate_password_hash('Pass@123')},
            {},  # existing user_profiles
            {'id': 1},  # RETURNING id user_profiles
            {'id': 2},  # RETURNING id audit_log
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch('app.pool.get_connection', return_value=mock_conn):
            res = self.client.post(
                '/api/admin/profile',
                headers={'Authorization': f'Bearer {self.user_token}'},
                json={
                    'full_name': 'Alice Smith',
                    'dob': '1999-02-01',
                    'phone': '+919999888877',
                    'organization': 'Secret Org',
                    'address': '42 Private Ave',
                    'notification_email': 'alerts.alice@example.com',
                    'profile_data': {'badge': 'A-9'},
                },
            )
            self.assertEqual(res.status_code, 200)

        dob_update = [c for c in captured if 'UPDATE users SET' in c[0]]
        self.assertTrue(dob_update)
        enc_dob = dob_update[0][1][0]
        self.assertTrue(is_encrypted_pii(enc_dob))
        self.assertEqual(decrypt_pii_value(enc_dob), '1999-02-01')
        self.assertEqual(encrypt_pii_value(enc_dob), enc_dob)

        prof_insert = [c for c in captured if 'INSERT INTO user_profiles' in c[0]]
        self.assertTrue(prof_insert)
        _, p_full_name, p_phone, p_org, p_addr, p_notif, p_pdata = prof_insert[0][1]
        self.assertEqual(p_full_name, 'Alice Smith')
        for enc_val, orig in [
            (p_phone, '+919999888877'),
            (p_org, 'Secret Org'),
            (p_addr, '42 Private Ave'),
            (p_notif, 'alerts.alice@example.com'),
        ]:
            self.assertTrue(is_encrypted_pii(enc_val))
            self.assertEqual(decrypt_pii_value(enc_val), orig)
        self.assertTrue(is_encrypted_pii(p_pdata))
        self.assertEqual(json.loads(decrypt_pii_value(p_pdata)), {'badge': 'A-9'})

    def test_admin_users_shows_username_email_and_hides_dob(self):
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = {'role': 'admin'}
        mock_cursor.fetchall.return_value = [{
            'id': 1, 'username': 'bob', 'email': 'bob@example.com', 'dob': 'enc:v1:ciphertext',
            'role': 'user', 'shikikan_access': False, 'shikikan_requested': False,
            'is_online': True, 'last_active': None, 'created_at': None,
        }]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch('app.pool.get_connection', return_value=mock_conn):
            res = self.client.get('/api/admin/users', headers={'Authorization': f'Bearer {self.admin_token}'})
            self.assertEqual(res.status_code, 200)
            rows = res.get_json()
            self.assertEqual(rows[0]['username'], 'bob')
            self.assertEqual(rows[0]['email'], 'bob@example.com')
            self.assertEqual(rows[0]['dob'], '••••••')
            self.assertNotIn('ciphertext', res.data.decode('utf-8'))

    def test_password_reset_anti_enumeration_and_zero_pii_token(self):
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = None
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch('app.pool.get_connection', return_value=mock_conn):
            res = self.client.post('/api/password/reset/request', json={'identifier': 'nonexistent@example.com'})
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertTrue(data.get('pending'))
            self.assertNotIn('dev_otp', data)
            self.assertNotIn('nonexistent@example.com', json.dumps(data))

            # Inspect opaque identifier JWT payload -> must not contain raw email PII
            payload_b64 = data['identifier'].split('.')[1]
            payload_b64 += '=' * (-len(payload_b64) % 4)
            decoded_payload = json.loads(base64.urlsafe_b64decode(payload_b64).decode('utf-8'))
            self.assertNotIn('nonexistent@example.com', json.dumps(decoded_payload))

    def test_api_security_and_no_store_headers(self):
        res = self.client.get('/api/health')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(res.headers.get('X-Frame-Options'), 'DENY')
        self.assertIn('no-store', res.headers.get('Cache-Control', ''))


if __name__ == '__main__':
    unittest.main()
