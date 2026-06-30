from typing import Any, Dict

from dashboard.models.vehicleTypeMaster.vehicleMaster import Vehicle


def get_vehicle_info(vehicle_number: str) -> Dict[str, Any]:
	if not vehicle_number:
		return {"success": False, "error": "vehicle_number is required"}

	vehicle = (
		Vehicle.objects.select_related("model", "model__vendor")
		.filter(registration_number__iexact=vehicle_number)
		.first()
	)

	if not vehicle:
		return {"success": False, "error": "Vehicle not found"}

	model = vehicle.model

	return {
		"success": True,
		"data": {
			"vehicle_number": vehicle.registration_number,
			"project": vehicle.project_name,
			"depot": vehicle.depot,
			"vehicle_type": vehicle.vehicle_type,
			"model": model.model_number if model else None,
		},
	}
