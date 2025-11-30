# LiveTracker Roster - Complete Navigation Flow

## Application Structure

```
┌──────────────────────────────────────────────────────────────────┐
│                     VOLTRACK DASHBOARD                           │
│                   (Main Application Base)                        │
│                                                                  │
│  ┌────────────────┐  ┌────────────────────────────────────────┐ │
│  │   SIDEBAR      │  │         MAIN CONTENT AREA              │ │
│  │                │  │                                        │ │
│  │  • Dashboard   │  │  [Breadcrumbs]                         │ │
│  │  • Battery     │  │                                        │ │
│  │  • Vehicles    │  │  ┌──────────────────────────────────┐ │ │
│  │  • Reports     │  │  │                                  │ │ │
│  │  • IPLT        │  │  │    Page Content                  │ │ │
│  │    Livetracker │  │  │                                  │ │ │
│  │  ► LiveTracker │  │  │                                  │ │ │
│  │    Roster      │  │  │                                  │ │ │
│  │  • Feedback    │  │  └──────────────────────────────────┘ │ │
│  │  • Bug Report  │  │                                        │ │
│  │  • Revision    │  │                                        │ │
│  │  • Vehicle     │  │                                        │ │
│  │    Type Master │  │                                        │ │
│  └────────────────┘  └────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────────┘
```

---

## Roster Module Flow

### 1. Entry Point: Sidebar Click

```
User clicks "LiveTracker Roster" in sidebar
    ↓
Navigates to: /roster/
    ↓
Lands on: Assignments Page
```

---

### 2. Roster Pages Layout

```
┌──────────────────────────────────────────────────────────────────┐
│  NAVBAR (Dashboard navbar - persistent)                          │
├──────────────────────────────────────────────────────────────────┤
│                                                                  │
│ ┌─────────┐                                                      │
│ │SIDEBAR  │   ┌─────────────────────────────────────────────┐  │
│ │         │   │  Breadcrumb:                                 │  │
│ │Dashboard│   │  Dashboard > LiveTracker Roster > [Page]     │  │
│ │Battery  │   ├─────────────────────────────────────────────┤  │
│ │Vehicles │   │  ┌─────────────────────────────────────────┐│  │
│ │Reports  │   │  │ TAB NAVIGATION                          ││  │
│ │IPLT     │   │  │ [Assignments] [Drivers] [Vehicles]      ││  │
│ │▶ Roster │   │  └─────────────────────────────────────────┘│  │
│ │Feedback │   │                                             │  │
│ │Bug Rpt  │   │  ┌─────────────────────────────────────────┐│  │
│ │Revision │   │  │                                         ││  │
│ │Vehicle  │   │  │     PAGE CONTENT                        ││  │
│ │Master   │   │  │                                         ││  │
│ └─────────┘   │  │  • Forms                                ││  │
│               │  │  • Tables                               ││  │
│               │  │  • Data                                 ││  │
│               │  │                                         ││  │
│               │  └─────────────────────────────────────────┘│  │
│               └─────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────┘
```

---

## Page-by-Page Navigation

### Page 1: Assignments (/roster/)

```
┌─────────────────────────────────────────────────────────────┐
│ Breadcrumb: Dashboard > LiveTracker Roster                  │
├─────────────────────────────────────────────────────────────┤
│ Tabs: [●Assignments] [○Drivers] [○Vehicles]                │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│ ┌─ New Assignment Form ────────────────────────────────┐   │
│ │ Truck Number*   Trolley Number   Driver*             │   │
│ │ [_________]    [___________]    [_______]  [Create]  │   │
│ └───────────────────────────────────────────────────────┘   │
│                                                             │
│ ┌─ Recent Assignments ──────────────────────────────────┐  │
│ │                                     [Search: _______]  │  │
│ │ ┌──────┬─────────┬────────┬──────┬───────┬──────┐   │  │
│ │ │Truck │Trolley  │Driver  │Code  │Phone  │Date  │   │  │
│ │ ├──────┼─────────┼────────┼──────┼───────┼──────┤   │  │
│ │ │TN001 │TR-123   │John    │D001  │12345  │Today │   │  │
│ │ │TN002 │—        │Mike    │D002  │67890  │Today │   │  │
│ │ └──────┴─────────┴────────┴──────┴───────┴──────┘   │  │
│ └───────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────┘
```

**Features:**
- Create new assignments with autocomplete
- Search and filter assignments
- View assignment history
- Real-time validation

---

### Page 2: Drivers (/roster/drivers/)

```
┌─────────────────────────────────────────────────────────────┐
│ Breadcrumb: Dashboard > LiveTracker Roster                  │
├─────────────────────────────────────────────────────────────┤
│ Tabs: [○Assignments] [●Drivers] [○Vehicles]                │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│ ┌─ Add New Driver ──────────────────────────────────────┐  │
│ │ Code*     Name*        Phone*      [Add Driver]        │  │
│ │ [____]   [_______]    [_______]                        │  │
│ └───────────────────────────────────────────────────────┘  │
│                                                             │
│ ┌─ Driver List ─────────────────────────────────────────┐  │
│ │                                     [Search: _______]  │  │
│ │ ┌──────┬───────────┬───────┬────────┬────────┐        │  │
│ │ │Code  │Name       │Phone  │Status  │Actions │        │  │
│ │ ├──────┼───────────┼───────┼────────┼────────┤        │  │
│ │ │D001  │John Doe   │12345  │Active  │[Edit]  │        │  │
│ │ │D002  │Mike Smith │67890  │Inactive│[Edit]  │        │  │
│ │ └──────┴───────────┴───────┴────────┴────────┘        │  │
│ └───────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────┘
```

**Features:**
- Add new drivers
- Edit driver information
- Toggle active/inactive status
- Search drivers
- View driver details

---

### Page 3: Edit Driver (/roster/drivers/<id>/edit/)

```
┌─────────────────────────────────────────────────────────────┐
│ Breadcrumb: Dashboard > LiveTracker Roster > Edit Driver    │
├─────────────────────────────────────────────────────────────┤
│ Tabs: [○Assignments] [●Drivers] [○Vehicles]                │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│ ┌─ Edit Driver: D001 - John Doe ────────────────────────┐  │
│ │                                                        │  │
│ │  Employee Code*   Employee Name*                      │  │
│ │  [D001________]   [John Doe____________]              │  │
│ │                                                        │  │
│ │  Phone Number*    Alternate Phone                     │  │
│ │  [1234567890__]   [__________________]                │  │
│ │                                                        │  │
│ │  Employee Type*   Address                             │  │
│ │  [Driver______]   [_____________________]             │  │
│ │                                                        │  │
│ │  City             State         PIN                   │  │
│ │  [_________]      [_______]     [______]              │  │
│ │                                                        │  │
│ │  [Cancel]  [Save Changes]                             │  │
│ └────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────┘
```

---

### Page 4: Vehicles (/roster/transport/)

```
┌─────────────────────────────────────────────────────────────┐
│ Breadcrumb: Dashboard > LiveTracker Roster                  │
├─────────────────────────────────────────────────────────────┤
│ Tabs: [○Assignments] [○Drivers] [●Vehicles]                │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│ ┌─ Add Horse ───────────────────────────────────────────┐  │
│ │ Horse Number*  Horse Name  [Add Horse]                │  │
│ │ [__________]   [________]                              │  │
│ └───────────────────────────────────────────────────────┘  │
│                                                             │
│ ┌─ Horse List ──────────────────────────────────────────┐  │
│ │ • TN001                                                │  │
│ │ • TN002                                                │  │
│ │ • TN003                                                │  │
│ └───────────────────────────────────────────────────────┘  │
│                                                             │
│ ┌─ Add Trolley ─────────────────────────────────────────┐  │
│ │ Trolley Number*  Trolley Name  [Add Trolley]          │  │
│ │ [___________]    [_________]                           │  │
│ └───────────────────────────────────────────────────────┘  │
│                                                             │
│ ┌─ Trolley List ────────────────────────────────────────┐  │
│ │ • TR-001                                               │  │
│ │ • TR-002                                               │  │
│ │ • TR-003                                               │  │
│ └───────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────┘
```

**Features:**
- Add horses (trucks/prime movers)
- Add trolleys (trailers)
- Manage transport inventory
- Quick search functionality

---

## User Workflows

### Workflow 1: Create New Assignment

```
1. User clicks "LiveTracker Roster" in sidebar
   ↓
2. Lands on Assignments page
   ↓
3. Fills in assignment form:
   - Truck Number (autocomplete)
   - Trolley Number (autocomplete, optional)
   - Driver (autocomplete)
   ↓
4. Clicks "Create" button
   ↓
5. Assignment saved and appears in table
   ↓
6. Success toast notification shown
```

### Workflow 2: Manage Drivers

```
1. User on Roster module
   ↓
2. Clicks "Drivers" tab
   ↓
3. Views driver list
   ↓
4. Options:
   a) Add new driver → Fill form → Submit
   b) Edit driver → Edit Driver page → Update → Save
   c) Toggle status → Click toggle → Confirm
   d) Search driver → Type in search box → View results
```

### Workflow 3: Manage Vehicles

```
1. User on Roster module
   ↓
2. Clicks "Vehicles" tab
   ↓
3. Views horses and trolleys
   ↓
4. Options:
   a) Add horse → Fill form → Submit
   b) Add trolley → Fill form → Submit
   c) View inventory lists
```

---

## Integration Points

### With Dashboard
- ✅ Shares navbar and sidebar
- ✅ Consistent breadcrumb structure
- ✅ Same toast notification system
- ✅ Unified authentication

### With LiveTracker
- 🔄 Can link assignments to tracked vehicles
- 🔄 Driver information syncs
- 🔄 Vehicle roster used for tracking

### Standalone Capabilities
- ✅ Fully functional without other modules
- ✅ Independent data management
- ✅ Complete CRUD operations

---

## Key Features Summary

| Feature | Description |
|---------|-------------|
| **Autocomplete** | Smart search for trucks, trolleys, and drivers |
| **Real-time Search** | Filter assignments instantly |
| **Tab Navigation** | Quick switching between sections |
| **Breadcrumbs** | Always know where you are |
| **Responsive** | Works on mobile, tablet, desktop |
| **Toast Notifications** | Success/error messages |
| **Form Validation** | Client and server-side |
| **Active States** | Visual feedback for current page |

---

## Access Control

```
Dashboard
  └─ LiveTracker Roster (requires authentication)
       ├─ Assignments (all authenticated users)
       ├─ Drivers (all authenticated users)
       │    └─ Edit Driver (all authenticated users)
       └─ Vehicles (all authenticated users)
```

---

## Technical Stack

- **Backend:** Django views
- **Frontend:** Tailwind CSS + Lucide Icons
- **AJAX:** Vanilla JavaScript (fetch API)
- **Forms:** Django forms with CSRF protection
- **Responsive:** Mobile-first design
- **Icons:** Lucide icon library
- **Notifications:** Toastr.js
