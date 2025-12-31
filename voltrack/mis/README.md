# MIS (Management Information System) Module

## Overview
The MIS module is designed to manage daily operational logs for vehicle fleet management. It supports both Excel file uploads (bulk import) and manual entry through a web form.

## Features
- ✅ **Excel File Upload**: Upload multiple log entries at once
- ✅ **Manual Entry Form**: Add individual log entries through a web interface
- ✅ **View & Edit**: View detailed information and edit existing entries
- ✅ **Delete**: Remove log entries
- ✅ **Django Admin**: Full CRUD operations through Django admin panel
- ✅ **Import/Export**: Export data to Excel/CSV using django-import-export

## Excel File Format

### Required Columns
The Excel file should have the following columns (exact names):

| Column Name | Description | Type | Required |
|------------|-------------|------|----------|
| Log Date | Date of the log entry | Date | Yes |
| Driver Id | Driver identification number | Text | No |
| LR | Lorry Receipt Number | Text | No |
| From | Starting location | Text | No |
| Trailer No. | Trailer identification number | Text | No |
| Horse No. | Horse/Truck identification number | Text | No |
| Trailer OEM | Original Equipment Manufacturer | Text | No |
| Delivery No. | Delivery reference number | Text | No |
| Tonnage Load | Load weight in tonnes | Number | No |
| Toll paid (Manawar to Jhulwania) | Toll amount in rupees | Number | No |
| Driver Id(Jhulwania) | Driver ID at Jhulwania | Text | No |
| Trailer No.(Jhulwania) | Trailer number at Jhulwania | Text | No |
| Horse No(Jhulwania) | Horse number at Jhulwania | Text | No |
| Toll paid(Jhulwania to Dhule) | Toll amount in rupees | Number | No |
| Tonnage Unload | Unload weight in tonnes | Number | No |
| Maintanance | Maintenance notes or issues | Text | No |

### Sample Excel Data
```
Log Date       | Driver Id | LR     | From      | Trailer No. | Horse No. | ...
2025-12-05    | DRV001   | LR123  | Manawar   | TRL001     | HRS001   | ...
2025-12-04    | DRV002   | LR124  | Dhar      | TRL002     | HRS002   | ...
```

## Usage

### 1. Access the MIS Dashboard
Navigate to: `/mis/` or click "MIS (Daily Logs)" in the sidebar

### 2. Upload Excel File
1. Click on the file input in the "Upload Excel File" card
2. Select your Excel file (.xlsx or .xls)
3. Click "Upload Excel File"
4. The system will validate and import the data
5. Success/error messages will be displayed

### 3. Manual Entry
1. Click "Create New Entry" button
2. Fill in the form fields
3. Click "Save Entry"

### 4. View/Edit Logs
1. Click the eye icon to view details
2. Click the edit icon to modify an entry
3. Click delete button to remove an entry (requires confirmation)

## Database Schema

### DailyLog Model
- **log_date**: DateField - Date of the log entry
- **driver_id**: CharField - Driver identification
- **lr**: CharField - Lorry Receipt number
- **from_location**: CharField - Starting location
- **trailer_no**: CharField - Trailer identification
- **horse_no**: CharField - Horse/Truck identification
- **trailer_oem**: CharField - Trailer OEM
- **delivery_no**: CharField - Delivery reference
- **tonnage_load**: DecimalField - Load weight
- **toll_paid_manawar_jhulwania**: DecimalField - Toll amount
- **driver_id_jhulwania**: CharField - Driver at Jhulwania
- **trailer_no_jhulwania**: CharField - Trailer at Jhulwania
- **horse_no_jhulwania**: CharField - Horse at Jhulwania
- **toll_paid_jhulwania_dhule**: DecimalField - Toll amount
- **tonnage_unload**: DecimalField - Unload weight
- **maintenance**: TextField - Maintenance notes
- **created_by**: ForeignKey(User) - User who created the entry
- **created_at**: DateTimeField - Creation timestamp
- **updated_at**: DateTimeField - Last update timestamp

## API Endpoints

| URL | Method | Description |
|-----|--------|-------------|
| `/mis/` | GET | MIS Dashboard |
| `/mis/upload/` | POST | Upload Excel file |
| `/mis/manual/` | GET/POST | Manual entry form |
| `/mis/log/<id>/` | GET | View log details |
| `/mis/log/<id>/edit/` | GET/POST | Edit log entry |
| `/mis/log/<id>/delete/` | POST | Delete log entry |

## Permissions
All MIS views require user authentication (`@login_required` decorator).

## Error Handling
- Invalid file formats are rejected
- Missing required columns show error messages
- Data validation ensures data integrity
- Bulk upload shows summary of successful/failed rows

## Future Enhancements
- [ ] Export filtered data to Excel
- [ ] Advanced search and filtering
- [ ] Data analytics and reporting
- [ ] Integration with Vehicle Master
- [ ] Automated data validation rules
- [ ] Bulk edit functionality
