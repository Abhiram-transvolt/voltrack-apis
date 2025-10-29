import requests
import json
import logging
from django.conf import settings
from typing import List, Optional, Dict, Any

logger = logging.getLogger(__name__)


class CNSEmailService:
    """
    Service class for sending password reset OTP emails through CNS (Cloud Notification Service)
    """
    
    def __init__(self):
        self.access_key = getattr(settings, 'CNS_ACCESS_KEY', None)
        self.base_url = getattr(settings, 'CNS_BASE_URL')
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
        headers = {
            'Content-Type': 'application/json',
            'X-Access-Key': self.access_key
        }
        
        try:
            response = requests.post(
                self.email_endpoint,
                json=payload,
                headers=headers,
                timeout=30
            )
            
            # Parse response
            response_data = response.json()
            
            if response.status_code == 200:
                logger.info(f"Email sent successfully. Email ID: {response_data.get('email_id')}")
                return {
                    'success': True,
                    'data': response_data
                }
            else:
                logger.error(f"CNS API error: {response_data}")
                return {
                    'success': False,
                    'error': response_data.get('error', 'Unknown error'),
                    'details': response_data.get('details', '')
                }
                
        except requests.exceptions.RequestException as e:
            logger.error(f"Network error while sending email: {str(e)}")
            return {
                'success': False,
                'error': 'Network error',
                'details': str(e)
            }
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON response from CNS: {str(e)}")
            return {
                'success': False,
                'error': 'Invalid response format',
                'details': str(e)
            }
        except Exception as e:
            logger.error(f"Unexpected error while sending email: {str(e)}")
            return {
                'success': False,
                'error': 'Unexpected error',
                'details': str(e)
            }
    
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
            return {
                'success': False,
                'error': 'CNS access key not configured'
            }
        
        if not recipient:
            return {
                'success': False,
                'error': 'Recipient email cannot be empty'
            }
        
        subject = 'Password Reset - VolTrack'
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
        payload = {
            'recipients': [recipient],
            'subject': subject,
            'content': content
        }
        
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
            return {
                'success': False,
                'error': 'CNS access key not configured'
            }
        
        if not recipient:
            return {
                'success': False,
                'error': 'Recipient email cannot be empty'
            }
        
        subject = 'Password Change Verification - VolTrack'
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
        payload = {
            'recipients': [recipient],
            'subject': subject,
            'content': content
        }
        
        return self._make_request(payload)


# Create a singleton instance for easy import
cns_email_service = CNSEmailService()