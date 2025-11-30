// ===================================================
// map.js - LiveTracker Vehicle Map Manager
// ===================================================
// Features:
// - Real-time vehicle plotting with markers and trails
// - Smart state-aware vehicle cards (Charging/Moving/Stopped)
// - Quick analytics panel with comprehensive vehicle data
// - Sidebar search and filtering
// - Geofence visibility controls
// - Interactive hover popups and click handlers
// ===================================================

import { fetchAllVehicles } from './api_handler.js';
import { addGeofences } from './geofence.js';


// =======================
// 1️⃣ GLOBAL ELEMENTS
// =======================
// Note: Loading overlay is now in base.html template
// Use window.showLoading() and window.hideLoading() functions

// Helper function to show/hide loading with custom message
function toggleLoading(show = true, message = 'Loading vehicle data...') {
  if (show) {
    window.showLoading?.(message);
  } else {
    window.hideLoading?.();
  }
  console.log(show ? `🌀 Showing loading: ${message}` : '✅ Hiding loading.');
}

// Export for compatibility
export const showSpinner = toggleLoading;

// =======================
// 2️⃣ MAP + SEARCH BAR SETUP
// =======================
const mapEl = document.getElementById('map');
const refreshBtn = document.getElementById('refreshBtn');

let map, markers = {}, polylines = {}, allVehicles = [];
let sidebarSearchInput;
let geofenceLayerGroup = null; // To manage geofence visibility

// Check if we're on a vehicle-specific page (not the main fleet view)
const isVehiclePage = window.location.pathname.match(/\/livetracker\/[^\/]+\/?$/);

// Skip map initialization if on vehicle page (vehicle_playback.js will handle it)
if (mapEl && !isVehiclePage) {
  console.log('🗺️ Initializing main fleet map...');

  // Reverse geocode helper using Django backend proxy (solves CORS issues)
  async function fetchReverseGeocode(lat, lng) {
    try {
      // Validate coordinates
      if (typeof lat !== 'number' || typeof lng !== 'number') {
        console.error('❌ Invalid coordinate types:', typeof lat, typeof lng);
        return null;
      }
      
      if (isNaN(lat) || isNaN(lng)) {
        console.error('❌ NaN coordinates:', lat, lng);
        return null;
      }
      
      if (lat < -90 || lat > 90 || lng < -180 || lng > 180) {
        console.error('❌ Coordinates out of range:', lat, lng);
        return null;
      }
      
      // Use Django backend proxy to avoid CORS issues
      const url = `/livetracker/api/geocode/?lat=${lat}&lon=${lng}`;
      console.log(`🌐 Fetching geocode via backend proxy: lat=${lat}, lon=${lng}`);
      
      const response = await fetch(url);
      
      if (!response.ok) {
        console.error(`❌ Geocoding HTTP error: ${response.status} ${response.statusText}`);
        
        // Handle specific error codes
        if (response.status === 429) {
          console.warn('⚠️ Rate limit exceeded - using fallback');
          return 'Location temporarily unavailable (rate limit)';
        }
        
        if (response.status === 503) {
          console.warn('⚠️ Geocoding service unavailable');
          return 'Location service unavailable';
        }
        
        return null;
      }
      
      const data = await response.json();
      console.log('📍 Geocoding response:', data);
      
      if (!data.success) {
        console.error('❌ Geocoding API error:', data.error);
        return 'Address unavailable';
      }
      
      return data.address || 'Address unavailable';
    } catch (error) {
      console.error('❌ Reverse geocoding error:', error);
      return 'Address unavailable';
    }
  }

  // Get sidebar search input
  sidebarSearchInput = document.getElementById('sidebarSearchInput');

  // =======================
  // 3️⃣ MAP SETUP
  // =======================
  map = L.map('map').setView([20.59, 78.96], 5);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; OpenStreetMap contributors'
  }).addTo(map);

  // =======================
  // 4️⃣ DYNAMIC ICON FUNCTIONS
  // =======================
  function getIconSize(zoom) {
    // Define minimum and maximum sizes
    const minSize = 35;
    const maxSize = 55;
    const scaleFactor = zoom / 14;
    const size = Math.max(minSize, Math.min(maxSize, minSize * scaleFactor));
    return [size, size];
  }

  /**
   * Determine arrow color based on direction (Dhar ↔ Dhule route)
   * Blue: Dhar to Dhule (generally southward, heading ~180°)
   * Green: Dhule to Dhar (generally northward, heading ~0° or 360°)
   */
  function getArrowColor(heading, latitude) {
    // Dhar approximate latitude: 22.6°N
    // Dhule approximate latitude: 21.0°N
    // If heading is between 90° and 270°, vehicle is going south (Dhar → Dhule) = Blue
    // If heading is between 270° and 90° (through 0°), vehicle is going north (Dhule → Dhar) = Green
    
    const normalizedHeading = ((heading % 360) + 360) % 360; // Normalize to 0-360
    
    if (normalizedHeading >= 90 && normalizedHeading <= 270) {
      return '#3b82f6'; // Blue - Dhar to Dhule (southward)
    } else {
      return '#10b981'; // Green - Dhule to Dhar (northward)
    }
  }

  function createBusIcon(zoom, heading = 0, latitude = 0) {
    const size = getIconSize(zoom);
    const color = getArrowColor(heading, latitude);

    return L.divIcon({
      className: "custom-bus-icon",
      html: `
      <div style="
        width: ${size[0]}px;
        height: ${size[1]}px;
        display: flex;
        align-items: center;
        justify-content: center;
        transform: rotate(${heading}deg);
        transition: transform 0.3s ease;
      ">
        <svg width="${size[0]}" height="${size[1]}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
          <!-- Arrow pointing up (will be rotated by heading) -->
          <path d="M12 2L12 22M12 2L6 8M12 2L18 8" 
                stroke="${color}" 
                stroke-width="2.5" 
                stroke-linecap="round" 
                stroke-linejoin="round"
                fill="none"/>
          <!-- Circle background for better visibility -->
          <circle cx="12" cy="12" r="10" fill="white" fill-opacity="0.9" stroke="${color}" stroke-width="1.5"/>
          <!-- Arrow on top -->
          <path d="M12 5L12 19M12 5L8 9M12 5L16 9" 
                stroke="${color}" 
                stroke-width="2.5" 
                stroke-linecap="round" 
                stroke-linejoin="round"
                fill="none"/>
        </svg>
      </div>
    `,
      iconSize: size,
      iconAnchor: [size[0] / 2, size[1] / 2],
      popupAnchor: [0, -size[1] / 2],
    });
  }


  // Add geofences to the map with layer group for easy toggle
  geofenceLayerGroup = L.layerGroup();
  addGeofences(map); // This will still add directly to map for now

  // Handle zoom changes to update marker sizes
  map.on('zoomend', () => {
    const currentZoom = map.getZoom();

    // Update all existing markers with new icon size, preserve heading and latitude
    Object.keys(markers).forEach(reg => {
      const marker = markers[reg];
      const heading = marker.heading || 0;
      const lat = marker.getLatLng().lat;
      marker.setIcon(createBusIcon(currentZoom, heading, lat));
    });
  });

  // Add geofence toggle functionality
  const geofenceToggleBtn = document.getElementById('geofenceToggle');
  let geofencesVisible = true;

  if (geofenceToggleBtn) {
    geofenceToggleBtn.addEventListener('click', () => {
      geofencesVisible = !geofencesVisible;

      // Find all geofence elements and toggle their visibility
      const geofenceElements = document.querySelectorAll('.geofence-marker, .geofence-circle, .geofence-polygon');
      geofenceElements.forEach(el => {
        if (geofencesVisible) {
          el.style.display = '';
          geofenceToggleBtn.innerHTML = `
            <i data-lucide="eye-off" class="w-3.5 h-3.5 md:w-4 md:h-4"></i>
            <span class="hidden sm:inline">Hide Geofences</span>
            <span class="sm:hidden">GF</span>
          `;
          geofenceToggleBtn.classList.add('bg-green-100');
        } else {
          el.style.display = 'none';
          geofenceToggleBtn.innerHTML = `
            <i data-lucide="eye" class="w-3.5 h-3.5 md:w-4 md:h-4"></i>
            <span class="hidden sm:inline">Show Geofences</span>
            <span class="sm:hidden">GF</span>
          `;
          geofenceToggleBtn.classList.remove('bg-green-100');
        }
      });

      // Also toggle SVG paths for circles and polygons
      const svgPaths = map.getPane('overlayPane').querySelectorAll('path.geofence-circle, path.geofence-polygon');
      svgPaths.forEach(path => {
        path.style.display = geofencesVisible ? '' : 'none';
      });

      // Recreate icons
      if (typeof lucide !== 'undefined') lucide.createIcons();
    });
  }

  // Mobile menu toggle functionality
  const mobileMenuToggle = document.getElementById('mobileMenuToggle');
  const closeMobileSidebar = document.getElementById('closeMobileSidebar');
  const mobileSidebar = document.getElementById('mobileSidebar');

  if (mobileMenuToggle) {
    mobileMenuToggle.addEventListener('click', () => {
      if (mobileSidebar) {
        mobileSidebar.classList.remove('hidden');
        // Trigger icons refresh
        setTimeout(() => {
          if (typeof lucide !== 'undefined') lucide.createIcons();
        }, 100);
      }
    });
  }

  if (closeMobileSidebar) {
    closeMobileSidebar.addEventListener('click', () => {
      if (mobileSidebar) {
        mobileSidebar.classList.add('hidden');
      }
    });
  }

  // Close mobile sidebar when clicking overlay
  if (mobileSidebar) {
    mobileSidebar.addEventListener('click', (e) => {
      if (e.target === mobileSidebar) {
        mobileSidebar.classList.add('hidden');
      }
    });
  }  // =======================
  // SIDEBAR SEARCH LOGIC
  // =======================
  let currentStatusFilter = 'all'; // Track current filter state

  if (sidebarSearchInput) {
    const clearSearchBtn = document.getElementById('clearSearchBtn');
    
    // Show/hide clear button based on input
    sidebarSearchInput.addEventListener('input', () => {
      if (sidebarSearchInput.value.trim()) {
        clearSearchBtn?.classList.remove('hidden');
      } else {
        clearSearchBtn?.classList.add('hidden');
      }
      applyFilters();
    });

    // Clear search button functionality
    if (clearSearchBtn) {
      clearSearchBtn.addEventListener('click', () => {
        sidebarSearchInput.value = '';
        clearSearchBtn.classList.add('hidden');
        sidebarSearchInput.focus();
        applyFilters();
      });
    }
  }

  // Status filter buttons
  const filterButtons = {
    filterAll: 'all',
    filterCharging: 'charging',
    filterMoving: 'moving',
    filterStopped: 'stopped',
    filterLowSoc: 'lowsoc'
  };

  Object.entries(filterButtons).forEach(([btnId, filterType]) => {
    const btn = document.getElementById(btnId);
    if (btn) {
      btn.addEventListener('click', () => {
        currentStatusFilter = filterType;

        // Update button styles
        Object.keys(filterButtons).forEach(id => {
          const button = document.getElementById(id);
          if (button) {
            if (id === btnId) {
              // Active state
              button.classList.add('bg-slate-100', 'border-slate-300');
              button.classList.remove('bg-white', 'hover:bg-green-50', 'hover:bg-blue-50', 'hover:bg-red-50', 'hover:bg-orange-50');
            } else {
              // Inactive state
              button.classList.remove('bg-slate-100', 'border-slate-300');
              button.classList.add('bg-white');
              if (id === 'filterCharging') button.classList.add('hover:bg-green-50');
              if (id === 'filterMoving') button.classList.add('hover:bg-blue-50');
              if (id === 'filterStopped') button.classList.add('hover:bg-red-50');
              if (id === 'filterLowSoc') button.classList.add('hover:bg-orange-50');
            }
          }
        });

        applyFilters();
      });
    }
  });

  /**
   * Apply filters to both sidebar cards AND map markers
   * Filters by search term and vehicle status (Charging/Moving/Stopped/Low SOC)
   */
  function applyFilters() {
    const searchTerm = sidebarSearchInput?.value.trim().toUpperCase() || '';
    const vehicleCards = document.querySelectorAll('#vehicleList > div');

    // Track which vehicles should be visible on map
    const visibleVehicles = new Set();

    vehicleCards.forEach(card => {
      const vehicleNumber = card.querySelector('h3')?.textContent || '';
      const matchesSearch = !searchTerm || vehicleNumber.toUpperCase().includes(searchTerm);

      // Check status filter
      let matchesStatus = true;
      if (currentStatusFilter !== 'all') {
        if (currentStatusFilter === 'lowsoc') {
          const socElement = card.querySelector('[data-soc]');
          const soc = parseInt(socElement?.getAttribute('data-soc') || '100');
          matchesStatus = soc < 30;
        } else {
          const statusBadge = card.querySelector('span[class*="rounded-full"]');
          const statusText = statusBadge?.textContent.trim().toLowerCase() || '';
          matchesStatus = statusText === currentStatusFilter;
        }
      }

      // Show/hide sidebar card
      const shouldShow = matchesSearch && matchesStatus;
      card.style.display = shouldShow ? 'block' : 'none';

      // Track vehicles that should be visible on map
      if (shouldShow) {
        visibleVehicles.add(vehicleNumber);
      }
    });

    // Update map markers and polylines visibility
    updateMapVisibility(visibleVehicles);
  }

  /**
   * Update map markers and polylines visibility based on filter
   * @param {Set<string>} visibleVehicles - Set of vehicle registration numbers that should be visible
   */
  function updateMapVisibility(visibleVehicles) {
    // Update markers visibility
    Object.keys(markers).forEach(reg => {
      const marker = markers[reg];
      const shouldShow = visibleVehicles.has(reg);
      
      if (shouldShow) {
        if (!map.hasLayer(marker)) {
          marker.addTo(map);
        }
      } else {
        if (map.hasLayer(marker)) {
          map.removeLayer(marker);
        }
      }
    });

    // Update polylines visibility
    Object.keys(polylines).forEach(reg => {
      const polyline = polylines[reg];
      const shouldShow = visibleVehicles.has(reg);
      
      if (shouldShow) {
        if (!map.hasLayer(polyline)) {
          polyline.addTo(map);
        }
      } else {
        if (map.hasLayer(polyline)) {
          map.removeLayer(polyline);
        }
      }
    });

    // Fit map bounds to visible vehicles only (if any visible)
    if (visibleVehicles.size > 0) {
      const visibleBounds = [];
      visibleVehicles.forEach(reg => {
        if (markers[reg]) {
          const latLng = markers[reg].getLatLng();
          visibleBounds.push([latLng.lat, latLng.lng]);
        }
      });

      if (visibleBounds.length > 0) {
        map.fitBounds(visibleBounds, {
          padding: [50, 50],
          maxZoom: 12
        });
      }
    }
  }

  // =======================
  // FETCH & RENDER VEHICLES
  // =======================
  async function loadAll() {
    toggleLoading(true, 'Loading vehicle data...');
    const messageEl = document.getElementById('vehicle-list-message');
    if(messageEl) messageEl.textContent = '';

    try {
      const payload = await fetchAllVehicles();
      window.lastPayload = payload;

      const activeRegs = new Set();
      allVehicles = [];
      const bounds = []; // Track all vehicle positions for bounds fitting

      for (const key in payload) {
        const { registration_number, points } = payload[key];
        if (!points?.length) continue;

        activeRegs.add(registration_number);
        allVehicles.push(registration_number);

        const trail = points.slice(0, 5);
        const latest = trail[0];
        const lat = parseFloat(latest.latitude);
        const lng = parseFloat(latest.longitude);
        if (isNaN(lat) || isNaN(lng)) continue;

        // Get heading from GPS data (default to 0 if not available)
        const heading = parseFloat(latest.gps_heading || latest.heading || 0);

        console.log(`🚛 ${registration_number}: heading = ${heading}°, speed = ${latest.speed} km/h, lat = ${lat}`);

        bounds.push([lat, lng]); // Add to bounds array

        // Update or create marker
        if (markers[registration_number]) {
          markers[registration_number].setLatLng([lat, lng]);
          markers[registration_number].heading = heading;
          markers[registration_number].setIcon(createBusIcon(map.getZoom(), heading, lat));
        } else {
          const marker = L.marker([lat, lng], { icon: createBusIcon(map.getZoom(), heading, lat) }).addTo(map);
          marker.heading = heading;

          // Normalize status for display
          let displayStatus = latest.vehicle_status ?? 'N/A';
          if (typeof displayStatus === 'string' && ['stop', 'stopped'].includes(displayStatus.trim().toLowerCase())) {
            displayStatus = 'Stopped';
          }

          // Create clean, compact popup
          const popupContent = `
  <div style="min-width: 200px; font-family: system-ui, sans-serif; color: #1f2937; padding: 2px;">
    <!-- Header -->
    <div style="margin-bottom: 8px; padding-bottom: 6px; border-bottom: 1px solid #e5e7eb;">
      <h3 style="margin: 0; font-size: 15px; font-weight: 700; color: #111827;">
        ${registration_number}
      </h3>
    </div>
    <!-- Two small metrics -->
    <div style="display: flex; justify-content: space-between; margin-bottom: 8px;">
      <div style="flex: 1;">
        <div style="font-size: 9px; color: #6b7280; font-weight: 600; text-transform: uppercase; margin-bottom: 2px;">
          Battery
        </div>
        <div style="font-size: 16px; font-weight: 700; color: #111827;">
          ${latest.soc ?? 'N/A'}
          <span style="font-size: 11px; font-weight: 500; color: #6b7280;">%</span>
        </div>
      </div>
      <div style="flex: 1; text-align: right;">
        <div style="font-size: 9px; color: #6b7280; font-weight: 600; text-transform: uppercase; margin-bottom: 2px;">
          Speed
        </div>
        <div style="font-size: 16px; font-weight: 700; color: #111827;">
          ${latest.speed ?? 'N/A'}
          <span style="font-size: 11px; font-weight: 500; color: #6b7280;">km/h</span>
        </div>
      </div>
    </div>
    <!-- Details list -->
    <div style="font-size: 11.5px; line-height: 1.45; color: #374151;">
      <div style="margin-bottom: 4px;">
        <span style="font-weight: 600; color: #6b7280;">Status:</span>
        <span style="color: #111827;">${displayStatus}</span>
      </div>
      <div style="margin-bottom: 4px;">
        <span style="font-weight: 600; color: #6b7280;">Location:</span>
        <span style="color: #111827;">${latest.gps_location ?? 'N/A'}</span>
      </div>
      <div>
        <span style="font-weight: 600; color: #6b7280;">Updated:</span>
        <span style="color: #111827;">${formatTimeAgo(latest.last_connected)}</span>
      </div>
    </div>
  </div>
`;


          marker.bindPopup(popupContent, { 
            autoClose: false, 
            closeOnClick: false,
              closeButton: false, 
            maxWidth: 260,
            className: 'simple-vehicle-popup'
          });

          marker.on('mouseover', function () { this.openPopup(); });
          marker.on('mouseout', function () { this.closePopup(); });
          marker.on('click', () => showQuickAnalytics(registration_number, latest));

          markers[registration_number] = marker;
        }

        // Update or create trail polyline
        const latlngs = trail.map(pt => [parseFloat(pt.latitude), parseFloat(pt.longitude)]);
        if (polylines[registration_number]) {
          polylines[registration_number].setLatLngs(latlngs);
        } else {
          polylines[registration_number] = L.polyline(latlngs, {
            color: '#3b82f6', // Blue color (Tailwind blue-500)
            weight: 6,
            opacity: 0.8,
            dashArray: '10, 10',
            lineCap: 'round',
            lineJoin: 'round'
          }).addTo(map);
        }
      }

      // Clean up stale markers and polylines
      [markers, polylines].forEach(collection => {
        Object.keys(collection).forEach(reg => {
          if (!activeRegs.has(reg)) {
            map.removeLayer(collection[reg]);
            delete collection[reg];
          }
        });
      });

      // Fit map to show all vehicles with some padding
      if (bounds.length > 0) {
        map.fitBounds(bounds, {
          padding: [50, 50], // Add padding around bounds
          maxZoom: 12 // Don't zoom in too close for multiple vehicles
        });
      }

      updateVehicleList(payload);
      toggleLoading(false);
    } catch (err) {
      console.error("❌ Vehicle data loading error:", err);
      if(messageEl) messageEl.textContent = 'Failed to load vehicle data. Please try again.';
      updateVehicleList({}); // Clear the list
      toggleLoading(false);
    }
  }

  // =======================
  // UPDATE VEHICLE LIST IN SIDEBAR
  // =======================
  function updateVehicleList(payload) {
    const vehicleListEl = document.getElementById('vehicleList');
    const mobileVehicleListEl = document.getElementById('mobileVehicleList');
    const messageEl = document.getElementById('vehicle-list-message');
    if (!vehicleListEl) return;

    const vehicles = Object.values(payload).filter(v => v.points?.length > 0);

    // Calculate counts
    const counts = {
      all: vehicles.length,
      charging: 0,
      moving: 0,
      stopped: 0,
      lowsoc: 0
    };

    vehicles.forEach(vehicle => {
      const latest = vehicle.points[0];
      const { state } = getVehicleState(latest);
      if (state === 'Charging') {
        counts.charging++;
      } else if (state === 'Moving') {
        counts.moving++;
      } else if (state === 'Stopped') {
        counts.stopped++;
      }

      const soc = latest.soc ?? 0;
      if (soc < 30) {
        counts.lowsoc++;
      }
    });

    // Update UI for counts
    updateElement('countAll', counts.all);
    updateElement('countCharging', counts.charging);
    updateElement('countMoving', counts.moving);
    updateElement('countStopped', counts.stopped);
    updateElement('countLowSoc', counts.lowsoc);

    // Show/hide Low SOC filter button based on count
    const lowSocBtn = document.getElementById('filterLowSoc');
    if (lowSocBtn) {
      if (counts.lowsoc === 0) {
        lowSocBtn.style.display = 'none';
      } else {
        lowSocBtn.style.display = '';
      }
    }


    if (vehicles.length === 0) {
        if(messageEl) messageEl.textContent = 'No vehicles with live data found.';
        vehicleListEl.innerHTML = '';
        if(mobileVehicleListEl) mobileVehicleListEl.innerHTML = '';
        return;
    }

    if(messageEl) messageEl.textContent = '';
    const vehicleHTML = vehicles.map(createVehicleCard).join('');

    vehicleListEl.innerHTML = vehicleHTML;

    // Sync mobile vehicle list
    if (mobileVehicleListEl) {
      mobileVehicleListEl.innerHTML = vehicleHTML;
    }

    if (typeof lucide !== 'undefined') lucide.createIcons();
  }  // Helper: Determine vehicle state
  function getVehicleState(latest) {
    const speed = latest.gps_speed ?? latest.speed ?? 0;
    const vehicleStatus = (latest.vehicle_status || '').toLowerCase();
    const isCharging = vehicleStatus.includes('charging') ||
      (speed < 1 && latest.battery_voltage > 300);

    if (isCharging) {
      return {
        state: 'Charging',
        class: 'bg-green-100 text-green-700 border-green-300',
        icon: 'plug-zap'
      };
    }

    if (speed > 1) {
      return {
        state: 'Moving',
        class: 'bg-blue-100 text-blue-700 border-blue-300',
        icon: 'truck'
      };
    }

    return {
      state: 'Stopped',
      class: 'bg-red-50 text-red-700 border-red-200',
      icon: 'octagon'
    };
  }

  // Helper: Generate metrics HTML based on state
  function getStateMetrics(state, speed, soc) {
    const metrics = {
      Charging: {
        primary: { icon: 'zap', color: 'text-green-700', text: 'Charging' },
        secondary: { icon: 'battery-charging', color: 'text-green-600', text: `${soc}%` }
      },
      Moving: {
        primary: { icon: 'gauge', color: 'text-blue-700', text: `${speed} km/h` },
        secondary: { icon: 'battery', color: 'text-yellow-600', text: `${soc}%` }
      },
      Stopped: {
        primary: { icon: 'octagon', color: 'text-red-700', text: 'Stopped' },
        secondary: { icon: 'battery', color: 'text-slate-500', text: `${soc}%` }
      }
    };

    const { primary, secondary } = metrics[state];
    return {
      primary: `
        <div class="flex items-center gap-1.5 ${primary.color}">
          <i data-lucide="${primary.icon}" class="w-3.5 h-3.5"></i>
          <span class="font-semibold">${primary.text}</span>
        </div>`,
      secondary: `
        <div class="flex items-center gap-1.5 text-slate-600">
          <i data-lucide="${secondary.icon}" class="w-3.5 h-3.5 ${secondary.color}"></i>
          <span class="font-medium">${secondary.text}</span>
        </div>`
    };
  }

  // Helper: Create vehicle card HTML
  function createVehicleCard(vehicle) {
    const latest = vehicle.points[0];
    const speed = latest.gps_speed ?? latest.speed ?? 0;
    const soc = latest.soc ?? 0;
    const { state, class: stateClass, icon: stateIcon } = getVehicleState(latest);
    const { primary, secondary } = getStateMetrics(state, speed, soc);
    const lastUpdate = formatTimeAgo(latest.last_connected || latest.gps_time);

    return `
      <div class="vehicle-card bg-white border border-slate-200 rounded-lg hover:border-blue-400 hover:shadow-lg hover:-translate-y-0.5 cursor-pointer transition-all duration-200" 
           data-vehicle="${vehicle.registration_number}"
           data-soc="${soc}"
           onclick="showQuickAnalyticsFromList('${vehicle.registration_number}', ${JSON.stringify(latest).replace(/"/g, '&quot;')})">
        <div class="p-2.5">
          <div class="flex items-center justify-between mb-2">
            <h3 class="font-bold text-sm text-slate-900 truncate pr-2">${vehicle.registration_number}</h3>
            <span class="text-xs px-2 py-0.5 rounded-full border ${stateClass} font-semibold flex items-center gap-1 whitespace-nowrap">
              <i data-lucide="${stateIcon}" class="w-3 h-3"></i>
              ${state}
            </span>
          </div>
          <div class="grid grid-cols-2 gap-2 text-xs">
            ${primary}
            <span data-soc="${soc}">${secondary}</span>
          </div>
          <div class="mt-2 pt-2 border-t border-slate-100">
            <div class="flex items-center gap-1.5 text-xs text-slate-500">
              <i data-lucide="clock" class="w-3 h-3"></i>
              <span class="truncate">${lastUpdate}</span>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  // =======================
  // TIME FORMATTING UTILITIES
  // =======================
  function formatTimeAgo(timeString) {
    if (!timeString) return 'N/A';
    try {
      const diffMs = new Date() - new Date(timeString);
      const diffMins = Math.floor(diffMs / 60000);

      if (diffMins < 1) return 'Just now';
      if (diffMins < 60) return `${diffMins}m ago`;

      const diffHours = Math.floor(diffMins / 60);
      if (diffHours < 24) return `${diffHours}h ago`;

      return `${Math.floor(diffHours / 24)}d ago`;
    } catch {
      return 'N/A';
    }
  }

  // =======================
  // VEHICLE NAVIGATION HANDLERS
  // =======================
  window.showQuickAnalyticsFromList = function (registrationNumber, latestPointData) {
    showQuickAnalytics(registrationNumber, latestPointData);
  };

  // =======================
  // QUICK ANALYTICS PANEL
  // =======================
  function showQuickAnalytics(registrationNumber, latestPoint) {
    const quickAnalytics = document.getElementById('quickAnalytics');
    const selectedVehicleName = document.getElementById('selectedVehicleName');

    if (!quickAnalytics || !selectedVehicleName) {
      console.error('❌ Quick analytics panel elements not found');
      return;
    }

    // Highlight the selected vehicle card
    document.querySelectorAll('.vehicle-card').forEach(card => {
      card.classList.remove('ring-2', 'ring-blue-500', 'border-blue-500', 'bg-blue-50');
    });
    const selectedCard = document.querySelector(`.vehicle-card[data-vehicle="${registrationNumber}"]`);
    if (selectedCard) {
      selectedCard.classList.add('ring-2', 'ring-blue-500', 'border-blue-500', 'bg-blue-50');
    }

    // Zoom map to selected vehicle marker
    const marker = markers[registrationNumber];
    if (marker) {
      const latLng = marker.getLatLng();
      map.setView(latLng, 15, {
        animate: true,
        duration: 0.8,
        easeLinearity: 0.25
      });
      
      // Open marker popup briefly to confirm selection
      setTimeout(() => {
        marker.openPopup();
        setTimeout(() => marker.closePopup(), 2000);
      }, 500);
    }

    selectedVehicleName.textContent = registrationNumber;

    // Calculate distance covered today
    const startOdo = latestPoint.start_odometer ?? 0;
    const endOdo = latestPoint.end_odometer ?? 0;
    const distanceCovered = endOdo - startOdo;

    // Format last update time
    let lastUpdate = 'N/A';
    if (latestPoint.last_connected) {
      try {
        lastUpdate = new Date(latestPoint.last_connected).toLocaleString('en-IN', {
          month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'
        });
      } catch (e) {
        lastUpdate = latestPoint.last_connected;
      }
    }

    // Parse coordinates - try multiple sources
    let lat = 'N/A';
    let lng = 'N/A';
    let latNum = null;
    let lngNum = null;
    
    // Priority 1: Try latitude/longitude from API
    if (latestPoint.latitude && latestPoint.longitude) {
      latNum = parseFloat(latestPoint.latitude);
      lngNum = parseFloat(latestPoint.longitude);
      if (!isNaN(latNum) && !isNaN(lngNum)) {
        lat = latNum.toFixed(5);
        lng = lngNum.toFixed(5);
      }
    }
    
    // Priority 2: Try lat/lng properties
    if (lat === 'N/A' && latestPoint.lat && latestPoint.lng) {
      latNum = parseFloat(latestPoint.lat);
      lngNum = parseFloat(latestPoint.lng);
      if (!isNaN(latNum) && !isNaN(lngNum)) {
        lat = latNum.toFixed(5);
        lng = lngNum.toFixed(5);
      }
    }
    
    // Priority 3: Parse from gps_location string
    if (lat === 'N/A' && latestPoint.gps_location && typeof latestPoint.gps_location === 'string') {
      const parts = latestPoint.gps_location.split(',').map(s => s.trim());
      if (parts.length >= 2) {
        latNum = parseFloat(parts[0]);
        lngNum = parseFloat(parts[1]);
        if (!isNaN(latNum) && !isNaN(lngNum)) {
          lat = latNum.toFixed(5);
          lng = lngNum.toFixed(5);
        }
      }
    }

    console.log(`📍 Quick Analytics coordinates for ${registrationNumber}: lat=${lat}, lng=${lng}`);

    // Normalize status for display
    let displayStatus = latestPoint.vehicle_status || 'Unknown';
    if (typeof displayStatus === 'string' && ['stop', 'stopped'].includes(displayStatus.trim().toLowerCase())) {
      displayStatus = 'Stopped';
    }
    updateElement('quickStatus', displayStatus);
    updateElement('quickBatteryTemp', latestPoint.battery_temp !== undefined ? `${latestPoint.battery_temp}°C` : 'N/A');
    updateElement('quickCurrentOdo', endOdo > 0 ? `${endOdo.toFixed(2)} km` : 'N/A');
    updateElement('quickDistanceCovered', distanceCovered > 0 ? `${distanceCovered.toFixed(2)} km` : '0 km');
    updateElement('quickLatitude', lat);
    updateElement('quickLongitude', lng);
    updateElement('quickLastUpdate', lastUpdate);

    // Fetch reverse geocoded address
    const addressEl = document.getElementById('quickAddress');
    if (lat !== 'N/A' && lng !== 'N/A' && latNum !== null && lngNum !== null) {
      addressEl.textContent = 'Loading address...';
      console.log(`🌍 Fetching address for: ${latNum}, ${lngNum}`);
      
      fetchReverseGeocode(latNum, lngNum)
        .then(address => {
          if (address) {
            console.log(`✅ Address found: ${address}`);
            addressEl.textContent = address;
          } else {
            console.warn('⚠️ No address returned from geocoding API');
            addressEl.textContent = 'Address unavailable';
          }
        })
        .catch((error) => {
          console.error('❌ Geocoding error:', error);
          addressEl.textContent = 'Address unavailable';
        });
    } else {
      console.warn('⚠️ Invalid coordinates, cannot fetch address');
      addressEl.textContent = 'Location unavailable';
    }

    // Show panel with slide-in animation
    quickAnalytics.classList.remove('hidden');
    
    // Trigger animation on next frame
    requestAnimationFrame(() => {
      quickAnalytics.classList.remove('-translate-x-full', 'opacity-0');
      quickAnalytics.classList.add('translate-x-0', 'opacity-100');
    });

    if (typeof lucide !== 'undefined') lucide.createIcons();

    setupAnalyticsHandlers(registrationNumber);
  }

  function setupAnalyticsHandlers(registrationNumber) {
    const closeHandler = () => {
      const quickAnalytics = document.getElementById('quickAnalytics');
      
      // Slide out animation
      quickAnalytics.classList.remove('translate-x-0', 'opacity-100');
      quickAnalytics.classList.add('-translate-x-full', 'opacity-0');
      
      // Hide after animation completes
      setTimeout(() => {
        quickAnalytics.classList.add('hidden');
      }, 300); // Match transition duration
      
      // Remove highlight when closing
      document.querySelectorAll('.vehicle-card').forEach(card => {
        card.classList.remove('ring-2', 'ring-blue-500', 'border-blue-500', 'bg-blue-50');
      });
    };

    // Copy coordinates handler
    const copyCoordinatesBtn = document.getElementById('copyCoordinates');
    if (copyCoordinatesBtn) {
      copyCoordinatesBtn.onclick = () => {
        const lat = document.getElementById('quickLatitude').textContent;
        const lng = document.getElementById('quickLongitude').textContent;

        if (lat && lng && lat !== '--' && lng !== '--') {
          const coordinates = `${lat}, ${lng}`;
          navigator.clipboard.writeText(coordinates).then(() => {
            // Visual feedback
            const icon = copyCoordinatesBtn.querySelector('i');
            const originalIcon = icon.getAttribute('data-lucide');
            icon.setAttribute('data-lucide', 'check');
            copyCoordinatesBtn.classList.add('text-green-600', 'bg-green-50');
            if (typeof lucide !== 'undefined') lucide.createIcons();

            setTimeout(() => {
              icon.setAttribute('data-lucide', originalIcon);
              copyCoordinatesBtn.classList.remove('text-green-600', 'bg-green-50');
              if (typeof lucide !== 'undefined') lucide.createIcons();
            }, 2000);
          }).catch(err => {
            console.error('Failed to copy coordinates:', err);
          });
        }
      };
    }

    const handlers = {
      closeQuickAnalytics: closeHandler,
      viewFullAnalytics: () => window.open(`/livetracker/${encodeURIComponent(registrationNumber)}/`, '_blank')
    };

    Object.entries(handlers).forEach(([id, handler]) => {
      const btn = document.getElementById(id);
      if (btn) btn.onclick = handler;
    });
  }

  function updateElement(id, value) {
    const element = document.getElementById(id);
    if (element) element.textContent = value;
  }

  // =======================
  // REFRESH BUTTON & AUTO-REFRESH
  // =======================
  
  // Manual refresh button with visual feedback
  if (refreshBtn) {
    refreshBtn.addEventListener('click', () => {
      console.log('🔄 Manual refresh triggered by user');
      
      // Visual feedback: spin the icon
      const icon = refreshBtn.querySelector('i[data-lucide="refresh-cw"]');
      if (icon) {
        icon.style.animation = 'spin 0.5s linear';
        setTimeout(() => {
          icon.style.animation = '';
        }, 500);
      }
      
      loadAll();
      resetAutoRefreshTimer(); // Reset the 2-minute timer
    });
  }

  // Auto-refresh every 2 minutes (120000ms)
  let autoRefreshInterval = null;
  let lastRefreshTime = Date.now();
  
  function startAutoRefresh() {
    // Clear any existing interval
    if (autoRefreshInterval) {
      clearInterval(autoRefreshInterval);
    }
    
    // Set up new interval for 2 minutes
    autoRefreshInterval = setInterval(() => {
      console.log('🔄 Auto-refresh: Updating vehicle data (2-minute interval)');
      lastRefreshTime = Date.now();
      loadAll();
    }, 120000); // 2 minutes = 120000ms
    
    console.log('✅ Auto-refresh enabled: Updates every 2 minutes');
  }
  
  function resetAutoRefreshTimer() {
    // Reset the timer when manual refresh is triggered
    lastRefreshTime = Date.now();
    startAutoRefresh();
    console.log('🔄 Auto-refresh timer reset');
  }

  // Stop auto-refresh (useful for cleanup)
  function stopAutoRefresh() {
    if (autoRefreshInterval) {
      clearInterval(autoRefreshInterval);
      autoRefreshInterval = null;
      console.log('⏸️ Auto-refresh stopped');
    }
  }

  // =======================
  // INITIAL LOAD & EXPORTS
  // =======================
  loadAll();
  startAutoRefresh(); // Start automatic updates
  
  window.LiveMap = { 
    map, 
    loadAll, 
    markers, 
    polylines,
    startAutoRefresh,
    stopAutoRefresh
  };
  
  // Export loading function for other modules
  window.showSpinner = toggleLoading;
} else if (isVehiclePage) {
  console.log('🚗 Vehicle page detected - skipping main map initialization (vehicle_playback.js will handle it)');
}
