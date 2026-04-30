"""
Battery Energy Consumption Comparison View
===========================================
Displays side-by-side comparison of CMS vs BMS energy consumption data.
"""

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from datetime import datetime, timedelta, date
import json
import logging
import pandas as pd

from ..services.energy_comparison_service import EnergyComparisonService

logger = logging.getLogger(__name__)


@login_required
def battery_energy_comparison(request):
    """
    View for displaying CMS vs BMS energy consumption comparison.
    
    Allows user to select date range and optional vehicle number,
    then displays comparison metrics and charts.
    """
    
    context = {
        'title': 'CMS vs BMS Energy Consumption Comparison',
        'comparison_data': None,
        'errors': []
    }
    
    # Get form parameters
    if request.method == 'POST' or request.GET:
        try:
            # Parse date range from request
            if request.method == 'POST':
                start_date_str = request.POST.get('start_date')
                end_date_str = request.POST.get('end_date')
                vehicle_no = request.POST.get('vehicle_no', '').strip() or None
            else:
                start_date_str = request.GET.get('start_date')
                end_date_str = request.GET.get('end_date')
                vehicle_no = request.GET.get('vehicle_no', '').strip() or None
            
            # Default to last 7 days if not provided
            if not start_date_str or not end_date_str:
                end_date = date.today()
                start_date = end_date - timedelta(days=7)
            else:
                try:
                    start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                    end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
                except ValueError:
                    end_date = date.today()
                    start_date = end_date - timedelta(days=7)
                    context['errors'].append('Invalid date format. Using last 7 days.')
            
            context['start_date'] = start_date
            context['end_date'] = end_date
            context['vehicle_no'] = vehicle_no
            
            logger.info(f"Fetching comparison for {start_date} to {end_date}, vehicle: {vehicle_no or 'all'}")
            
            # Fetch comparison data
            comparison_data = EnergyComparisonService.fetch_comparison_data(
                start_date=start_date,
                end_date=end_date,
                vehicle_no=vehicle_no,
                vehicle_master_df=None  # Could load vehicle master data here
            )
            
            if comparison_data.get('errors'):
                context['errors'].extend(comparison_data['errors'])
                # Add helpful message if no data was fetched
                if comparison_data.get('cms_data', pd.DataFrame()).empty and comparison_data.get('bms_data', pd.DataFrame()).empty:
                    context['errors'].append('Unable to fetch comparison data. Please check date range and try again.')
            
            # Process data for display
            context['comparison_data'] = {
                'summary': comparison_data.get('summary', {}),
                'discrepancies': comparison_data.get('discrepancies', []),
                'comparison_table': _format_comparison_table(comparison_data.get('comparison')),
                'cms_table': _format_data_table(comparison_data.get('cms_data'), 'CMS'),
                'bms_table': _format_data_table(comparison_data.get('bms_data'), 'BMS'),
            }
            
        except Exception as e:
            logger.error(f"Error in battery_energy_comparison view: {e}")
            context['errors'].append(f"Error fetching comparison data: {str(e)}")
    else:
        # Set defaults for first load
        end_date = date.today()
        start_date = end_date - timedelta(days=7)
        context['start_date'] = start_date
        context['end_date'] = end_date
        context['vehicle_no'] = None
    
    return render(request, 'battery/battery_energy_comparison.html', context)


def _format_comparison_table(df):
    """Format comparison DataFrame for display in template."""
    if df is None or df.empty:
        return []
    
    try:
        rows = []
        for _, row in df.iterrows():
            rows.append({
                'vehicle_no': row.get('registration_number', ''),
                'cms_energy': _format_float(row.get('cms_energy_kwh')),
                'bms_energy': _format_float(row.get('bms_energy_kwh')),
                'cms_soc_per_kwh': _format_float(row.get('cms_soc_per_kwh'), decimals=4),
                'bms_soc_per_kwh': _format_float(row.get('bms_soc_per_kwh'), decimals=4),
                'soc_gain': _format_float(row.get('total_soc_gain'), decimals=1),
                'soc_discharge': _format_float(row.get('soc_discharge'), decimals=1),
                'discrepancy_flag': abs(row.get('energy_diff_percent', 0)) > 10 if pd.notna(row.get('energy_diff_percent')) else False
            })
        return rows
    except Exception as e:
        logger.error(f"Error formatting comparison table: {e}")
        return []


def _format_data_table(df, source):
    """Format data DataFrame for display."""
    if df is None or df.empty:
        return []
    
    try:
        rows = []
        for _, row in df.iterrows():
            if source == 'CMS':
                rows.append({
                    'vehicle_no': row.get('registration_number', ''),
                    'energy': _format_float(row.get('total_energy_kwh')),
                    'sessions': row.get('session_count', 0),
                })
            else:  # BMS
                rows.append({
                    'vehicle_no': row.get('registration_number', ''),
                    'energy': _format_float(row.get('total_energy_kwh')),
                    'soc_discharge': _format_float(row.get('soc_discharge'), decimals=1),
                    'battery_capacity': _format_float(row.get('battery_capacity_kwh')),
                    'avg_temp': _format_float(row.get('avg_temperature'), decimals=1),
                    'records': row.get('records_count', 0),
                })
        return rows
    except Exception as e:
        logger.error(f"Error formatting {source} table: {e}")
        return []


def _format_float(value, decimals=2):
    """Format float value for display."""
    if value is None or pd.isna(value):
        return '--'
    try:
        return f"{float(value):.{decimals}f}"
    except (ValueError, TypeError):
        return '--'


@login_required
def battery_energy_comparison_api(request):
    """
    API endpoint for fetching comparison data (for AJAX requests).
    """
    try:
        start_date_str = request.GET.get('start_date')
        end_date_str = request.GET.get('end_date')
        vehicle_no = request.GET.get('vehicle_no', '').strip() or None
        
        if not start_date_str or not end_date_str:
            return JsonResponse({'error': 'Missing date parameters'}, status=400)
        
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        
        comparison_data = EnergyComparisonService.fetch_comparison_data(
            start_date=start_date,
            end_date=end_date,
            vehicle_no=vehicle_no
        )
        
        return JsonResponse({
            'status': 'success',
            'summary': comparison_data.get('summary', {}),
            'discrepancies_count': len(comparison_data.get('discrepancies', [])),
            'errors': comparison_data.get('errors', [])
        })
        
    except Exception as e:
        logger.error(f"Error in API endpoint: {e}")
        return JsonResponse({'error': str(e)}, status=500)
