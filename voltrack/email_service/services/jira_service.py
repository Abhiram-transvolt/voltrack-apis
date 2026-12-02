import os
import requests
from requests.auth import HTTPBasicAuth
from django.conf import settings
import threading


JIRA_DOMAIN = settings.JIRA_DOMAIN
JIRA_EMAIL = settings.JIRA_EMAIL
JIRA_API_TOKEN = settings.JIRA_API_TOKEN

# Avoid circular imports - import at function level when needed
def _get_feedback_model():
    from livetracker.models.livetracker_feedback import Feedback
    return Feedback

BASE_URL = f"https://{JIRA_DOMAIN}.atlassian.net"

AUTH = HTTPBasicAuth(
    JIRA_EMAIL,
    JIRA_API_TOKEN
)

# Seconds to wait for Jira before giving up, so a hung server cannot block a worker forever.
JIRA_TIMEOUT = 30

JSON_HEADERS = {
    "Accept": "application/json",
    "Content-Type": "application/json"
}


# =========================================================
# RECOMMENDED USAGE FLOW
# =========================================================
# 
# When creating a ticket from feedback:
#   1. Call create_feedback_jira_issue() - Primary entry point
#      (Prevents duplicate tickets, saves all attributes)
#
# When reassigning an existing ticket:
#   2. Call assign_jira_issue_and_save() - Reassignment only
#      (Updates assignee in both JIRA and Feedback model)
#
# Do NOT call _create_jira_issue_raw() or internal functions directly
#


# =========================================================
# CREATE JIRA ISSUE - RAW API CALL (Internal Use Only)
# =========================================================

def _create_jira_issue_raw(
    project_key,
    summary,
    description_text,
    issue_type="Task",
    attachment_path=None,
    assignee_account_id='712020:2212551e-7066-4d9d-8ae5-b5e4cf5c634c',
    **extra_fields
):
    """
    Internal function: Raw JIRA API call to create an issue.
    Do NOT call directly - use create_feedback_jira_issue() instead.
    """
    issue_url = f"{BASE_URL}/rest/api/3/issue"

    description_adf = {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {
                        "type": "text",
                        "text": description_text
                    }
                ]
            }
        ]
    }

    payload = {
        "fields": {
            "project": {
                "key": project_key
            },
            "summary": summary,
            "description": description_adf,
            "issuetype": {
                "name": issue_type
            },
        }
    }

    # Assignee
    if assignee_account_id:
        payload["fields"]["assignee"] = {
            "accountId": assignee_account_id
        }

    # Extra fields
    payload["fields"].update(extra_fields)

    response = requests.post(
        issue_url,
        json=payload,
        headers=JSON_HEADERS,
        auth=AUTH,
        timeout=JIRA_TIMEOUT
    )

    if response.status_code != 201:

        print("\n❌ Issue Creation Failed")
        print(response.status_code)
        print(response.text)

        return response.json()

    issue_data = response.json()

    issue_key = issue_data.get("key")

    print(f"\nIssue Created: {issue_key}")

    # Upload attachment
    if attachment_path and os.path.exists(attachment_path):

        upload_attachment(
            issue_key=issue_key,
            attachment_path=attachment_path
        )

    return issue_data


# =========================================================
# ASSIGN ISSUE
# =========================================================

def assign_jira_issue(
    issue_key,
    assignee_account_id
):

    url = (
        f"{BASE_URL}/rest/api/3/issue/"
        f"{issue_key}/assignee"
    )

    payload = {
        "accountId": assignee_account_id
    }

    response = requests.put(
        url,
        json=payload,
        headers=JSON_HEADERS,
        auth=AUTH,
        timeout=JIRA_TIMEOUT
    )

    if response.status_code == 204:

        print(f"`Issue {issue_key} assigned")

        return True

    print("Assignment Failed")
    print(response.status_code)
    print(response.text)

    return False


# =========================================================
# UPDATE ISSUE FIELDS
# =========================================================

def update_jira_issue(
    issue_key,
    summary=None,
    description_text=None,
    assignee_account_id=None,
    **extra_fields
):

    url = f"{BASE_URL}/rest/api/3/issue/{issue_key}"

    fields = {}

    # Update summary
    if summary:
        fields["summary"] = summary

    # Update description
    if description_text:

        fields["description"] = {
            "type": "doc",
            "version": 1,
            "content": [
                {
                    "type": "paragraph",
                    "content": [
                        {
                            "type": "text",
                            "text": description_text
                        }
                    ]
                }
            ]
        }

    # Update assignee
    if assignee_account_id:
        fields["assignee"] = {
            "accountId": assignee_account_id
        }

    # Extra fields
    fields.update(extra_fields)

    payload = {
        "fields": fields
    }

    response = requests.put(
        url,
        json=payload,
        headers=JSON_HEADERS,
        auth=AUTH,
        timeout=JIRA_TIMEOUT
    )

    if response.status_code == 204:

        print(f"Issue Updated: {issue_key}")

        return True

    print("❌ Issue Update Failed")
    print(response.status_code)
    print(response.text)

    return False


# =========================================================
# ADD COMMENT
# =========================================================

def add_jira_comment(
    issue_key,
    comment_text
):

    url = (
        f"{BASE_URL}/rest/api/3/issue/"
        f"{issue_key}/comment"
    )

    payload = {
        "body": {
            "type": "doc",
            "version": 1,
            "content": [
                {
                    "type": "paragraph",
                    "content": [
                        {
                            "type": "text",
                            "text": comment_text
                        }
                    ]
                }
            ]
        }
    }

    response = requests.post(
        url,
        json=payload,
        headers=JSON_HEADERS,
        auth=AUTH,
        timeout=JIRA_TIMEOUT
    )

    if response.status_code == 201:

        print(f"Comment Added to {issue_key}")

        return response.json()

    print("❌ Comment Failed")
    print(response.status_code)
    print(response.text)

    return None


# =========================================================
# CHANGE ISSUE STATUS
# =========================================================

def transition_jira_issue(
    issue_key,
    transition_id
):

    """
    Example transition IDs:
    11 -> To Do
    21 -> In Progress
    31 -> Done

    Fetch transitions dynamically using:
    get_jira_transitions(issue_key)
    """

    url = (
        f"{BASE_URL}/rest/api/3/issue/"
        f"{issue_key}/transitions"
    )

    payload = {
        "transition": {
            "id": str(transition_id)
        }
    }

    response = requests.post(
        url,
        json=payload,
        headers=JSON_HEADERS,
        auth=AUTH,
        timeout=JIRA_TIMEOUT
    )

    if response.status_code == 204:

        print(f"Transition Updated: {issue_key}")

        return True

    print("❌ Transition Failed")
    print(response.status_code)
    print(response.text)

    return False


# =========================================================
# GET AVAILABLE TRANSITIONS
# =========================================================

def get_jira_transitions(issue_key):

    url = (
        f"{BASE_URL}/rest/api/3/issue/"
        f"{issue_key}/transitions"
    )

    response = requests.get(
        url,
        headers=JSON_HEADERS,
        auth=AUTH,
        timeout=JIRA_TIMEOUT
    )

    if response.status_code != 200:

        print("❌ Failed to fetch transitions")

        return []

    data = response.json()

    transitions = data.get("transitions", [])

    for t in transitions:

        print(
            f"ID: {t['id']} | "
            f"Name: {t['name']}"
        )

    return transitions


# =========================================================
# GET ISSUE STATUS
# =========================================================

def get_jira_issue_status(issue_key):
    """
    Get the current status of a JIRA issue.
    
    Returns:
        status_name (str) or None if failed
    """
    url = f"{BASE_URL}/rest/api/3/issue/{issue_key}"
    
    response = requests.get(
        url,
        headers=JSON_HEADERS,
        auth=AUTH,
        timeout=JIRA_TIMEOUT
    )
    
    if response.status_code != 200:
        print(f"Failed to fetch issue {issue_key}")
        return None
    
    data = response.json()
    current_status = data.get("fields", {}).get("status", {}).get("name", "Unknown")
    
    return current_status


# =========================================================
# MAP STATUS TO TRANSITION ID
# =========================================================

def get_transition_id_for_status(issue_key, feedback_status):
    """
    Dynamically find the transition ID for a given feedback status.
    Maps feedback status to JIRA transition names.
    
    Args:
        issue_key: JIRA issue key (e.g., 'BFI-123')
        feedback_status: Status from Feedback model ('open', 'working', 'closed')
    
    Returns:
        transition_id (str) or None if not found
        Special values:
        - 'ALREADY_IN_STATUS': Issue already in target status
        - 'NO_BACKWARD_TRANSITION': JIRA doesn't allow backward transitions
        - None: No transition found
        
    Status Mapping:
        'open' → 'Open', 'To Do', 'New', 'Backlog'
        'working' → 'In Progress', 'Working', 'Started'
        'closed' → 'Done', 'Closed', 'Resolved'
    """
    
    # Get current issue status
    current_status = get_jira_issue_status(issue_key)
    if not current_status:
        print(f"❌ Could not retrieve current status for {issue_key}")
        return None
    
    print(f"Current JIRA status: {current_status}")
    
    # Map feedback status to JIRA transition name patterns
    status_patterns = {
        'open': ['open', 'to do', 'new', 'backlog', 'todo'],
        'working': ['in progress', 'working', 'started', 'progress'],
        'closed': ['done', 'closed', 'resolved', 'complete']
    }
    
    patterns = status_patterns.get(feedback_status, [])
    
    if not patterns:
        print(f"Unknown feedback status: {feedback_status}")
        return None
    
    # Check if already in target status
    current_status_lower = current_status.lower()
    for pattern in patterns:
        if pattern in current_status_lower:
            print(f"Issue already in status: {current_status}")
            return 'ALREADY_IN_STATUS'
    
    # Get available transitions
    transitions = get_jira_transitions(issue_key)
    
    if not transitions:
        print(f"\nNo transitions available for {issue_key}")
        print("This might mean:")
        print("  - The issue is in a final state (Done/Closed)")
        print("  - Your JIRA workflow doesn't allow backward transitions")
        print("  - You don't have permission to transition this issue")
        return 'NO_BACKWARD_TRANSITION'
    
    # Search for matching transition
    for transition in transitions:
        transition_name = transition.get('name', '').lower()
        
        for pattern in patterns:
            if pattern in transition_name:
                transition_id = transition.get('id')
                print(
                    f"Found transition for {feedback_status}: "
                    f"{transition.get('name')} (ID: {transition_id})"
                )
                return str(transition_id)
    
    # If no exact match, print available transitions for debugging
    print(f"\nNo matching transition found for '{feedback_status}'")
    print(f"Current status: {current_status}")
    print("Available transitions from this status:")
    for t in transitions:
        print(f"  → {t.get('name')} (ID: {t.get('id')})")
    
    return None


# =========================================================
# UPLOAD ATTACHMENT
# =========================================================

def upload_attachment(
    issue_key,
    attachment_path
):

    if not os.path.exists(attachment_path):

        print("❌ File not found")

        return False

    url = (
        f"{BASE_URL}/rest/api/3/issue/"
        f"{issue_key}/attachments"
    )

    headers = {
        "X-Atlassian-Token": "no-check"
    }

    with open(attachment_path, "rb") as f:

        files = {
            "file": (
                os.path.basename(attachment_path),
                f
            )
        }

        response = requests.post(
            url,
            headers=headers,
            files=files,
            auth=AUTH,
            timeout=JIRA_TIMEOUT
        )

    if response.status_code == 200:

        print("✅ Attachment Uploaded")

        return response.json()

    print("❌ Attachment Upload Failed")
    print(response.status_code)
    print(response.text)

    return None


# =========================================================
# PRIMARY ENTRY POINT: CREATE FEEDBACK + JIRA ISSUE
# =========================================================

def create_feedback_jira_issue(
    feedback_id,
    project_key,
    summary,
    description_text,
    issue_type="Task",
    attachment_path=None,
    assignee_account_id='712020:2212551e-7066-4d9d-8ae5-b5e4cf5c634c',
    **extra_fields
):
    """
    PRIMARY ENTRY POINT: Create a JIRA issue from feedback and save all attributes.
    
    This is the ONLY function to call when creating tickets from feedback.
    Prevents duplicate ticket creation by checking if issue already exists.
    
    Args:
        feedback_id: ID of the Feedback instance
        project_key: JIRA project key (e.g., 'BFI')
        summary: Issue title
        description_text: Issue description
        issue_type: Type of issue (default: 'Task')
        attachment_path: Optional file path to attach
        assignee_account_id: Account ID of assignee
        **extra_fields: Additional JIRA fields
    
    Returns:
        Dict with status and issue details:
        {
            'success': bool,
            'issue_key': str,
            'issue_id': str,
            'error': str (if any)
        }
    """
    Feedback = _get_feedback_model()
    
    # ===== STEP 1: Check if feedback already has JIRA issue (prevent duplicates) =====
    try:
        feedback = Feedback.objects.get(id=feedback_id)
    except Feedback.DoesNotExist:
        print(f"❌ Feedback #{feedback_id} not found")
        return {
            'success': False,
            'error': f'Feedback #{feedback_id} not found'
        }
    
    if feedback.jira_issue_key:
        print(f"⚠️ Feedback #{feedback_id} already has JIRA issue: {feedback.jira_issue_key}")
        return {
            'success': False,
            'issue_key': feedback.jira_issue_key,
            'issue_id': feedback.jira_issue_id,
            'error': 'Ticket already exists for this feedback'
        }
    
    # ===== STEP 2: Create JIRA issue via raw API =====
    print(f"\n🔄 Creating JIRA issue for Feedback #{feedback_id}...")
    
    issue_data = _create_jira_issue_raw(
        project_key=project_key,
        summary=summary,
        description_text=description_text,
        issue_type=issue_type,
        attachment_path=attachment_path,
        assignee_account_id=assignee_account_id,
        **extra_fields
    )
    
    # Check if issue was created successfully
    if not issue_data or "key" not in issue_data or "id" not in issue_data:
        print(f"❌ JIRA API returned invalid response: {issue_data}")
        return {
            'success': False,
            'error': 'JIRA API returned invalid response'
        }
    
    # ===== STEP 3: Save all JIRA attributes to Feedback model =====
    try:
        feedback.jira_issue_key = issue_data.get("key")
        feedback.jira_issue_id = issue_data.get("id")
        feedback.jira_assignee_account_id = assignee_account_id
        feedback.status = "open"  # Keep initial status as open
        feedback.save()
        
        print(f"✅ Saved JIRA data to Feedback #{feedback_id}")
        print(f"   Issue Key: {feedback.jira_issue_key}")
        print(f"   Issue ID: {feedback.jira_issue_id}")
        
        return {
            'success': True,
            'issue_key': feedback.jira_issue_key,
            'issue_id': feedback.jira_issue_id,
            'feedback_id': feedback_id
        }
        
    except Exception as e:
        print(f"❌ Error saving JIRA data to Feedback #{feedback_id}: {str(e)}")
        return {
            'success': False,
            'issue_key': issue_data.get("key"),
            'issue_id': issue_data.get("id"),
            'error': f'Created JIRA issue but failed to save to feedback: {str(e)}'
        }


# =========================================================
# HELPER: ASSIGN JIRA ISSUE AND UPDATE FEEDBACK
# =========================================================

def assign_jira_issue_and_save(
    feedback_id,
    issue_key,
    assignee_account_id
):
    """
    Assign a JIRA issue and update the Feedback model with the new assignee IN PARALLEL
    
    Args:
        feedback_id: ID of the Feedback instance to update
        issue_key: JIRA issue key (e.g., 'BFI-123')
        assignee_account_id: Account ID of the assignee
    
    Returns:
        Dictionary with assignment status and feedback update status
    """
    Feedback = _get_feedback_model()
    
    # Result containers for thread communication
    results = {
        'jira_success': False,
        'db_success': False,
        'jira_error': None,
        'db_error': None
    }
    
    # Thread 1: JIRA Assignment
    def jira_assign():
        try:
            results['jira_success'] = assign_jira_issue(
                issue_key=issue_key,
                assignee_account_id=assignee_account_id
            )
            if not results['jira_success']:
                results['jira_error'] = 'JIRA API call returned False'
        except Exception as e:
            results['jira_success'] = False
            results['jira_error'] = str(e)
            print(f"❌ JIRA assignment error for {issue_key}: {str(e)}")
    
    # Thread 2: DB Update
    def db_update():
        try:
            feedback = Feedback.objects.get(id=feedback_id)
            feedback.jira_assignee_account_id = assignee_account_id
            feedback.save()
            results['db_success'] = True
            print(f"✅ Updated assignee in DB for Feedback #{feedback_id}")
        except Feedback.DoesNotExist:
            results['db_error'] = 'Feedback not found'
            print(f"❌ Feedback #{feedback_id} not found")
        except Exception as e:
            results['db_error'] = str(e)
            print(f"❌ DB update error for Feedback #{feedback_id}: {str(e)}")
    
    # Start both threads in parallel
    print(f"🚀 Starting parallel update for {issue_key}...")
    jira_thread = threading.Thread(target=jira_assign, daemon=False)
    db_thread = threading.Thread(target=db_update, daemon=False)
    
    jira_thread.start()
    db_thread.start()
    
    # Wait for both threads to complete
    jira_thread.join()
    db_thread.join()
    
    print(f"✅ Parallel update completed - JIRA: {results['jira_success']}, DB: {results['db_success']}")
    
    # Return combined results
    return {
        'assignment_success': results['jira_success'],
        'feedback_updated': results['db_success'],
        'issue_key': issue_key,
        'assignee_account_id': assignee_account_id,
        'jira_error': results['jira_error'],
        'db_error': results['db_error'],
        'error': results['jira_error'] or results['db_error']
    }


# =========================================================
# BACKWARD COMPATIBILITY ALIAS
# =========================================================

def create_jira_issue_and_save(
    feedback_id,
    project_key,
    summary,
    description_text,
    issue_type="Task",
    attachment_path=None,
    assignee_account_id='712020:2212551e-7066-4d9d-8ae5-b5e4cf5c634c',
    **extra_fields
):
    """
    DEPRECATED: Use create_feedback_jira_issue() instead.
    This function is kept for backward compatibility only.
    """
    return create_feedback_jira_issue(
        feedback_id=feedback_id,
        project_key=project_key,
        summary=summary,
        description_text=description_text,
        issue_type=issue_type,
        attachment_path=attachment_path,
        assignee_account_id=assignee_account_id,
        **extra_fields
    )