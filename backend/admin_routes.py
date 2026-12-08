"""
Admin API routes for SentinelStream / SelectShans SOC
"""
from flask import jsonify, request, send_file, g
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
from jwt_utils import token_required
from security_utils import (
    mask_email,
    mask_dob,
    is_masked_value,
    is_valid_email,
    mask_emails_in_text,
    encrypt_pii_value,
)
import io
import base64
import hashlib
import os
import html

# ReportLab PDF imports
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import inch


def register_admin_routes(app, pool):
    """Register all admin-related routes"""

    @app.route('/api/admin/log-retention', methods=['GET', 'POST'])
    @token_required
    def handle_log_retention():
        data = (request.get_json() or {}) if request.method == 'POST' else None
        user_id = g.user['user_id']

        conn = pool.get_connection()
        cursor = conn.cursor(dictionary=True)

        try:
            cursor.execute("SELECT role FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()
            if not user or user.get('role') != 'admin':
                return jsonify({"error": "Admin access required"}), 403

            if request.method == 'POST':
                raw_days = data.get('days')
                try:
                    days = int(raw_days)
                except (TypeError, ValueError):
                    return jsonify({"error": "Retention days must be an integer between 1 and 3650"}), 400
                if days < 1 or days > 3650:
                    return jsonify({"error": "Retention days must be between 1 and 3650"}), 400

                cursor.execute("""
                    INSERT INTO admin_settings (user_id, log_retention_days)
                    VALUES (%s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET log_retention_days = EXCLUDED.log_retention_days
                    RETURNING id
                """, (user_id, days))
                _ = cursor.fetchone()
                conn.commit()

                cursor.execute(
                    "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s) RETURNING id",
                    (user_id, 'LOG_RETENTION_CHANGED', f'Changed log retention to {days} days', request.remote_addr)
                )
                _ = cursor.fetchone()
                conn.commit()

                return jsonify({"status": "success", "days": days}), 200
            else:
                cursor.execute("SELECT log_retention_days FROM admin_settings WHERE user_id = %s", (user_id,))
                result = cursor.fetchone()
                retention_days = result['log_retention_days'] if result else 30
                return jsonify({"days": retention_days}), 200
        except Exception as e:
            try: conn.rollback()
            except Exception: pass
            print(f"Error handling log retention: {e}")
            return jsonify({"error": "Failed to handle log retention"}), 500
        finally:
            cursor.close()
            conn.close()


    @app.route('/api/admin/users', methods=['GET'])
    @token_required
    def get_users():
        user_id = g.user['user_id']

        conn = pool.get_connection()
        cursor = conn.cursor(dictionary=True)
        try:
            cursor.execute("SELECT role FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()
            if not user or user.get('role') != 'admin':
                return jsonify({"error": "Admin access required"}), 403

            cursor.execute("""
                SELECT id, username, email, dob, role, shikikan_access, shikikan_requested, is_online, last_active, created_at 
                FROM users 
                ORDER BY created_at DESC
            """)
            users = cursor.fetchall()

            for u in users:
                # Keep username & email visible for DB/Users view; DOB stays encrypted at rest and hidden
                u['dob'] = mask_dob(u.get('dob')) if u.get('dob') else '••••••'
                if u.get('last_active'):
                    u['last_active'] = u['last_active'].isoformat()
                if u.get('created_at'):
                    u['created_at'] = u['created_at'].isoformat()

            return jsonify(users), 200
        except Exception as e:
            return jsonify({"error": "Failed to fetch users"}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route('/api/admin/users/<int:target_id>/permissions', methods=['POST'])
    @token_required
    def update_user_permissions(target_id):
        user_id = g.user['user_id']
        data = request.json or {}

        conn = pool.get_connection()
        cursor = conn.cursor(dictionary=True)
        try:
            cursor.execute("SELECT role FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()
            if not user or user.get('role') != 'admin':
                return jsonify({"error": "Admin access required"}), 403

            shikikan_access = data.get('shikikan_access')
            if not isinstance(shikikan_access, bool):
                return jsonify({"error": "shikikan_access boolean is required"}), 400

            cursor.execute("""
                UPDATE users SET shikikan_access = %s, shikikan_requested = FALSE 
                WHERE id = %s
            """, (shikikan_access, target_id))

            action_desc = f"{'Granted' if shikikan_access else 'Revoked'} Shiki-kan access for User #{target_id}"
            cursor.execute(
                "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s) RETURNING id",
                (user_id, 'PERMISSION_UPDATED', action_desc, request.remote_addr)
            )
            _ = cursor.fetchone()
            conn.commit()
            return jsonify({"status": "success"}), 200
        except Exception as e:
            try: conn.rollback()
            except Exception: pass
            return jsonify({"error": "Failed to update permissions"}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route('/api/admin/clear-data', methods=['POST'])
    @token_required
    def clear_all_data():
        user_id = g.user['user_id']

        conn = pool.get_connection()
        cursor = conn.cursor(dictionary=True)

        try:
            cursor.execute("SELECT role FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()
            if not user or user.get('role') != 'admin':
                return jsonify({"error": "Admin access required"}), 403

            cursor.execute("DELETE FROM event_logs")
            cursor.execute("DELETE FROM log_hashes")
            cursor.execute("DELETE FROM alerts")

            cursor.execute(
                "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s) RETURNING id",
                (user_id, 'DATA_CLEARED', 'All data purged', request.remote_addr)
            )
            _ = cursor.fetchone()
            conn.commit()
            return jsonify({"status": "success", "message": "All data cleared"}), 200
        except Exception as e:
            print(f"Error clearing data: {e}")
            try: conn.rollback()
            except Exception: pass
            return jsonify({"error": "Failed to clear data"}), 500
        finally:
            cursor.close()
            conn.close()


    @app.route('/api/admin/profile', methods=['GET', 'POST'])
    @token_required
    def handle_profile():
        data = (request.get_json() or {}) if request.method == 'POST' else None
        user_id = g.user['user_id']

        if not user_id:
            return jsonify({"error": "user_id is required"}), 400

        conn = pool.get_connection()
        cursor = conn.cursor(dictionary=True)

        try:
            if request.method == 'POST':
                username = data.get('username')
                full_name = data.get('full_name')
                phone = data.get('phone')
                organization = data.get('organization')
                address = data.get('address')
                dob = data.get('dob')
                notification_email = data.get('notification_email')
                profile_data = data.get('profile_data')
                new_password = data.get('new_password')
                current_password = data.get('current_password')

                cursor.execute("SELECT id, username, email, dob, password_hash FROM users WHERE id = %s", (user_id,))
                existing_user = cursor.fetchone()
                if not existing_user:
                    return jsonify({"error": "User not found"}), 404

                # 1. Update users table (username visible, dob encrypted at rest, verified password change)
                update_fields = []
                update_params = []

                if username and str(username).strip():
                    norm_username = str(username).strip().lower()
                    cursor.execute("SELECT id FROM users WHERE username = %s AND id != %s", (norm_username, user_id))
                    if cursor.fetchone():
                        return jsonify({"error": "Username already taken by another user"}), 409
                    update_fields.append("username = %s")
                    update_params.append(norm_username)

                if dob is not None and not is_masked_value(dob):
                    clean_dob = str(dob).strip()
                    update_fields.append("dob = %s")
                    update_params.append(encrypt_pii_value(clean_dob) if clean_dob else None)

                if new_password and str(new_password).strip():
                    if not current_password or not check_password_hash(existing_user['password_hash'], str(current_password)):
                        return jsonify({"error": "Current password verification is required to change password."}), 401
                    import re
                    pw_val = str(new_password).strip()
                    if len(pw_val) < 8 or not re.search(r'[A-Z]', pw_val) or not re.search(r'[!@#$%^&*(),.?":{}|<>]', pw_val):
                        return jsonify({"error": "Password must be at least 8 characters and include an uppercase letter and a special character."}), 400
                    update_fields.append("password_hash = %s")
                    update_params.append(generate_password_hash(pw_val))
                    update_fields.append("password_changed_at = CURRENT_TIMESTAMP")
                    update_fields.append("token_version = COALESCE(token_version, 1) + 1")

                if update_fields:
                    update_query = f"UPDATE users SET {', '.join(update_fields)} WHERE id = %s"
                    update_params.append(user_id)
                    cursor.execute(update_query, tuple(update_params))

                # 2. Keep full_name readable; encrypt phone, organization, address, notification_email, profile_data at rest
                cursor.execute("SELECT * FROM user_profiles WHERE user_id = %s", (user_id,))
                existing_prof = cursor.fetchone() or {}

                safe_full_name = str(full_name).strip() if full_name is not None else existing_prof.get('full_name')

                def _resolve_encrypted_field(raw_val, col_name):
                    if raw_val is None:
                        return existing_prof.get(col_name)
                    if is_masked_value(raw_val):
                        return existing_prof.get(col_name)
                    cleaned = str(raw_val).strip()
                    return encrypt_pii_value(cleaned) if cleaned else None

                safe_phone = _resolve_encrypted_field(phone, 'phone')
                safe_org = _resolve_encrypted_field(organization, 'organization')
                safe_address = _resolve_encrypted_field(address, 'address')
                if profile_data is not None and not is_masked_value(profile_data):
                    import json as _json
                    raw_pdata = _json.dumps(profile_data) if isinstance(profile_data, (dict, list)) else str(profile_data).strip()
                    safe_profile_data = encrypt_pii_value(raw_pdata) if raw_pdata else None
                else:
                    safe_profile_data = existing_prof.get('profile_data')

                if notification_email is None or is_masked_value(notification_email):
                    norm_notif_email = existing_prof.get('notification_email')
                elif str(notification_email).strip():
                    cand_notif = str(notification_email).strip().lower()
                    if not is_valid_email(cand_notif):
                        return jsonify({"error": "Notification email format is invalid"}), 400
                    norm_notif_email = encrypt_pii_value(cand_notif)
                else:
                    norm_notif_email = None

                cursor.execute("""
                    INSERT INTO user_profiles (user_id, full_name, phone, organization, address, notification_email, profile_data)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET 
                        full_name = EXCLUDED.full_name,
                        phone = EXCLUDED.phone,
                        organization = EXCLUDED.organization,
                        address = EXCLUDED.address,
                        notification_email = EXCLUDED.notification_email,
                        profile_data = EXCLUDED.profile_data
                    RETURNING id
                """, (user_id, safe_full_name, safe_phone, safe_org, safe_address, norm_notif_email, safe_profile_data))
                _ = cursor.fetchone()
                conn.commit()

                cursor.execute(
                    "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s) RETURNING id",
                    (user_id, 'PROFILE_UPDATED', 'Operator profile settings updated (PII encrypted at rest)', request.remote_addr)
                )
                _ = cursor.fetchone()
                conn.commit()

                return jsonify({"status": "success", "message": "Profile updated successfully"}), 200
            else:
                cursor.execute("SELECT id, username, email, dob FROM users WHERE id = %s", (user_id,))
                user = cursor.fetchone()

                if not user:
                    return jsonify({"error": "User not found"}), 404

                cursor.execute("SELECT * FROM user_profiles WHERE user_id = %s", (user_id,))
                profile = cursor.fetchone() or {}

                response_data = {
                    'user_id': user['id'],
                    'username': user['username'],
                    'email': user['email'],
                    'dob': mask_dob(user.get('dob')) if user.get('dob') else '',
                    'full_name': profile.get('full_name') or '',
                    'phone': '[ENCRYPTED]' if profile.get('phone') else '',
                    'organization': '[ENCRYPTED]' if profile.get('organization') else '',
                    'address': '[ENCRYPTED]' if profile.get('address') else '',
                    'notification_email': '[ENCRYPTED]' if profile.get('notification_email') else ''
                }

                return jsonify(response_data), 200
        except Exception as e:
            try: conn.rollback()
            except Exception: pass
            print(f"Error handling profile: {e}")
            return jsonify({"error": "Failed to handle profile"}), 500
        finally:
            cursor.close()
            conn.close()


    @app.route('/api/admin/audit-log', methods=['GET'])
    @token_required
    def get_audit_log():
        user_id = g.user['user_id']
        log_format = request.args.get('format', 'pdf').lower().strip()

        conn = pool.get_connection()
        cursor = conn.cursor(dictionary=True)

        try:
            cursor.execute("SELECT role FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()
            if not user or user.get('role') != 'admin':
                return jsonify({"error": "Admin access required"}), 403

            cursor.execute("""
                SELECT a.id, a.user_id, a.action, a.description, a.ip_address, a.timestamp, u.username, u.email
                FROM audit_log a
                LEFT JOIN users u ON a.user_id = u.id
                ORDER BY a.timestamp DESC LIMIT 1000
            """)
            logs = cursor.fetchall()

            for l in logs:
                if l.get('email'):
                    l['email'] = mask_email(l['email'])
                if l.get('description'):
                    l['description'] = mask_emails_in_text(l['description'])

            # If JSON format requested (for live UI preview in frontend)
            if log_format == 'json':
                for l in logs:
                    if l.get('timestamp'):
                        l['timestamp'] = l['timestamp'].isoformat()
                return jsonify(logs), 200

            if not logs:
                logs = [{
                    "id": 1,
                    "user_id": user_id or 1,
                    "username": "SOC-Admin",
                    "email": "so***@se***.local",
                    "action": "SYSTEM_INITIALIZED",
                    "description": "SOC Sentinel Audit System active and monitoring.",
                    "ip_address": "127.0.0.1",
                    "timestamp": datetime.now()
                }]

            def get_place(ip_str):
                if not ip_str or ip_str in ['127.0.0.1', 'localhost', '::1']:
                    return "127.0.0.1 (Local SOC Station)"
                return f"{ip_str} (Remote SOC Node)"

            # FORMAT = TXT (Plain text readable log file)
            if log_format == 'txt':
                txt_content = "=" * 85 + "\n"
                txt_content += "            SELECTSHANS SECURITY OPERATIONS CENTER (SOC) AUDIT LOG REPORT\n"
                txt_content += "=" * 85 + "\n"
                txt_content += f"Report Date  : {datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}\n"
                txt_content += f"Target User  : User ID #{user_id or 'All'}\n"
                txt_content += f"Total Records: {len(logs)} Events Logged\n"
                txt_content += "=" * 85 + "\n\n"

                for idx, log in enumerate(logs, 1):
                    ts_val = log['timestamp']
                    date_str = ts_val.strftime('%Y-%m-%d') if isinstance(ts_val, datetime) else str(ts_val)[:10]
                    time_str = ts_val.strftime('%H:%M:%S UTC') if isinstance(ts_val, datetime) else str(ts_val)[11:19] + " UTC"
                    location_str = get_place(log.get('ip_address'))
                    username_str = log.get('username') or f"User #{log.get('user_id')}"

                    txt_content += f"[RECORD #{idx}]\n"
                    txt_content += f"DATE        : {date_str}\n"
                    txt_content += f"TIME        : {time_str}\n"
                    txt_content += f"PLACE / IP  : {location_str}\n"
                    txt_content += f"USER        : {username_str} ({log.get('email', 'N/A')})\n"
                    txt_content += f"ACTION      : {log.get('action', 'N/A')}\n"
                    txt_content += f"DESCRIPTION : {log.get('description', 'No additional details')}\n"
                    txt_content += "-" * 85 + "\n\n"
                    
                buffer = io.BytesIO(txt_content.encode('utf-8'))
                buffer.seek(0)
                
                filename = f"SelectShans_AuditLog_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
                return send_file(
                    buffer,
                    mimetype="text/plain",
                    as_attachment=True,
                    download_name=filename
                )

            # FORMAT = PDF (Formatted ReportLab PDF Document)
            pdf_buffer = io.BytesIO()
            doc = SimpleDocTemplate(
                pdf_buffer,
                pagesize=A4,
                rightMargin=30,
                leftMargin=30,
                topMargin=36,
                bottomMargin=36
            )
            elements = []
            styles = getSampleStyleSheet()

            title_style = ParagraphStyle(
                'AuditTitle',
                parent=styles['Heading1'],
                fontName='Helvetica-Bold',
                fontSize=16,
                leading=20,
                textColor=colors.HexColor('#007CC3')
            )
            subtitle_style = ParagraphStyle(
                'AuditSubTitle',
                parent=styles['Normal'],
                fontName='Helvetica',
                fontSize=8.5,
                leading=12,
                textColor=colors.HexColor('#475569')
            )

            elements.append(Paragraph("SelectShans SOC - Comprehensive Audit Log Report", title_style))
            elements.append(Spacer(1, 4))
            elements.append(Paragraph(
                f"<b>Report Generated:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')} &nbsp;|&nbsp; <b>Total Events:</b> {len(logs)} &nbsp;|&nbsp; <b>Classification:</b> CONFIDENTIAL AUDIT TRAIL",
                subtitle_style
            ))
            elements.append(Spacer(1, 10))

            # Audit log table
            table_data = [["Date & Time", "Place / IP", "User / Action", "Description & Event Details"]]
            for log in logs[:200]:
                ts_val = log['timestamp']
                ts_formatted = ts_val.strftime('%Y-%m-%d\n%H:%M:%S UTC') if isinstance(ts_val, datetime) else str(ts_val)
                loc_formatted = html.escape(str(get_place(log.get('ip_address'))))
                safe_username = html.escape(str(log.get('username') or 'User'))
                safe_action = html.escape(str(log.get('action') or 'N/A'))
                user_action = f"<b>{safe_username}</b><br/><code>{safe_action}</code>"
                desc_formatted = html.escape(str(log.get('description') or 'N/A'))

                table_data.append([
                    Paragraph(ts_formatted, styles['Normal']),
                    Paragraph(loc_formatted, styles['Normal']),
                    Paragraph(user_action, styles['Normal']),
                    Paragraph(desc_formatted, styles['Normal'])
                ])

            t_audit = Table(table_data, colWidths=[95, 125, 120, 195])
            t_audit.setStyle(TableStyle([
                ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0f172a')),
                ('TEXTCOLOR', (0,0), (-1,0), colors.white),
                ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
                ('FONTSIZE', (0,0), (-1,-1), 8),
                ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#cbd5e1')),
                ('VALIGN', (0,0), (-1,-1), 'TOP'),
                ('PADDING', (0,0), (-1,-1), 5),
            ]))
            elements.append(t_audit)
            doc.build(elements)

            pdf_buffer.seek(0)
            filename = f"SelectShans_AuditLog_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
            return send_file(
                pdf_buffer,
                mimetype="application/pdf",
                as_attachment=True,
                download_name=filename
            )

        except Exception as e:
            try: conn.rollback()
            except Exception: pass
            print(f"Error generating audit log: {e}")
            import traceback
            traceback.print_exc()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()
