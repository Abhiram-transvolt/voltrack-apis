import requests
import json
import logging
from threading import Thread
from django.conf import settings
from django.utils import timezone
from django.utils.html import escape
from vehicle.alarm_types import alarm_label
from typing import List, Optional, Dict, Any
from email_service.constants import (
    USE_CASE_BATTERY_INTERVENTION_CLOSED,
    USE_CASE_BATTERY_INTERVENTION_CREATED,
    USE_CASE_BATTERY_INTERVENTION_DUE_REMINDER,
    USE_CASE_BATTERY_INTERVENTION_OVERDUE_DIGEST,
    USE_CASE_FEEDBACK_SUBMITTED,
)
from email_service.services.recipient_resolver import resolve_general_recipients, resolve_recipients

logger = logging.getLogger(__name__)

NAME_UNAVAILABLE = "Unavailable"


def _person_name(user) -> str:
    """A user's full name for an email, or "Unavailable" when there is none (never an empty cell)."""
    if not user:
        return NAME_UNAVAILABLE
    return (user.get_full_name() or "").strip() or NAME_UNAVAILABLE


def _text_or_unavailable(value) -> str:
    return (str(value).strip() if value is not None else "") or NAME_UNAVAILABLE

# Sent in every CNS request body so CNS routes the mail through Microsoft.
EMAIL_PROVIDER = "microsoft"


class CNSEmailService:
    """
    Service class for sending password reset OTP emails through CNS (Cloud Notification Service)
    """

    def __init__(self):
        self.access_key = getattr(settings, "CNS_ACCESS_KEY", None)
        self.base_url = getattr(settings, "CNS_BASE_URL")
        self.email_endpoint = f"{self.base_url}/email/send/"

        if not self.access_key:
            logger.warning("CNS_ACCESS_KEY not configured in settings")

    def _make_request(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Make HTTP POST request to CNS service

        Args:
            payload: Email data to send

        Returns:
            Dict containing response from CNS service
        """
        headers = {"Content-Type": "application/json", "X-Access-Key": self.access_key}
        payload = {**payload, "provider": EMAIL_PROVIDER}

        try:
            response = requests.post(
                self.email_endpoint, json=payload, headers=headers, timeout=30
            )

            # Parse response
            response_data = response.json()

            if response.status_code == 200:
                logger.info(
                    f"Email sent successfully. Email ID: {response_data.get('email_id')}"
                )
                return {"success": True, "data": response_data}
            else:
                logger.error(f"CNS API error: {response_data}")
                return {
                    "success": False,
                    "error": response_data.get("error", "Unknown error"),
                    "details": response_data.get("details", ""),
                }

        except requests.exceptions.RequestException as e:
            logger.error(f"Network error while sending email: {str(e)}")
            return {"success": False, "error": "Network error", "details": str(e)}
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON response from CNS: {str(e)}")
            return {
                "success": False,
                "error": "Invalid response format",
                "details": str(e),
            }
        except Exception as e:
            logger.error(f"Unexpected error while sending email: {str(e)}")
            return {"success": False, "error": "Unexpected error", "details": str(e)}

    def send_password_reset_otp(self, recipient: str, otp_code: str) -> Dict[str, Any]:
        """
        Send password reset OTP email

        Args:
            recipient: Recipient email address
            otp_code: OTP code to send

        Returns:
            Dict with success status and response data
        """
        if not self.access_key:
            return {"success": False, "error": "CNS access key not configured"}

        if not recipient:
            return {"success": False, "error": "Recipient email cannot be empty"}

        subject = "Password Reset - VolTrack"
        content = f"""
            <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
                <h2 style="color: #dc2626;">Password Reset Request</h2>
                <p>You have requested to reset your VolTrack account password. Use the OTP below:</p>
                <div style="background: #fef2f2; padding: 20px; text-align: center; margin: 20px 0; border: 1px solid #fecaca;">
                    <h1 style="color: #dc2626; font-size: 32px; margin: 0;">{otp_code}</h1>
                </div>
                <p>This OTP will expire in 10 minutes.</p>
                <p>If you didn't request a password reset, please secure your account immediately.</p>
            </div>
        """

        # Prepare payload
        payload = {"recipients": [recipient], "subject": subject, "content": content}

        return self._make_request(payload)

    def send_change_password_otp(self, recipient: str, otp_code: str) -> Dict[str, Any]:
        """
        Send change password OTP email

        Args:
            recipient: Recipient email address
            otp_code: OTP code to send

        Returns:
            Dict with success status and response data
        """
        if not self.access_key:
            return {"success": False, "error": "CNS access key not configured"}

        if not recipient:
            return {"success": False, "error": "Recipient email cannot be empty"}

        subject = "Password Change Verification - VolTrack"
        content = f"""
            <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
                <h2 style="color: #2563eb;">Password Change Verification</h2>
                <p>You have requested to change your VolTrack account password. Use the OTP below to proceed:</p>
                <div style="background: #eff6ff; padding: 20px; text-align: center; margin: 20px 0; border: 1px solid #bfdbfe;">
                    <h1 style="color: #2563eb; font-size: 32px; margin: 0;">{otp_code}</h1>
                </div>
                <p>This OTP will expire in 10 minutes.</p>
                <p>If you didn't request a password change, please secure your account immediately.</p>
            </div>
        """

        # Prepare payload
        payload = {"recipients": [recipient], "subject": subject, "content": content}

        return self._make_request(payload)

    def _resolve_intervention_recipients(self, use_case_code, intervention_log, recipients, cc_list, bcc_list):
        """Return (recipients, cc, bcc, skipped_result).

        Anything the caller passes explicitly wins; the rest comes from the
        admin-configured rule for the log's project (and depot). When the
        rule is switched off, skipped_result is a ready-made response.
        """
        if recipients is not None:
            return recipients, cc_list or [], bcc_list or [], None
        resolved = resolve_recipients(
            use_case_code,
            getattr(intervention_log, 'depot', None),
            getattr(intervention_log, 'project_depot', None),
        )
        if not resolved.enabled:
            return [], [], [], {"success": True, "skipped": "disabled", "use_case": use_case_code}
        return (
            resolved.to,
            resolved.cc if cc_list is None else cc_list,
            resolved.bcc if bcc_list is None else bcc_list,
            None,
        )

    @staticmethod
    def _build_payload(recipients, cc_list, bcc_list, subject, content) -> Dict[str, Any]:
        payload = {
            "recipients": recipients,
            "cc_list": cc_list or [],
            "bcc_list": bcc_list or [],
            "subject": subject,
            "content": content,
        }
        return payload

    def send_battery_intervention_alert(
        self, intervention_log, recipients=None, cc_list=None, bcc_list=None
    ) -> Dict[str, Any]:
        """
        Send email notification when a new battery intervention log is created.

        Args:
            intervention_log: BatteryInterventionLog instance
            recipients: List of email addresses to notify. Defaults to test recipients.

        Returns:
            Dict with success status and response data
        """
        if not self.access_key:
            return {"success": False, "error": "CNS access key not configured"}

        recipients, cc_list, bcc_list, skipped = self._resolve_intervention_recipients(
            USE_CASE_BATTERY_INTERVENTION_CREATED, intervention_log, recipients, cc_list, bcc_list
        )
        if skipped:
            return skipped

        if not recipients:
            return {"success": False, "error": "No recipients configured for battery intervention alert"}

        issue_reported_date = (
            intervention_log.issue_reported_date.strftime('%B %d, %Y')
            if intervention_log.issue_reported_date
            else 'Not specified'
        )
        reported_by = escape(_person_name(intervention_log.reported_by))
        subject = f"[Voltrack] New Battery Intervention Created - {intervention_log.issue_id}"

        content = f"""
            <div style="font-family: Arial, sans-serif; max-width: 720px; margin: 0 auto; padding: 20px;">
                <h2 style="color:#111827;">New Battery Intervention Created</h2>
                <p>A new battery intervention log has been created in Voltrack. Details are below.</p>
                <table style="width:100%; border-collapse: collapse; margin-top: 20px; font-size: 14px;">
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Issue ID</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{intervention_log.issue_id}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Reported Date</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{issue_reported_date}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Vehicle</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{intervention_log.vehicle_number or 'Not specified'}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Depot</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{intervention_log.depot or 'Not specified'}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Project Depot</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{intervention_log.project_depot or 'Not specified'}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Severity</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{intervention_log.get_severity_display() if hasattr(intervention_log, 'get_severity_display') else intervention_log.severity or 'Not specified'}</td>
                    </tr>
                    {f'''<tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Priority</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{intervention_log.get_priority_display()}</td>
                    </tr>''' if getattr(intervention_log, 'priority', None) else ''}
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Status</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{intervention_log.get_status_display() if hasattr(intervention_log, 'get_status_display') else intervention_log.status or 'Not specified'}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Issue Summary</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{(intervention_log.issue or 'Not specified').replace(chr(10), '<br>')}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Reported By</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{reported_by}</td>
                    </tr>
                </table>
                <p style="margin-top: 20px; color: #6b7280;">This is an automated notification from Voltrack.</p>
            </div>
        """

        payload = self._build_payload(recipients, cc_list, bcc_list, subject, content)
        return self._make_request(payload)

    @staticmethod
    def _intervention_team_rows_html(log) -> str:
        """Table rows for who acknowledged the ticket, which team resolved it and the man-hours.
        Rows with nothing to say are left out, and a failure here never stops the email."""
        try:
            from vehicle.service import intervention_export as ex
            (ack_by, ack_at, _note, _hrs, team, external, field_h, external_h, total_h) = ex.columns(log)
            rows = []
            if ack_by or ack_at:
                rows.append(("Acknowledged", f"{ack_by or 'Unknown'} on {ack_at}" if ack_at else ack_by))
            if team:
                rows.append(("Resolved By Team", team))
            if external:
                rows.append(("External Team", external))
            if total_h != '':
                parts = [f"Field team {field_h or 0} h"]
                if external or external_h:
                    parts.append(f"External team {external_h or 0} h")
                parts.append(f"Total {total_h} h")
                rows.append(("Man-hours", ", ".join(parts)))
            return "".join(
                f'<tr><td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">{escape(label)}</td>'
                f'<td style="padding:10px; border:1px solid #e5e7eb;">{escape(str(value))}</td></tr>'
                for label, value in rows
            )
        except Exception:
            logger.exception("Could not add team and man-hour rows to the intervention email")
            return ""

    def send_battery_intervention_closed_alert(
        self,
        intervention_log,
        closed_by=None,
        recipients=None,
        cc_list=None,
        bcc_list=None,
    ) -> Dict[str, Any]:
        """
        Send email notification when a battery intervention log is closed.

        Args:
            intervention_log: BatteryInterventionLog instance
            closed_by: User instance who closed the issue
            recipients: List of email addresses to notify. Defaults to test recipients.

        Returns:
            Dict with success status and response data
        """
        if not self.access_key:
            return {"success": False, "error": "CNS access key not configured"}

        recipients, cc_list, bcc_list, skipped = self._resolve_intervention_recipients(
            USE_CASE_BATTERY_INTERVENTION_CLOSED, intervention_log, recipients, cc_list, bcc_list
        )
        if skipped:
            return skipped

        if not recipients:
            return {"success": False, "error": "No recipients configured for battery intervention closure alert"}

        closed_by_name = (
            (closed_by.get_full_name() if closed_by else "").strip()
            or _person_name(getattr(intervention_log, 'closed_by', None))
        )
        reported_by_name = escape(_person_name(getattr(intervention_log, 'reported_by', None)))
        resolved_by_name = escape(_text_or_unavailable(getattr(intervention_log, 'resolved_by', None)))
        closed_by_name = escape(closed_by_name)
        closed_on = self._format_datetime_ist(getattr(intervention_log, 'updated_at', None))
        subject = f"[Voltrack] Battery Intervention Closed - {intervention_log.issue_id}"
        extra_rows_html = self._intervention_team_rows_html(intervention_log)

        content = f"""
            <div style="font-family: Arial, sans-serif; max-width: 720px; margin: 0 auto; padding: 20px;">
                <h2 style="color:#111827;">Battery Intervention Closed</h2>
                <p>The following battery intervention issue has been marked as <strong>Closed</strong>.</p>
                <table style="width:100%; border-collapse: collapse; margin-top: 20px; font-size: 14px;">
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Issue ID</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{intervention_log.issue_id}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Vehicle</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{intervention_log.vehicle_number or 'Not specified'}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Status</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{intervention_log.get_status_display() if hasattr(intervention_log, 'get_status_display') else intervention_log.status or 'Closed'}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Reported By</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{reported_by_name}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Resolved By</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{resolved_by_name}</td>
                    </tr>
                    {extra_rows_html}
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Closed By</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{closed_by_name}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Closed On</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{closed_on}</td>
                    </tr>
                    <tr>
                        <td style="padding:10px; border:1px solid #e5e7eb; font-weight:600; background:#f9fafb;">Issue Summary</td>
                        <td style="padding:10px; border:1px solid #e5e7eb;">{(intervention_log.issue or 'Not specified').replace(chr(10), '<br>')}</td>
                    </tr>
                </table>
                <p style="margin-top: 20px; color: #6b7280;">This is an automated notification from Voltrack.</p>
            </div>
        """

        payload = self._build_payload(recipients, cc_list, bcc_list, subject, content)
        return self._make_request(payload)

    def send_battery_intervention_due_date_alert(
        self,
        intervention_logs,
        recipients=None,
        cc_list=None,
        bcc_list=None,
    ) -> Dict[str, Any]:
        """
        Send the due-today reminder, one email per project and depot.

        Logs are grouped by project (and depot) so each group's own To / CC /
        BCC list receives only its issues. Passing explicit `recipients` sends
        a single email containing every log instead.
        """
        if not self.access_key:
            return {"success": False, "error": "CNS access key not configured"}

        logs = list(intervention_logs)
        if not logs:
            return {"success": True, "message": "No intervention logs to send", "results": {}}

        if recipients is not None:
            return self._send_due_date_alert_for_logs(logs, recipients, cc_list or [], bcc_list or [])

        groups: Dict[tuple, list] = {}
        for log in logs:
            key = (
                (getattr(log, 'depot', None) or '').strip(),
                (getattr(log, 'project_depot', None) or '').strip(),
            )
            groups.setdefault(key, []).append(log)

        results, errors = {}, []
        for (project_key, depot_name), group_logs in groups.items():
            label = f"{project_key or 'UNKNOWN'}{' / ' + depot_name if depot_name else ''}"
            resolved = resolve_recipients(USE_CASE_BATTERY_INTERVENTION_DUE_REMINDER, project_key, depot_name)
            if not resolved.enabled:
                results[label] = {"success": True, "skipped": "disabled"}
                continue
            result = self._send_due_date_alert_for_logs(
                group_logs,
                resolved.to,
                resolved.cc if cc_list is None else cc_list,
                resolved.bcc if bcc_list is None else bcc_list,
            )
            results[label] = result
            if not result.get('success'):
                errors.append(f"{label}: {result.get('error', 'Unknown error')}")

        return {
            "success": not errors,
            "results": results,
            **({"error": "; ".join(errors)} if errors else {}),
        }

    def _send_due_date_alert_for_logs(self, intervention_logs, recipients, cc_list, bcc_list) -> Dict[str, Any]:
        """Build and send one due-date reminder email for the given logs."""
        if not recipients:
            return {"success": False, "error": "No recipients configured for battery intervention due date alert"}

        due_items = []
        for log in intervention_logs:
            due_entries = []
            if log.reinspection_date == timezone.localdate():
                due_entries.append(f"Reinspection: {log.reinspection_date.strftime('%b %d, %Y')}")
            if log.effectiveness_review_date == timezone.localdate():
                due_entries.append(f"Effectiveness Review: {log.effectiveness_review_date.strftime('%b %d, %Y')}")
            if getattr(log, 'review_date_30', None) == timezone.localdate():
                due_entries.append(f"30-Day Review: {log.review_date_30.strftime('%b %d, %Y')}")
            if getattr(log, 'review_date_60', None) == timezone.localdate():
                due_entries.append(f"60-Day Review: {log.review_date_60.strftime('%b %d, %Y')}")
            due_items.append({
                "issue_id": log.issue_id,
                "vehicle_number": log.vehicle_number or 'Not specified',
                "alarm_type": alarm_label(log.alarm_type) or 'Not specified',
                "status": log.get_status_display() if hasattr(log, 'get_status_display') else log.status or 'Not specified',
                "depot": log.depot or 'Not specified',
                "owner": log.owner or 'Not specified',
                "due_details": ', '.join(due_entries) if due_entries else 'Not specified',
            })

        subject = f"[Voltrack] Battery Intervention Due Reminder - {len(due_items)} issue(s)"

        rows_html = ""
        for item in due_items:
            rows_html += f"""
                <tr>
                    <td style=\"padding:10px; border:1px solid #e5e7eb;\">{item['issue_id']}</td>
                    <td style=\"padding:10px; border:1px solid #e5e7eb;\">{item['vehicle_number']}</td>
                    <td style=\"padding:10px; border:1px solid #e5e7eb;\">{item['alarm_type']}</td>
                    <td style=\"padding:10px; border:1px solid #e5e7eb;\">{item['status']}</td>
                    <td style=\"padding:10px; border:1px solid #e5e7eb;\">{item['depot']}</td>
                    <td style=\"padding:10px; border:1px solid #e5e7eb;\">{item['owner']}</td>
                    <td style=\"padding:10px; border:1px solid #e5e7eb;\">{item['due_details']}</td>
                </tr>
            """

        content = f"""
            <div style=\"font-family: Arial, sans-serif; max-width: 760px; margin: 0 auto; padding: 20px;\">
                <h2 style=\"color:#111827;\">Battery Intervention Due Today</h2>
                <p>The following battery intervention issues have a reinspection or review date (effectiveness, 30-day or 60-day) scheduled for today.</p>
                <table style=\"width:100%; border-collapse: collapse; margin-top: 20px; font-size: 14px;\">
                    <thead>
                        <tr>
                            <th style=\"padding:10px; border:1px solid #e5e7eb; background:#f9fafb; text-align:left;\">Issue ID</th>
                            <th style=\"padding:10px; border:1px solid #e5e7eb; background:#f9fafb; text-align:left;\">Vehicle</th>
                            <th style=\"padding:10px; border:1px solid #e5e7eb; background:#f9fafb; text-align:left;\">Alarm Type</th>
                            <th style=\"padding:10px; border:1px solid #e5e7eb; background:#f9fafb; text-align:left;\">Status</th>
                            <th style=\"padding:10px; border:1px solid #e5e7eb; background:#f9fafb; text-align:left;\">Depot</th>
                            <th style=\"padding:10px; border:1px solid #e5e7eb; background:#f9fafb; text-align:left;\">Owner</th>
                            <th style=\"padding:10px; border:1px solid #e5e7eb; background:#f9fafb; text-align:left;\">Due Today</th>
                        </tr>
                    </thead>
                    <tbody>
                        {rows_html}
                    </tbody>
                </table>
                <p style=\"margin-top: 20px; color: #6b7280;\">This is an automated notification from Voltrack.</p>
            </div>
        """

        payload = self._build_payload(recipients, cc_list, bcc_list, subject, content)
        return self._make_request(payload)

    def send_battery_intervention_overdue_digest(self, intervention_logs, today=None) -> Dict[str, Any]:
        """
        Morning digest of interventions that are past their target closure date and still not
        resolved. One cumulative email per project and depot, to that group's own recipients,
        most overdue first.
        """
        if not self.access_key:
            return {"success": False, "error": "CNS access key not configured"}

        today = today or timezone.localdate()
        logs = list(intervention_logs)
        if not logs:
            return {"success": True, "message": "No overdue intervention logs", "results": {}}

        groups: Dict[tuple, list] = {}
        for log in logs:
            key = (
                (getattr(log, 'depot', None) or '').strip(),
                (getattr(log, 'project_depot', None) or '').strip(),
            )
            groups.setdefault(key, []).append(log)

        results, errors = {}, []
        for (project_key, depot_name), group_logs in groups.items():
            label = f"{project_key or 'UNKNOWN'}{' / ' + depot_name if depot_name else ''}"
            resolved = resolve_recipients(USE_CASE_BATTERY_INTERVENTION_OVERDUE_DIGEST, project_key, depot_name)
            if not resolved.enabled:
                results[label] = {"success": True, "skipped": "disabled"}
                continue
            result = self._send_overdue_digest_for_logs(
                group_logs, resolved.to, resolved.cc, resolved.bcc, project_key, depot_name, today,
            )
            results[label] = result
            if not result.get('success'):
                errors.append(f"{label}: {result.get('error', 'Unknown error')}")

        return {
            "success": not errors,
            "results": results,
            **({"error": "; ".join(errors)} if errors else {}),
        }

    def _send_overdue_digest_for_logs(self, logs, recipients, cc_list, bcc_list, project, depot, today) -> Dict[str, Any]:
        if not recipients:
            return {"success": False, "error": "No recipients configured for the overdue interventions digest"}

        rows = sorted(logs, key=lambda l: (l.target_closure_date, l.issue_reported_date))
        severity_style = {
            'critical': ('Critical', '#b91c1c', '#fee2e2'),
            'high': ('High', '#c2410c', '#ffedd5'),
            'medium': ('Medium', '#a16207', '#fef9c3'),
            'low': ('Low', '#15803d', '#dcfce7'),
        }
        counts = {k: 0 for k in severity_style}
        body_rows = ""
        for log in rows:
            days_over = (today - log.target_closure_date).days
            counts[log.severity] = counts.get(log.severity, 0) + 1
            name, fg, bg = severity_style.get(log.severity, (log.severity, '#374151', '#f3f4f6'))
            cell = 'padding:8px 10px; border:1px solid #e5e7eb;'
            body_rows += f"""
                <tr>
                    <td style="{cell} font-family:monospace; font-weight:600;">{escape(log.issue_id)}</td>
                    <td style="{cell}">{escape(log.vehicle_number or '')}</td>
                    <td style="{cell}">{escape(alarm_label(log.alarm_type) or 'Not specified')}</td>
                    <td style="{cell}"><span style="background:{bg}; color:{fg}; padding:2px 8px; border-radius:999px; font-size:12px; font-weight:600;">{escape(name)}</span></td>
                    <td style="{cell}">{log.issue_reported_date:%d %b %Y}</td>
                    <td style="{cell}">{log.target_closure_date:%d %b %Y}</td>
                    <td style="{cell} color:#b91c1c; font-weight:700; text-align:right;">{days_over}</td>
                    <td style="{cell}">{escape(log.get_status_display())}</td>
                    <td style="{cell}">{escape(log.owner or 'Unassigned')}</td>
                </tr>
            """

        summary = " &middot; ".join(
            f"<strong>{counts[k]}</strong> {severity_style[k][0].lower()}" for k in severity_style if counts.get(k)
        )
        scope = project or 'Unknown project'
        if depot:
            scope += f" / {depot}"
        th = 'padding:8px 10px; border:1px solid #e5e7eb; background:#0f172a; color:#ffffff; text-align:left; font-size:12px;'
        subject = f"[Voltrack] Overdue Battery Interventions - {len(rows)} issue(s) past target closure ({scope})"
        content = f"""
            <div style="font-family: Arial, sans-serif; max-width: 960px; margin: 0 auto; padding: 20px;">
                <h2 style="color:#111827; margin-bottom:4px;">Overdue Battery Interventions</h2>
                <p style="color:#6b7280; margin-top:0;">{escape(scope)} &middot; as of {today:%d %b %Y}</p>
                <p>{len(rows)} intervention(s) have passed their target closure date and are not yet resolved or closed ({summary}).</p>
                <table style="width:100%; border-collapse:collapse; margin-top:16px; font-size:13px;">
                    <thead>
                        <tr>
                            <th style="{th}">Issue ID</th>
                            <th style="{th}">Vehicle</th>
                            <th style="{th}">Alarm</th>
                            <th style="{th}">Severity</th>
                            <th style="{th}">Reported</th>
                            <th style="{th}">Target Closure</th>
                            <th style="{th} text-align:right;">Days Overdue</th>
                            <th style="{th}">Status</th>
                            <th style="{th}">Owner</th>
                        </tr>
                    </thead>
                    <tbody>{body_rows}</tbody>
                </table>
                <p style="margin-top:20px; color:#6b7280;">Resolve or close these in Voltrack to remove them from tomorrow's list. This is an automated notification from Voltrack.</p>
            </div>
        """

        payload = self._build_payload(recipients, cc_list, bcc_list, subject, content)
        return self._make_request(payload)

    def _queue_email(self, func, *args, **kwargs) -> Dict[str, Any]:
        """Run an email send function in a background thread."""
        def runner():
            try:
                func(*args, **kwargs)
            except Exception as exc:
                logger.exception("Background email send failed: %s", exc)

        Thread(target=runner, daemon=True).start()
        return {"success": True, "queued": True}

    def _format_datetime_ist(self, dt, fmt='%B %d, %Y at %I:%M %p') -> str:
        if not dt:
            return 'Not specified'
        ist_tz = timezone.get_fixed_timezone(330)
        return timezone.localtime(dt, ist_tz).strftime(fmt)

    def send_battery_intervention_closed_alert_async(
        self,
        intervention_log,
        closed_by=None,
        recipients=None,
    ) -> Dict[str, Any]:
        """Queue battery intervention closed alert to send in the background."""
        return self._queue_email(
            self.send_battery_intervention_closed_alert,
            intervention_log,
            closed_by=closed_by,
            recipients=recipients,
        )

    def send_no_access_login_alert(
        self, user, is_first_login: bool = False, ip: str = "", user_agent: str = ""
    ) -> Dict[str, Any]:
        """Tell the admins that someone signed in with Microsoft but has no project access."""
        if not self.access_key:
            return {"success": False, "error": "CNS access key not configured"}

        recipients = list(getattr(settings, "NO_ACCESS_LOGIN_ALERT_RECIPIENTS", []) or [])
        if not recipients:
            return {"success": False, "error": "No recipients configured for no-access login alert"}

        name = _person_name(user)
        email = _text_or_unavailable(user.email)
        username = _text_or_unavailable(user.username)
        when = self._format_datetime_ist(timezone.now())
        kind = "First-time sign-in" if is_first_login else "Repeat sign-in"

        rows = [
            ("Name", name),
            ("Email", email),
            ("Username", username),
            ("Sign-in method", "Microsoft"),
            ("Attempt", kind),
            ("Time (IST)", when),
            ("IP address", ip or NAME_UNAVAILABLE),
            ("Browser", user_agent or NAME_UNAVAILABLE),
        ]
        rows_html = "".join(
            f'<tr><td style="padding:8px 12px;color:#6b7280;border-bottom:1px solid #e5e7eb;width:150px;">{escape(label)}</td>'
            f'<td style="padding:8px 12px;color:#111827;border-bottom:1px solid #e5e7eb;word-break:break-word;">{escape(str(value))}</td></tr>'
            for label, value in rows
        )
        content = f"""
            <div style="font-family: Arial, sans-serif; max-width: 640px; margin: 0 auto; padding: 20px;">
                <div style="background:#fffbeb;padding:16px 20px;border-left:4px solid #d97706;margin-bottom:20px;">
                    <h2 style="color:#b45309;margin:0 0 6px 0;">Sign-in without access</h2>
                    <p style="margin:0;color:#374151;">
                        {escape(name)} ({escape(email)}) signed in to Voltrack with Microsoft but has not been
                        given access to any project. Assign them to a group in Administration if they should have access.
                    </p>
                </div>
                <table style="width:100%;border-collapse:collapse;font-size:14px;">{rows_html}</table>
                <p style="margin-top:20px;font-size:12px;color:#9ca3af;text-align:center;">
                    Automated notification from Voltrack. Repeat attempts by the same person are sent at most once a day.
                </p>
            </div>
        """
        subject = f"[Voltrack] Sign-in without access: {name if name != NAME_UNAVAILABLE else email}"
        payload = self._build_payload(recipients, [], [], subject, content)
        return self._make_request(payload)

    def send_no_access_login_alert_async(self, user, **kwargs) -> Dict[str, Any]:
        return self._queue_email(self.send_no_access_login_alert, user, **kwargs)

    def send_feedback_notification(self, feedback_instance) -> Dict[str, Any]:
        """
        Send notification email when new feedback is submitted

        Args:
            feedback_instance: Feedback model instance

        Returns:
            Dict with success status and response data
        """
        if not self.access_key:
            return {"success": False, "error": "CNS access key not configured"}

      

        # Determine feedback type icon and color
        if feedback_instance.feedback_type == 'bug':
            type_label = "Bug Report"
            type_color = "#dc2626"
            bg_color = "#fef2f2"
            border_color = "#fecaca"
        else:
            type_label = "Feature Request"
            type_color = "#2563eb"
            bg_color = "#eff6ff"
            border_color = "#bfdbfe"

        # Get reporter info
        reporter_name = feedback_instance.reported_by.get_full_name() or feedback_instance.reported_by.username
        reporter_email = feedback_instance.reported_by.email

       

        # Build page URL section
        page_url_html = ""
        if feedback_instance.page_url:
            page_url_html = f"""
                <div style="margin: 10px 0;">
                    <strong>Page URL:</strong>
                    <div style="margin-top: 5px; word-break: break-all;">
                        <a href="{feedback_instance.page_url}" target="_blank" style="color: #2563eb; text-decoration: none;">
                            {feedback_instance.page_url}
                        </a>
                    </div>
                </div>
            """

        # Build browser/device info
        device_info_html = ""
        if feedback_instance.browser or feedback_instance.os or feedback_instance.device:
            device_info_html = f"""
                <div style="background: #f9fafb; padding: 15px; border-radius: 5px; margin: 20px 0;">
                    <strong>Device Information:</strong>
                    <div style="margin-top: 10px; font-size: 14px; color: #6b7280;">
                        {f'<div>Browser: {feedback_instance.browser}</div>' if feedback_instance.browser else ''}
                        {f'<div>OS: {feedback_instance.os}</div>' if feedback_instance.os else ''}
                        {f'<div>Device: {feedback_instance.device}</div>' if feedback_instance.device else ''}
                    </div>
                </div>
            """

        subject = f"[Voltrack] New {feedback_instance.get_feedback_type_display()}: {feedback_instance.title}"
        
        content = f"""
            <div style="font-family: Arial, sans-serif; max-width: 700px; margin: 0 auto; padding: 20px;">
                <div style="background: {bg_color}; padding: 20px; border-left: 4px solid {type_color}; margin-bottom: 20px;">
                    <h2 style="color: {type_color}; margin: 0 0 10px 0;">{type_label}</h2>
                    <h3 style="margin: 0; color: #1f2937;">{feedback_instance.title}</h3>
                </div>

                <div style="background: white; padding: 20px; border: 1px solid #e5e7eb; border-radius: 5px;">
                    <div style="margin-bottom: 20px;">
                        <strong>Description:</strong>
                        <div style="margin-top: 10px; line-height: 1.6; color: #374151;">
                            {feedback_instance.description}
                        </div>
                    </div>

                    {page_url_html}

                    <div style="margin: 20px 0; padding-top: 20px; border-top: 1px solid #e5e7eb;">
                        <strong>Reported By:</strong>
                        <div style="margin-top: 10px; color: #374151;">
                            <div>{reporter_name}</div>
                            <div style="color: #6b7280; font-size: 14px;">{reporter_email}</div>
                        </div>
                    </div>

                

                    {device_info_html}

                    <div style="margin-top: 20px; padding-top: 20px; border-top: 1px solid #e5e7eb; font-size: 14px; color: #6b7280;">
                        <div>Submitted: {self._format_datetime_ist(feedback_instance.created_at)}</div>
                        <div>Feedback ID: #{feedback_instance.id}</div>
                    </div>

                    
                </div>

                <div style="margin-top: 20px; text-align: center; font-size: 12px; color: #9ca3af;">
                    <p>This is an automated notification from Voltrack Feedback System</p>
                </div>
            </div>
        """

        resolved = resolve_general_recipients(USE_CASE_FEEDBACK_SUBMITTED)
        if not resolved.enabled:
            return {"success": True, "skipped": "disabled", "use_case": USE_CASE_FEEDBACK_SUBMITTED}
        if not resolved.to:
            return {"success": False, "error": "No recipients configured for feedback notification"}

        payload = self._build_payload(resolved.to, resolved.cc, resolved.bcc, subject, content)
        return self._make_request(payload)


# Create a singleton instance for easy import
cns_email_service = CNSEmailService()
