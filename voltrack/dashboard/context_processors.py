"""
Dashboard context processors to make data available across all templates
"""


def depot_list(request):
    """
    Context processor to inject depot list into all templates.
    Makes the depots list available in all templates as {{ depots }}
    """
    depots = [
        "All",
        "MBMT",
        "UMT",
        "Dhar",
        "Dhule",
        "Pune",
        "Delhi",
        "Pitampur",
        "Baggad",
        "Indore",
    ]
    
    return {
        "depots": depots,
    }
