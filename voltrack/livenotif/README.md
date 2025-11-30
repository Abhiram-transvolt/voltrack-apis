# Live Event Notification System

A real-time event notification system for Voltrack with three severity levels, built on an event-based architecture.

## Architecture

### Three-Table Structure

**1. EventType (Master Definitions)**
- Stores reusable event type definitions
- Fields: `event_id`, `event_name`, `event_description`, `severity`, `icon`
- Example: EVT-101 "Critical System Alert"

**2. Event (Occurrences)**
- Stores actual event instances/occurrences
- Fields: `id`, `event_type`, `created_at`, `is_active`
- Links to EventType via foreign key

**3. EventLog (Action Tracking)**
- Logs user interactions with events
- Fields: `event`, `user`, `action`, `timestamp`, `notes`
- Tracks "ignored" or "action" clicks

## Features

✅ **Three severity levels:**
- 🚨 **High** (Red) - Critical alerts requiring immediate action
- ⚠️ **Medium** (Amber) - Warnings needing attention  
- ℹ️ **Normal** (Blue) - Informational messages (auto-dismiss in 15s)

✅ **Smooth animations** - Slide-in from right with fade
✅ **User interaction logging** - Tracks ignore/action clicks
✅ **Auto-polling** - Fetches new toasts every 10 seconds
✅ **Persistent storage** - Uses Django models (Toast, ToastLog)

## Setup

### 1. Run Migrations
```bash
cd voltrack
python manage.py makemigrations livenotif
python manage.py migrate
```

### 2. Create Event Types
```python
# Option A: Via Django shell
python manage.py shell

from livenotif.models import EventType

EventType.objects.create(
    event_id='EVT-101',
    event_name='Critical System Alert',
    event_description='System error detected!',
    severity='high',
    icon='🚨'
)

# Option B: Via helper function
from livenotif.utils import create_event_type

create_event_type(
    event_id='EVT-102',
    event_name='Session Warning',
    event_description='Session expiring soon',
    severity='medium',
    icon='⚠️'
)
```

### 3. Access the System

**Test Page:** `/livenotif/test/`
**API Endpoints:**
- GET `/livenotif/api/toasts/` - Fetch active toasts
- POST `/livenotif/api/log/` - Log user action

## Usage

### Method 1: Quick Push (Auto-creates Event Type)

```python
from livenotif.utils import push_toast

# Creates event type and event instance in one call
push_toast(
    title="Vehicle Alert",
    message="Vehicle ABC-123 requires maintenance",
    severity="medium",
    icon="⚠️",
    event_id="EVT-104"  # Optional: specify custom ID
)
```

### Method 2: Define Event Type Once, Trigger Multiple Times

```python
from livenotif.utils import create_event_type, trigger_event

# Step 1: Define the event type (do this once)
create_event_type(
    event_id='EVT-105',
    event_name='Battery Low',
    event_description='Vehicle battery below 20%',
    severity='medium',
    icon='🔋'
)

# Step 2: Trigger it whenever needed (multiple times)
trigger_event('EVT-105')  # Creates new event instance
trigger_event('EVT-105')  # Creates another instance
```

### Method 3: Direct Model Usage

```python
from livenotif.models import EventType, Event

# Create event type
event_type = EventType.objects.create(
    event_id='EVT-106',
    event_name='Engine Overheat',
    event_description='Temperature exceeded safe limits',
    severity='high',
    icon='🔥'
)

# Trigger event
Event.objects.create(
    event_type=event_type,
    is_active=True
)
```

### From Browser Console

```javascript
// Test individual severities
liveToastManager.triggerTestToast('high')
liveToastManager.triggerTestToast('medium')
liveToastManager.triggerTestToast('normal')
```

### From Django Admin

1. Go to `/admin/`
2. Navigate to **Livenotif > Toasts**
3. Add new toast with:
   - Title
   - Message
   - Severity (high/medium/normal)
   - Icon (emoji)
   - Is Active (checked)

## How It Works

1. **Backend:** Toast model stores notifications in database
2. **Frontend:** JavaScript polls `/livenotif/api/toasts/` every 10 seconds
3. **Display:** New toasts slide in from bottom-right
4. **User Action:** Click "Ignore" or "Action" → logs to ToastLog → marks toast inactive
5. **Auto-dismiss:** Normal severity toasts auto-dismiss after 15 seconds

## File Structure

```
livenotif/
├── models.py              # Toast & ToastLog models
├── views.py               # API views (get_active_toasts, log_toast_action, test_toasts)
├── urls.py                # URL patterns
├── admin.py               # Admin registration
├── templates/
│   └── livenotif/
│       ├── base.html      # Toast container + JavaScript
│       └── test.html      # Test page
└── README.md              # This file
```

## Customization

### Change Poll Interval
Edit `livenotif/templates/livenotif/base.html`:
```javascript
this.pollInterval = 10000; // milliseconds (10s)
```

### Change Auto-Dismiss Time
```javascript
if (toast.severity === 'normal') {
    setTimeout(() => this.handleIgnore(toast.id), 15000); // 15 seconds
}
```

### Add Custom Actions
Modify `handleAction()` in `base.html`:
```javascript
async handleAction(toastId) {
    await this.logAction(toastId, 'action');
    this.dismissToast(toastId);
    
    // Add your custom logic here
    window.location.href = '/custom-action-page/';
}
```

## Testing

1. Visit `/livenotif/test/`
2. Click "Trigger" buttons for each severity
3. Watch toasts appear in bottom-right corner
4. Click "Ignore" or "Action"
5. Check Django admin > Toast Logs to see logged actions

## Troubleshooting

**Toasts not appearing?**
- Check browser console for errors
- Verify `livenotif` is in `INSTALLED_APPS`
- Ensure migrations are run
- Check that toasts have `is_active=True`

**Polling not working?**
- Check `/livenotif/api/toasts/` returns JSON
- Verify user is logged in
- Check browser network tab for API calls

## Integration

The toast system is automatically included in all pages using `dashboard/base/base.html` via:
```django
{% include 'livenotif/base.html' %}
```

No additional setup needed for new pages!
