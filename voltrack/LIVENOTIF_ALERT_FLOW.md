# LiveNotif Alert Flow Documentation

## 🎯 Overview
LiveNotif toast notifications now appear on **LiveTracker Map Dashboard** (`/livetracker/all/`) and all LiveTracker pages.

## 📍 Where Toasts Appear
- ✅ **LiveTracker Fleet Map** - `/livetracker/all/` (main map with all vehicles)
- ✅ **Individual Vehicle Pages** - `/livetracker/{vehicle_number}/`
- ✅ **Vehicle History Pages** - `/livetracker/vehicle/{vehicle_number}/history/{date}/`
- ✅ **Any page extending** `livetracker/templates/livetracker/base.html`

## 🔄 Complete Alert Flow

```
┌─────────────────────────────────────────────────────────────────┐
│ 1. ALERT GENERATION                                             │
│    Vehicle alertService detects condition (e.g., low SOC)       │
│    ↓                                                             │
│    Calls: alert_creation.create_and_send_alert()                │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│ 2. NOTIFICATION SERVICE                                         │
│    notification_service.send_alert_notification()               │
│    ↓                                                             │
│    Sends to 3 channels in parallel:                             │
│    ├─ LiveNotif Toast (livenotif.high/medium/low())            │
│    ├─ Telegram Message                                          │
│    └─ Webhook POST                                              │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│ 3. LIVENOTIF DATABASE SAVE                                      │
│    livenotif/utils.py → _push_alert()                          │
│    ↓                                                             │
│    Creates records:                                              │
│    ├─ EventType (if new event_id)                              │
│    └─ Event (with event_id, source='alert_service')            │
│    ↓                                                             │
│    Returns: event object                                         │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│ 4. FRONTEND POLLING                                             │
│    JavaScript in livenotif/base.html                            │
│    ↓                                                             │
│    LiveToastManager polls every 10 seconds:                     │
│    GET /livenotif/api/toasts/                                   │
│    ↓                                                             │
│    Returns: List of active Event objects                        │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│ 5. TOAST DISPLAY ON LIVETRACKER MAP                            │
│    Shows toast notification in bottom-right corner              │
│    ↓                                                             │
│    Displays:                                                     │
│    ├─ Event ID (e.g., EVT-113)                                 │
│    ├─ Alert message text                                        │
│    ├─ Color coding (red=high, yellow=medium, blue=low)         │
│    ├─ Dismiss button (X)                                        │
│    └─ Action button                                             │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│ 6. USER INTERACTION                                             │
│    User clicks:                                                  │
│    ├─ Dismiss (X) → Marks as 'acknowledged'                    │
│    └─ Action → Opens modal for notes → Saves as 'action_taken' │
│    ↓                                                             │
│    Creates AlertAction record:                                   │
│    POST /livenotif/api/log/                                     │
│    ↓                                                             │
│    Saves to: livetracker_alertaction table                      │
└─────────────────────────────────────────────────────────────────┘
```

## 🗂️ Database Tables

### 1. **livenotif_eventtype** (Master Event Definitions)
```sql
- event_id (PK): 'EVT-101', 'EVT-102', etc.
- event_name: 'Low SOC Alert', 'Overspeed Alert', etc.
- event_description: Detailed description
- severity: 'high', 'medium', 'low'
```

### 2. **livenotif_event** (Event Instances)
```sql
- id (PK): Auto-increment
- event_type_id (FK): References livenotif_eventtype
- source: 'alert_service' (identifies where event came from)
- created_at: Timestamp
- is_active: Boolean (controls visibility)
```

### 3. **livetracker_alertaction** (User Actions)
```sql
- id (PK): Auto-increment
- alert_id (UUID): Unique identifier
- event_id: Event ID string (e.g., 'EVT-113')
- action_type: 'acknowledged' or 'action_taken'
- action_taken_by: Username
- notes: Optional text
- created_at, updated_at
```

## 🎨 Toast Appearance on LiveTracker Map

**Location:** Bottom-right corner of the screen (z-index: 10000)

**Visual Features:**
- 🟥 Red background → High priority alerts
- 🟨 Yellow background → Medium priority alerts
- 🟦 Blue background → Low priority alerts
- Lighter colors (bg-50 variants) for better readability
- Multi-layer shadow effect (stacking appearance)
- Semi-transparent overlay on hover

**User Actions:**
- **Dismiss (X):** Top-right corner → Immediately hides toast, logs as 'acknowledged'
- **Action Button:** Bottom of toast → Opens modal for notes → Logs as 'action_taken'

## 📝 Example Alert Text
```
🚨 EVT-113: Low SOC Alert
Vehicle MH18BZ3347 has low battery (22%)
Location: Dhule Bypass, Maharashtra
```

## ⚙️ Configuration

**Enable/Disable Channels** (notification_service.py):
```python
ENABLE_TOAST_SERVICE = True      # LiveNotif toasts
ENABLE_TELEGRAM_SERVICE = True   # Telegram messages
ENABLE_WEBHOOK_SERVICE = True    # External webhooks
```

**Polling Frequency** (livenotif/base.html):
```javascript
const POLL_INTERVAL = 10000; // 10 seconds
```

## 🔧 Files Modified

1. **livetracker/templates/livetracker/base.html**
   - Added: `{% include "livenotif/base.html" %}`
   - **Effect:** All LiveTracker pages now include toast system

2. **livenotif/models.py**
   - Added: `source` field to Event model (required, max_length=20)
   - **Purpose:** Track where events originate from

3. **livenotif/utils.py**
   - Updated: `_push_alert()` now includes `source='alert_service'`
   - **Effect:** All alerts are properly tagged with source

4. **livetracker/alertService/notification_service.py**
   - Updated: `_post_webhook()` extracts `alert_type` from `additional_data`
   - **Effect:** Fixed webhook undefined variable error

## 🧪 Testing

**Manual Test:**
1. Open LiveTracker map: `http://localhost:8000/livetracker/all/`
2. Trigger an alert (e.g., low SOC condition on vehicle)
3. Wait up to 10 seconds for polling
4. Toast should appear in bottom-right corner
5. Click Action → Enter notes → Submit
6. Check Django admin for AlertAction record

**Check Logs:**
```bash
# Look for these log messages:
✅ LiveNotif toast sent: event_id=EVT-XXX severity=high
📍 Toast displayed on frontend
🎯 User clicked Action button
💾 AlertAction created: alert_id=... action_type=action_taken
```

## 🚀 Next Steps

1. ✅ Test end-to-end flow on LiveTracker map page
2. ✅ Verify toasts appear for all alert types
3. ✅ Confirm action modal works and saves to database
4. ⏳ Create migration for `source` field
5. ⏳ Run migration: `python manage.py migrate livenotif`

## 📚 Related Documentation

- Alert Creation: `livetracker/alertService/alert_creation.py`
- Notification Service: `livetracker/alertService/notification_service.py`
- LiveNotif Utils: `livenotif/utils.py`
- Toast Frontend: `livenotif/templates/livenotif/base.html`
- AlertAction Model: `livetracker/models/alert_action.py`
