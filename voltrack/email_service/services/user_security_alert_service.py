from .emailservice import CNSEmailService
from ..constants import USE_CASE_USER_SECURITY_ALERT
from .recipient_resolver import resolve_general_recipients
class UserSecurityAlertService:

    def __init__(self):
        self.email_service = CNSEmailService()

    def send_unusual_activity_alert(self, user, ip, risk_score, location):
        subject = "Unusual Activity Detected || Voltrack Security Alert"

        message = f"""
<html>
<head>
    <style>
        body {{
            font-family: Arial, sans-serif;
            background-color: #f4f6f8;
            margin: 0;
            padding: 0;
        }}
        .container {{
            max-width: 600px;
            margin: 20px auto;
            background: #ffffff;
            border-radius: 8px;
            padding: 20px;
            border: 1px solid #e0e0e0;
        }}
        .header {{
            background-color: #d32f2f;
            color: white;
            padding: 12px 20px;
            border-radius: 6px 6px 0 0;
            font-size: 18px;
            font-weight: bold;
        }}
        .content {{
            padding: 20px;
        }}
        .row {{
            margin-bottom: 10px;
        }}
        .label {{
            font-weight: bold;
            color: #333;
        }}
        .value {{
            color: #555;
        }}
        .risk {{
            font-size: 16px;
            font-weight: bold;
            color: #d32f2f;
        }}
        .footer {{
            margin-top: 20px;
            font-size: 12px;
            color: #888;
            text-align: center;
        }}
    </style>
</head>
<body>

<div class="container">
    
    <div class="header">
        Unusual Activity Detected || Voltrack
    </div>

    <div class="content">

        <div class="row">
            <span class="label">User:</span>
            <span class="value">{user.username}</span>
        </div>

        <div class="row">
            <span class="label">Email:</span>
            <span class="value">{user.email}</span>
        </div>

        <div class="row">
            <span class="label">IP Address:</span>
            <span class="value">{ip}</span>
        </div>

        <div class="row">
            <span class="label">Location:</span>
            <span class="value">{location}</span>
        </div>

        <div class="row">
            <span class="label">Risk Score:</span>
            <span class="risk">{risk_score}</span>
        </div>

        <hr style="margin: 20px 0;">

        <div class="row">
            <span class="label">Action Taken:</span>
            <span class="value">User has been logged out due to suspicious activity.</span>
        </div>

    </div>

    <div class="footer">
        This is an automated security alert from your monitoring system.
    </div>

</div>

</body>
</html>
"""

        resolved = resolve_general_recipients(USE_CASE_USER_SECURITY_ALERT)
        if not resolved.enabled:
            return {"success": True, "skipped": "disabled", "use_case": USE_CASE_USER_SECURITY_ALERT}
        if not resolved.to:
            return {"success": False, "error": "No recipients configured for user security alert"}

        payload = self.email_service._build_payload(resolved.to, resolved.cc, resolved.bcc, subject, message)
        return self.email_service._make_request(payload)