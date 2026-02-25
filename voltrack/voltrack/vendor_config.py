# ============================
# DYNAMIC VENDOR CONFIGURATION
# ============================
# This file provides completely configurable vendor settings for the battery dashboard
# NO MORE HARDCODING! All vendor settings are now fully dynamic and configurable.

# Vendor display name mappings - completely customizable
# If a vendor is not in this mapping, the system will automatically use 
# the first 2 uppercase letters of the vendor name as display name
VENDOR_DISPLAY_NAMES = {
    'intangles': 'IN',
    'iplt': 'IP',
    # Add more vendor display mappings as needed:
    # 'mahindra': 'MH',
    # 'tatamotors': 'TM',
    # 'ashokleyland': 'AL',
}

# Common vendor list for API discovery
# The system will try these vendors and automatically detect which ones have data
# API will return 404/empty for vendors that don't exist for a project
COMMON_VENDORS = ['intangles', 'iplt']

# ============================
# ENVIRONMENT VARIABLE OVERRIDES
# ============================
# You can override these settings via environment variables:
#
# VENDOR_DISPLAY_NAMES='{"intangles": "IN", "iplt": "IP", "newvendor": "NV"}'
# COMMON_VENDORS='["intangles", "iplt", "newvendor"]'
#
# This allows for complete runtime configuration without code changes!

# ============================
# HOW IT WORKS
# ============================
# 1. System queries API for all vendors in COMMON_VENDORS list
# 2. Only vendors with actual data are shown in the UI
# 3. Multi-vendor features only appear when multiple vendors have data
# 4. Display names come from VENDOR_DISPLAY_NAMES or auto-generated
# 5. Everything is project and date-range aware - no static assumptions!