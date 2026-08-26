VENDOR_SPV_location={
    'intangles':['ULTRATECH','UMT','MBMT'],
    'iplt':['ULTRATECH'],
    'vecv':['VECV'],
    'eka':['NAGPUR'],
    'propel':['STAR_CEMENT'],
    'eim':['JM_BAXI','GTI'],
}

# Reverse mapping: SPV -> Vendor (for API calls)
SPV_VENDOR_MAP = {
    'ULTRATECH': 'intangles',  # Always intangles for ULTRATECH
    'UMT': 'intangles',
    'MBMT': 'intangles',
    'VECV': 'intangles',  # Add VECV
    'NAGPUR': 'eka',
    'STAR_CEMENT': 'propel',
    'JM_BAXI': 'eim',
    'GTI': 'eim',
    "ULTRATECH": "intangles",
    "NAGPUR": "eka",
    "MBMT": "intangles",
    "UMT": "intangles",
    "VECV": "intangles",  # Add VECV
}
