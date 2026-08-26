from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.http import JsonResponse
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods
from django.conf import settings
from livetracker.models.livetracker_feedback import Feedback
from email_service.services.jira_service import get_transition_id_for_status, transition_jira_issue, assign_jira_issue_and_save
from email_service.constants import get_all_assignees
from django.db.models import Q, Count


def is_admin(user):
    """Check if user is superuser"""
    return user.is_superuser


def _wants_json(request):
    """True when the caller is our fetch() rather than a plain form post."""
    return (
        request.headers.get('x-requested-with') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('accept', '')
    )


def _redirect_back(request):
    """
    Return to the filtered list the admin was looking at.

    These actions used to redirect to the bare list URL, which threw away the
    status/type/search query string and reset the filters on every update.
    The form posts its current query string as `next`; it is validated against
    this host before use so it cannot be turned into an open redirect.
    """
    fallback = reverse('dashboard:admin_feedback_list')
    nxt = request.POST.get('next') or ''
    if nxt and url_has_allowed_host_and_scheme(
        nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(nxt)
    return redirect(fallback)


@login_required
@user_passes_test(is_admin)
def admin_feedback_list(request):
    """
    Admin view to see all feedback submissions from all users
    with filtering and sorting capabilities
    """
    # Get filter parameters
    status_filter = request.GET.get('status', 'all')
    type_filter = request.GET.get('type', 'all')
    search_query = request.GET.get('search', '')
    
    # Base queryset with related user data
    feedbacks = Feedback.objects.select_related('reported_by').all()
    
    # Apply filters
    if status_filter != 'all':
        feedbacks = feedbacks.filter(status=status_filter)
    
    if type_filter != 'all':
        feedbacks = feedbacks.filter(feedback_type=type_filter)
    
    # Apply search
    if search_query:
        feedbacks = feedbacks.filter(
            Q(title__icontains=search_query) |
            Q(description__icontains=search_query) |
            Q(reported_by__username__icontains=search_query) |
            Q(reported_by__email__icontains=search_query)
        )
    
    # Get statistics
    stats = {
        'total': Feedback.objects.count(),
        'open': Feedback.objects.filter(status='open').count(),
        'working': Feedback.objects.filter(status='working').count(),
        'closed': Feedback.objects.filter(status='closed').count(),
        'bugs': Feedback.objects.filter(feedback_type='bug').count(),
        'features': Feedback.objects.filter(feedback_type='feature').count(),
    }
    
    context = {
        'feedbacks': feedbacks.order_by('-created_at'),
        'stats': stats,
        'status_filter': status_filter,
        'type_filter': type_filter,
        'search_query': search_query,
        'JIRA_DOMAIN': settings.JIRA_DOMAIN,
        'assignees': get_all_assignees(),
    }
    
    return render(request, 'dashboard/administration/admin_feedback_view.html', context)


@login_required
@user_passes_test(is_admin)
@require_http_methods(["POST"])
def admin_update_feedback_status(request, feedback_id):
    """
    Admin endpoint to update feedback status and sync to JIRA
    Dynamically finds the correct transition ID for the target status
    """
    feedback = get_object_or_404(Feedback, id=feedback_id)
    new_status = request.POST.get('status')

    # (level, message) built once, then delivered either as JSON for the inline
    # toast or as a Django message for a plain form post.
    if new_status not in ['open', 'working', 'closed']:
        level, text = 'error', 'Invalid status'
    else:
        feedback.status = new_status
        feedback.save()

        if not feedback.jira_issue_key:
            level, text = 'success', f'Feedback status updated to {new_status.title()}'
        else:
            transition_id = get_transition_id_for_status(
                issue_key=feedback.jira_issue_key,
                feedback_status=new_status
            )

            if transition_id == 'ALREADY_IN_STATUS':
                level, text = 'info', (
                    f'Feedback status updated to {new_status.title()}. '
                    f'JIRA issue ({feedback.jira_issue_key}) already in target status.'
                )
            elif transition_id == 'NO_BACKWARD_TRANSITION':
                level, text = 'warning', (
                    f'Feedback status updated to {new_status.title()}. '
                    f'JIRA issue ({feedback.jira_issue_key}) is in a final state (Done/Closed). '
                    f'Your JIRA workflow may not allow backward transitions. '
                    f'Please manually update the JIRA issue if needed.'
                )
            elif transition_id:
                success = transition_jira_issue(
                    issue_key=feedback.jira_issue_key,
                    transition_id=transition_id
                )
                if success:
                    level, text = 'success', (
                        f'Feedback and JIRA issue ({feedback.jira_issue_key}) '
                        f'status updated to {new_status.title()}'
                    )
                else:
                    level, text = 'warning', (
                        f'Feedback status updated to {new_status.title()}, '
                        f'but JIRA transition failed'
                    )
            else:
                level, text = 'warning', (
                    f'Feedback status updated to {new_status.title()}, but no valid '
                    f'transition found in JIRA. Check the JIRA workflow configuration.'
                )

    if _wants_json(request):
        return JsonResponse({
            'success': level != 'error',
            'level': level,
            'message': text,
            'status': feedback.status,
        }, status=200 if level != 'error' else 400)

    getattr(messages, level)(request, text)
    return _redirect_back(request)


@login_required
@user_passes_test(is_admin)
@require_http_methods(["POST"])
def admin_update_feedback_assignee(request, feedback_id):
    """
    Admin endpoint to update feedback assignee and sync to JIRA
    """
    feedback = get_object_or_404(Feedback, id=feedback_id)
    new_assignee_account_id = request.POST.get('assignee_account_id')

    if not new_assignee_account_id:
        level, text = 'error', 'Assignee is required'
    elif feedback.jira_issue_key:
        # This handles both JIRA and DB update in parallel
        result = assign_jira_issue_and_save(
            feedback_id=feedback_id,
            issue_key=feedback.jira_issue_key,
            assignee_account_id=new_assignee_account_id
        )

        if result.get('feedback_updated') and result.get('assignment_success'):
            level, text = 'success', (
                f'Assignee updated in JIRA and database for {feedback.jira_issue_key}'
            )
        elif result.get('feedback_updated'):
            level, text = 'warning', (
                f'Database updated but JIRA assignment failed: '
                f'{result.get("jira_error", "Unknown error")}'
            )
        elif result.get('assignment_success'):
            level, text = 'warning', (
                f'JIRA updated but database update failed: '
                f'{result.get("db_error", "Unknown error")}'
            )
        else:
            level, text = 'error', (
                f'Both JIRA and database update failed: {result.get("error", "Unknown error")}'
            )
    else:
        # No JIRA issue, just update locally
        feedback.jira_assignee_account_id = new_assignee_account_id
        feedback.save()
        level, text = 'success', 'Assignee updated successfully'

    if _wants_json(request):
        return JsonResponse({
            'success': level != 'error',
            'level': level,
            'message': text,
        }, status=200 if level != 'error' else 400)

    getattr(messages, level)(request, text)
    return _redirect_back(request)


@login_required
@user_passes_test(is_admin)
@require_http_methods(["POST"])
def admin_delete_feedback(request, feedback_id):
    """
    Admin endpoint to delete feedback
    """
    feedback = get_object_or_404(Feedback, id=feedback_id)
    feedback.delete()

    if _wants_json(request):
        return JsonResponse({
            'success': True,
            'level': 'success',
            'message': 'Feedback deleted successfully',
        })

    messages.success(request, 'Feedback deleted successfully')
    return _redirect_back(request)
