"""
Django signals for livetracker app
Handles automated actions when model instances are created/updated
"""
import logging
import tempfile
import os
from threading import Thread
from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver
from livetracker.models.livetracker_feedback import Feedback
from email_service.services.emailservice import cns_email_service
from email_service.services.jira_service import create_feedback_jira_issue

logger = logging.getLogger(__name__)


def _build_feedback_jira_payload(feedback_instance):
    reporter_name = "Unknown"
    reporter_email = "Unknown"

    if feedback_instance.reported_by:
        reporter_name = (
            feedback_instance.reported_by.get_full_name()
            or feedback_instance.reported_by.username
        )
        reporter_email = feedback_instance.reported_by.email or "Unknown"

    feedback_type_label = feedback_instance.get_feedback_type_display()

    summary = f"[Feedback] {feedback_type_label}: {feedback_instance.title}"

    description_text = (
        f"Feedback ID: #{feedback_instance.id}\n"
        f"Type: {feedback_type_label}\n"
        f"Title: {feedback_instance.title}\n"
        f"Description: {feedback_instance.description}\n\n"
        f"Reported by: {reporter_name}\n"
        f"Page URL: {feedback_instance.page_url or 'N/A'}\n"
        f"Created at: {feedback_instance.created_at}\n\n"
    )

    return summary, description_text


def send_feedback_email_async(feedback_instance):
    """
    Send feedback notification email in background thread
    
    Args:
        feedback_instance: The feedback instance to send notification for
    """
    try:
        logger.info(f"Sending feedback notification for #{feedback_instance.id} - {feedback_instance.title}")
        
        # Send email notification
        result = cns_email_service.send_feedback_notification(feedback_instance)
        
        if result.get('success'):
            logger.info(f"Feedback notification sent successfully for #{feedback_instance.id}")
        else:
            logger.error(f"Failed to send feedback notification for #{feedback_instance.id}: {result.get('error')}")

        summary, description_text = _build_feedback_jira_payload(feedback_instance)
        attachment_path = None
        temp_file = None
        if feedback_instance.screenshot:
            try:
                file_name = os.path.basename(feedback_instance.screenshot.name)
                storage = feedback_instance.screenshot.storage
                with storage.open(feedback_instance.screenshot.name, "rb") as src:
                    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=f"_{file_name}")
                    for chunk in src.chunks():
                        temp_file.write(chunk)
                    temp_file.flush()
                attachment_path = temp_file.name
            except Exception as exc:
                logger.warning(
                    "Screenshot read failed for feedback #%s: %s",
                    feedback_instance.id,
                    exc,
                )
        jira_response = create_feedback_jira_issue(
            feedback_id=feedback_instance.id,
            project_key='BFI',
            summary=summary,
            description_text=description_text,
            issue_type='Task',
            attachment_path=attachment_path,
        )
        if temp_file:
            try:
                os.unlink(temp_file.name)
            except OSError:
                pass
        
        # Handle the new response format
        if jira_response.get('success'):
            logger.info(
                f"✅ JIRA issue created and saved for feedback #{feedback_instance.id}: "
                f"{jira_response.get('issue_key')}"
            )
        else:
            error_msg = jira_response.get('error', 'Unknown error')
            logger.error(
                f"❌ JIRA issue creation failed for feedback #{feedback_instance.id}: {error_msg}"
            )
            
    except Exception as e:
        # Log error but don't break anything
        logger.error(f"Error sending feedback notification for #{feedback_instance.id}: {str(e)}", exc_info=True)


@receiver(post_save, sender=Feedback)
def notify_feedback_created(sender, instance, created, **kwargs):
    """
    Send email notification when new feedback is submitted (async)
    
    Args:
        sender: The model class (Feedback)
        instance: The actual feedback instance that was saved
        created: Boolean indicating if this is a new record
        **kwargs: Additional keyword arguments
    """
    if created:
        # Start email sending in background thread for instant response
        thread = Thread(target=send_feedback_email_async, args=(instance,), daemon=True)
        thread.start()
        logger.info(f"Feedback #{instance.id} created, email notification queued")
