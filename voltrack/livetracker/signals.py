"""
Django signals for livetracker app
Handles automated actions when model instances are created/updated
"""
import logging
from threading import Thread
from django.db.models.signals import post_save
from django.dispatch import receiver
from livetracker.models.livetracker_feedback import Feedback
from email_service.services.emailservice import cns_email_service

logger = logging.getLogger(__name__)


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
