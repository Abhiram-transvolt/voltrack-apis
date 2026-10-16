# ── Email use cases ────────────────────────────────────────────────────────
# Codes of the EmailUseCase rows. Recipient lists (To / CC / BCC) for each
# project and depot are NOT kept in code: they are configured from the admin
# page ("Email Recipients") and stored in the database. To add a new
# notification, add a code + entry here and a migration/seed for the use case.
USE_CASE_BATTERY_INTERVENTION_CREATED = 'battery_intervention_created'
USE_CASE_BATTERY_INTERVENTION_DUE_REMINDER = 'battery_intervention_due_reminder'
USE_CASE_BATTERY_INTERVENTION_PENDING_REMINDER = 'battery_intervention_pending_reminder'
# The morning digest of overdue interventions reuses the (previously unused) pending-reminder
# use case, so recipients already configured for it keep working.
USE_CASE_BATTERY_INTERVENTION_OVERDUE_DIGEST = USE_CASE_BATTERY_INTERVENTION_PENDING_REMINDER
USE_CASE_BATTERY_INTERVENTION_CLOSED = 'battery_intervention_closed'

# General (not project-specific) use cases
USE_CASE_FEEDBACK_SUBMITTED = 'feedback_submitted'
USE_CASE_USER_SECURITY_ALERT = 'user_security_alert'

# Per-project use cases: (code, name, module, description, sort_order)
EMAIL_USE_CASES = [
    (USE_CASE_BATTERY_INTERVENTION_CREATED, 'Battery Intervention - Created', 'battery_intervention',
     'Sent when a new battery intervention is created.', 10),
    (USE_CASE_BATTERY_INTERVENTION_DUE_REMINDER, 'Battery Intervention - Due Date Reminder', 'battery_intervention',
     'Daily reminder for interventions whose reinspection, effectiveness, 30-day or 60-day review is due today.', 20),
    (USE_CASE_BATTERY_INTERVENTION_PENDING_REMINDER, 'Battery Intervention - Overdue Digest', 'battery_intervention',
     'Morning list of interventions past their target closure date that are not yet resolved or closed.', 30),
    (USE_CASE_BATTERY_INTERVENTION_CLOSED, 'Battery Intervention - Resolved / Closed', 'battery_intervention',
     'Sent when a battery intervention is resolved or closed.', 40),
]


# General use cases (one list for the whole system, no project): same tuple shape.
GENERAL_EMAIL_USE_CASES = [
    (USE_CASE_FEEDBACK_SUBMITTED, 'Feedback - New Submission', 'feedback',
     'Sent when a user submits feedback.', 10),
    (USE_CASE_USER_SECURITY_ALERT, 'Security Alert - Unusual User Activity', 'security',
     'Sent when unusual login/activity is detected and a user is logged out.', 10),
]


USER_JIRA_ID_MAPPING={
"Neha Sultan": "712020:a249e93e-45c6-4a79-abe1-22644ea4bd33",
"Divyansh Pathak": "712020:d8d4b643-64bd-4954-8dc8-602ff0878802",
"Parth Dadhich": "712020:2212551e-7066-4d9d-8ae5-b5e4cf5c634c",
"Abhiram Alluri": "712020:ed61e284-9846-4364-84d7-0a5cb0f09d21",
"Anshit Upadhayay": "712020:38fdcf04-a830-4ed5-b504-a72d55802589",
'Kashish Sethi':"712020:b096c65b-d496-42b3-b330-ccca81202b16",
"Puneet Shukla":"712020:4df3b2cd-9be1-4e46-8f55-f2976e22089e",
"Shresth Bansal":"712020:93bff9f7-afab-4934-9f63-5476e1ef22d8",
}

# Reverse mapping: account_id → name
JIRA_ID_TO_USER_MAPPING = {v: k for k, v in USER_JIRA_ID_MAPPING.items()}


def get_user_name_from_account_id(account_id):
    """Get user name from JIRA account ID"""
    return JIRA_ID_TO_USER_MAPPING.get(account_id, "Unknown")


def get_all_assignees():
    """Get list of all available assignees"""
    return sorted(USER_JIRA_ID_MAPPING.items())