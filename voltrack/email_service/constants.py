FEEDBACK_TO_RECIPIENTS = ['parth.d@transvolt.in','anshit.u@transvolt.in']
FEEDBACK_CC_RECIPIENTS = ['']
USER_SECURITY_ALERT_RECIPIENTS = ["divyansh.p@transvolt.in", "parth.d@transvolt.in"]

BATTERY_INTERVENTION_LOG_ALERT_RECIPIENTS_BY_PROJECT = {
    'NAGPUR': ['devashish.u@transvolt.in', 'prateek.f@transvolt.in'],
    'STAR_CEMENT': ['parth.d@transvolt.in'],
    'VECV': ['parth.d@transvolt.in'],
    'MBMT': ['krishna.d@transvolt.in'],
    'UMT': ['parth.d@transvolt.in'],
    'ULTRATECH': ['himanshu.m@transvolt.in','rohit.c@transvolt.in', 'ranjeet.s@transvolt.in'],
    'test': ['parth.d@transvolt.in'],
}

# BATTERY_INTERVENTION_LOG_ALERT_RECIPIENTS_BY_PROJECT = {
#     'NAGPUR': ['parth.d@transvolt.in'],
#     'STAR_CEMENT': ['parth.d@transvolt.in'],
#     'VECV': ['parth.d@transvolt.in'],
#     'MBMT': ['krishna.d@transvolt.in'],
#     'UMT': ['parth.d@transvolt.in'],
#     'ULTRATECH': ['himanshu.m@transvolt.in','rohit.c@transvolt.in', 'ranjeet.s@transvolt.in'],
#     'test': ['parth.d@transvolt.in'],
# }

# CC is the same for all projects
BATTERY_INTERVENTION_LOG_ALERT_RECIPIENTS_CC = ['parth.d@transvolt.in']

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