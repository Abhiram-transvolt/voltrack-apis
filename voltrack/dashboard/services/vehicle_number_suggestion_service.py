from django.db.models import Q
from ..models import Vehicle


class VehicleNumberSuggestionService:
    """Service to provide vehicle registration number suggestions based on project and search query"""
    
    @staticmethod
    def get_suggestions(search_query, project_name, limit=10):
        """
        Get vehicle registration number suggestions based on search query and project.
        Optimized for speed: prioritizes prefix matches, then includes contains matches.
        
        Args:
            search_query (str): Partial registration number to search for (searches anywhere in the number)
            project_name (str): Active project name to filter vehicles
            limit (int): Maximum number of suggestions to return (default: 10)
            
        Returns:
            list: List of registration numbers matching the criteria
        """
        if not search_query or not project_name:
            return []
        
        search_query = search_query.strip().upper()
        
        # Hybrid approach: prefix matches (fast with index) + contains matches
        # 1. First try prefix matches (uses database index, very fast)
        prefix_vehicles = Vehicle.objects.filter(
            project_name=project_name,
            registration_number__istartswith=search_query
        ).values_list('registration_number', flat=True)[:limit]
        
        prefix_list = list(prefix_vehicles)
        
        # If we have enough results from prefix, return them
        if len(prefix_list) >= limit:
            return prefix_list
        
        # Otherwise, supplement with contains matches (excluding already found prefixes)
        remaining_limit = limit - len(prefix_list)
        contains_vehicles = Vehicle.objects.filter(
            project_name=project_name,
            registration_number__icontains=search_query
        ).exclude(
            registration_number__in=prefix_list
        ).values_list('registration_number', flat=True)[:remaining_limit]
        
        return prefix_list + list(contains_vehicles)
    
    @staticmethod
    def get_enriched_suggestions(search_query, project_name, limit=10):
        """
        Like get_suggestions, but returns rich objects for the tear-sheet search:
        Registration Number, VIN, Fleet, Model, Vehicle Type and last-updated date.

        Matches the search term anywhere in the registration number, VIN
        (chassis number) or fleet/company name. Prefix matches on the
        registration number are surfaced first so the most likely target leads.

        Args:
            search_query (str): Partial identifier (reg / VIN / fleet)
            project_name (str): Active project name to scope the search
            limit (int): Maximum rows to return

        Returns:
            list[dict]: enriched suggestion rows
        """
        if not search_query or not project_name:
            return []

        search_query = search_query.strip().upper()

        base = Vehicle.objects.filter(project_name=project_name).select_related("model")
        match = (
            Q(registration_number__icontains=search_query)
            | Q(chassis_number__icontains=search_query)
            | Q(company_name__icontains=search_query)
        )

        # Order prefix matches on the registration number first, then the rest.
        rows = list(
            base.filter(match)
            .order_by("registration_number")[: max(limit * 3, limit)]
        )
        rows.sort(
            key=lambda v: (
                0 if (v.registration_number or "").upper().startswith(search_query) else 1,
                v.registration_number or "",
            )
        )

        out = []
        for v in rows[:limit]:
            model_name = None
            try:
                model_name = v.model.name if v.model and hasattr(v.model, "name") else None
            except Exception:
                model_name = None
            out.append({
                "registration_number": v.registration_number,
                "vin": v.chassis_number or None,
                "fleet": v.company_name or None,
                "model": model_name,
                "vehicle_type": v.vehicle_type or None,
                "status": (v.vehicle_category or None),
                "last_updated": v.updated_date.strftime("%Y-%m-%d %H:%M") if v.updated_date else None,
            })
        return out

    @staticmethod
    def get_global_suggestions(search_query, allowed_projects=None, limit=10):
        """
        Search vehicles across every project (or a restricted set) for the
        global tear-sheet search box. Each registration number is unique, so a
        match resolves to exactly one vehicle and its owning project.

        Args:
            search_query (str): Partial registration / VIN to search for.
            allowed_projects (list[str] | None): Restrict results to these
                project names. None means no restriction (e.g. superuser).
            limit (int): Maximum rows to return.

        Returns:
            list[dict]: rows with registration_number, project_name and fleet.
        """
        if not search_query:
            return []

        search_query = search_query.strip().upper()

        qs = Vehicle.objects.all()
        if allowed_projects is not None:
            qs = qs.filter(project_name__in=allowed_projects)

        # Match the registration number only — searching VIN/chassis here would
        # surface vehicles whose registration does not contain the query, which
        # is confusing for a registration-number box.
        rows = list(
            qs.filter(registration_number__icontains=search_query)
            .order_by("registration_number")[: max(limit * 3, limit)]
        )
        # Surface prefix matches on the registration number first.
        rows.sort(
            key=lambda v: (
                0 if (v.registration_number or "").upper().startswith(search_query) else 1,
                v.registration_number or "",
            )
        )

        return [
            {
                "registration_number": v.registration_number,
                "project_name": v.project_name,
                "fleet": v.company_name or None,
            }
            for v in rows[:limit]
        ]

    @staticmethod
    def get_all_project_vehicles(project_name):
        """
        Get all vehicle registration numbers for a specific project.
        Useful for initial dropdown population or admin purposes.
        
        Args:
            project_name (str): Active project name
            
        Returns:
            list: All registration numbers for the project
        """
        if not project_name:
            return []
        
        vehicles = Vehicle.objects.filter(
            project_name=project_name
        ).values_list('registration_number', flat=True).distinct()
        
        return list(vehicles)
    
    @staticmethod
    def validate_vehicle_exists(registration_number, project_name):
        """
        Validate if a vehicle exists in the active project.
        
        Args:
            registration_number (str): Vehicle registration number
            project_name (str): Active project name
            
        Returns:
            bool: True if vehicle exists in project, False otherwise
        """
        if not registration_number or not project_name:
            return False
        
        return Vehicle.objects.filter(
            registration_number=registration_number.upper(),
            project_name=project_name
        ).exists()
