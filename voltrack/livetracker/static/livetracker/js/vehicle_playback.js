// ===================================================
// vehicle_playback.js
// Handles vehicle playback visualization for the vehicle page.
// Works with the existing map container instead of creating overlay.
// VERSION: 2.0 - With Event Visualization
// ===================================================

console.log('🚀 vehicle_playback.js loaded - Version 2.0');

import { fetchVehicleOneDay } from './api_handler.js';
import { addGeofences } from "./geofence.js";

let playbackMap, playbackPolyline, playbackMarker;
let playbackData = [];
let detectedEvents = [];
let playbackPolylineSegments = [];
let currentIndex = 0;
let playbackInterval = null;
let playbackSpeed = 500; // ms per frame

// Bus icon
const busIcon = L.icon({
  iconUrl: '/static/livetracker/images/truck.png',
  iconSize: [40, 40],
  iconAnchor: [20, 40],
  popupAnchor: [0, -40],
});

// ===================================================
// MAIN ENTRY POINT FOR VEHICLE PAGE
// ===================================================
export async function initializeVehiclePlayback(registrationNumber) {
  try {
    console.log(`🎬 Initializing playback for ${registrationNumber}...`);
    console.log('🔍 Checking if detectEventsFromData exists:', typeof detectEventsFromData);
    console.log('🔍 Checking if addEventBlocksToTimeline exists:', typeof addEventBlocksToTimeline);
    
    // Get existing map container
    const mapContainer = document.getElementById('map');
    if (!mapContainer) {
      throw new Error('Map container not found');
    }

    // Initialize map if not already done
    if (!playbackMap) {
      setupVehicleMap();
    }

    // Show loading state
    showSpinner(true, 'Loading playback data...');

    // Fetch playback data
    const data = await fetchVehicleOneDay(registrationNumber);
    console.log('📊 Fetched data:', data ? data.length : 0, 'points');

    if (!Array.isArray(data) || data.length === 0) {
      showSpinner(false);
      if (window.showNoDataModal) {
        window.showNoDataModal(
          `No GPS tracking data available for vehicle ${registrationNumber} today.`,
          registrationNumber
        );
      } else {
        alert(`No data available for vehicle ${registrationNumber}`);
      }
      throw new Error('No playback data found.');
    }

    // Reverse the data to show journey from START to END (oldest to newest)
    playbackData = data.reverse();
    console.log('🔄 Reversed playback data, first point:', playbackData[0]);
    
    // Detect events from playback data
    console.log('🔍 Detecting events from playback data...');
    console.log('🔍 playbackData before detection:', playbackData.length, 'points');
    
    try {
      detectedEvents = detectEventsFromData(playbackData);
      console.log(`✅ Detected ${detectedEvents.length} events:`, detectedEvents);
    } catch (eventError) {
      console.error('❌ Error detecting events:', eventError);
      detectedEvents = [];
    }
    
    console.log('🎮 Setting up playback controls...');
    setupPlaybackControls();
    
    // Add event visualization to timeline after DOM is ready
    setTimeout(() => {
      console.log('⏰ Timeout fired - adding events to timeline');
      if (detectedEvents && detectedEvents.length > 0) {
        console.log('🎨 Adding event blocks to timeline...');
        try {
          addEventBlocksToTimeline(detectedEvents);
        } catch (timelineError) {
          console.error('❌ Error adding events to timeline:', timelineError);
        }
      } else {
        console.warn('⚠️ No events to add to timeline');
      }
    }, 100);
    
    console.log('🗺️ Drawing playback path...');
    drawPlaybackPath();
    
    showSpinner(false);

    console.log(`✅ Playback initialized successfully with ${data.length} points and ${detectedEvents ? detectedEvents.length : 0} events`);
    return data; // Return the data for analytics

  } catch (err) {
    console.error('❌ Playback error:', err);
    console.error('❌ Error stack:', err.stack);
    showSpinner(false);
    throw err; // Re-throw for proper error handling
  }
}

// ===================================================
// MAP SETUP
// ===================================================
function setupVehicleMap() {
  const mapEl = document.getElementById('map');
  
  // Check if map is already initialized
  if (playbackMap) {
    console.log('📍 Map already initialized, reusing existing map');
    return;
  }
  
  // Check if the element already has a Leaflet map
  if (mapEl._leaflet_id) {
    console.log('📍 Map container already has Leaflet instance, clearing it');
    mapEl._leaflet_id = null;
    mapEl.innerHTML = ''; // Clear the container
  }
  
  playbackMap = L.map(mapEl, {
    center: [21.1458, 75.0842], // Default center (adjust as needed)
    zoom: 10,
    zoomControl: true,
    attributionControl: false,
    dragging: true,
    touchZoom: true,
    scrollWheelZoom: true,
    doubleClickZoom: true,
    boxZoom: true,
    keyboard: true
  });

  // Add tile layer
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '© OpenStreetMap contributors'
  }).addTo(playbackMap);

  // Ensure map dragging is enabled after initialization
  if (playbackMap.dragging) {
    playbackMap.dragging.enable();
  }

  // Force map to recalculate size and interactions
  setTimeout(() => {
    playbackMap.invalidateSize();
    
    // Ensure all map panes have proper pointer events
    const mapContainer = playbackMap.getContainer();
    if (mapContainer) {
      mapContainer.style.cursor = 'grab';
    }
    
    // Log map interaction handlers status
    console.log('📍✅ Playback Map Initialized Successfully:');
    console.log('   - Dragging enabled:', playbackMap.dragging._enabled);
    console.log('   - ScrollWheelZoom enabled:', playbackMap.scrollWheelZoom.enabled());
    console.log('   - DoubleClickZoom enabled:', playbackMap.doubleClickZoom.enabled());
    console.log('   - Map ready for interaction!');
  }, 100);

  // Add geofences to vehicle map
  addGeofences(playbackMap);
}

// ===================================================
// PLAYBACK CONTROLS SETUP
// ===================================================
function setupPlaybackControls() {
  const controlsContainer = document.getElementById('playbackControls');
  if (!controlsContainer) {
    console.error('❌ Playback controls container not found!');
    return;
  }

  console.log('🎮 Setting up playback controls...');

  // Calculate journey start and end times
  const startTime = new Date(playbackData[0].gps_time);
  const endTime = new Date(playbackData[playbackData.length - 1].gps_time);
  const journeyDurationMs = endTime - startTime;

  controlsContainer.innerHTML = `
    <div class="flex flex-col gap-3 w-full">
      <!-- Top Row: Playback Controls, Timeline, Speed -->
      <div class="flex items-center w-full gap-4">
        <!-- Left: Playback Control Buttons -->
        <div class="flex items-center gap-1 flex-shrink-0">
          <button id="resetBtn" 
                  class="w-10 h-10 flex items-center justify-center rounded-full hover:bg-slate-100 text-slate-700 transition-all group"
                  title="Reset to start">
            <i data-lucide="skip-back" class="w-5 h-5 group-hover:scale-110 transition-transform"></i>
          </button>
          <button id="playBtn" 
                  class="w-12 h-12 flex items-center justify-center rounded-full bg-blue-600 hover:bg-blue-700 text-white transition-all shadow-md hover:shadow-lg group"
                  title="Play">
            <i data-lucide="play" class="w-6 h-6 ml-0.5 group-hover:scale-110 transition-transform"></i>
          </button>
          <button id="pauseBtn" 
                  class="w-12 h-12 hidden items-center justify-center rounded-full bg-blue-600 hover:bg-blue-700 text-white transition-all shadow-md hover:shadow-lg group"
                  title="Pause">
            <i data-lucide="pause" class="w-6 h-6 group-hover:scale-110 transition-transform"></i>
          </button>
          <button id="stopBtn" 
                  class="w-10 h-10 flex items-center justify-center rounded-full hover:bg-slate-100 text-slate-700 transition-all group"
                  title="Stop">
            <i data-lucide="square" class="w-4 h-4 group-hover:scale-110 transition-transform"></i>
          </button>
        </div>

        <!-- Center: Timeline -->
        <div class="flex-1 flex flex-col gap-1.5 items-center justify-center">
          <!-- Timeline Bar with Events Container -->
          <div class="relative w-full max-w-2xl">
            <!-- Slider Input (Invisible but Interactive) -->
            <input type="range" id="progressSlider" min="0" max="${playbackData.length - 1}" value="0" 
                   class="absolute inset-0 w-full h-full opacity-0 cursor-pointer z-20"
                   onchange="seekToPosition(this.value)"
                   oninput="seekToPosition(this.value)">
            <!-- Visual Timeline Track - THINNER VERSION -->
            <div class="relative h-6 bg-gradient-to-b from-slate-100 to-slate-200 rounded-md border border-slate-300 overflow-visible">
              <!-- Events Container (will be populated dynamically with color-coded events) -->
              <div id="eventsContainer" class="absolute inset-0 flex items-center rounded-md overflow-hidden">
                <!-- Event blocks will be added here dynamically -->
              </div>
              <!-- Tick Marks (Subtle) -->
              <div class="absolute inset-0 flex items-center justify-between px-1 pointer-events-none">
                ${generateTickMarks(journeyDurationMs)}
              </div>
              <!-- Current Position Indicator (Vertical Line with Playhead) -->
              <div id="progressIndicator" 
                   class="absolute top-0 bottom-0 w-1 bg-slate-800 shadow-lg pointer-events-none z-30"
                   style="left: 0%; transition: left 0.1s linear;">
                <!-- Playhead circle at top -->
                <div class="absolute -top-2 left-1/2 -translate-x-1/2 w-4 h-4 bg-slate-800 rounded-full border-2 border-white shadow-md"></div>
              </div>
            </div>
          </div>
          <!-- Timestamp Labels -->
          <div class="relative h-5 flex items-center justify-between px-1 text-xs text-slate-600 font-mono w-full max-w-2xl">
            ${generateTimeLabels(startTime, endTime, journeyDurationMs)}
          </div>
          <!-- Current Time Display below timeline removed as requested -->
        </div>

        <!-- Right: Speed Control -->
        <div class="flex items-center gap-2 flex-shrink-0">
          <i data-lucide="gauge" class="w-4 h-4 text-slate-500"></i>
          <select id="speedSelect" 
                  class="px-3 py-1.5 border border-slate-300 rounded-lg text-xs font-medium bg-white hover:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all cursor-pointer">
            <option value="1000">0.5×</option>
            <option value="500" selected>1×</option>
            <option value="250">2×</option>
            <option value="100">5×</option>
            <option value="50">10×</option>
          </select>
        </div>
      </div>
    </div>
  `;

  // Initialize Lucide icons
  if (typeof lucide !== 'undefined') {
    lucide.createIcons();
  }

  // Make sure the container is visible
  controlsContainer.style.display = 'block';
  controlsContainer.style.zIndex = '9999';
  controlsContainer.style.position = 'fixed';
  
  console.log('✅ Playback controls HTML set up and should be visible');
  console.log('✅ rideSummaryPanel element added to DOM');

  // Bind event listeners
  const playBtn = document.getElementById('playBtn');
  const pauseBtn = document.getElementById('pauseBtn');
  const stopBtn = document.getElementById('stopBtn');
  const resetBtn = document.getElementById('resetBtn');
  const speedSelect = document.getElementById('speedSelect');
  
  if (playBtn) playBtn.onclick = playPlayback;
  if (pauseBtn) pauseBtn.onclick = pausePlayback;
  if (stopBtn) stopBtn.onclick = stopPlayback;
  if (resetBtn) resetBtn.onclick = resetPlayback;
  if (speedSelect) {
    speedSelect.onchange = (e) => {
      playbackSpeed = parseInt(e.target.value);
      console.log('🏃 Playback speed changed to:', playbackSpeed + 'ms');
    };
  }
  
  console.log('✅ Event listeners bound to playback controls');
}

/**
 * Populates the ride summary panel with data and makes it visible.
 * @param {object} summary - The summary data object.
 */
/**
 * ===================================================
 * RIDE SUMMARY POPULATION
 * ===================================================
 * Populates the ride summary panel with calculated time data.
 * Called by vehicle_analytics.js after analytics are loaded.
 * 
 * @param {Object} summary - Ride summary with formatted time strings
 * @param {string} summary.totalRideTime - Total ride duration (HH:MM:SS)
 * @param {string} summary.totalStopTime - Total stopped time (HH:MM:SS)
 * @param {string} summary.totalMovingTime - Total moving time (HH:MM:SS)
 * @param {string} summary.totalChargingTime - Total charging time (HH:MM:SS)
 */
function populateRideSummary(summary) {
  console.log('📊 populateRideSummary called with:', summary);
  
  if (!summary) {
    console.warn('⚠️ No summary data provided to populateRideSummary');
    return;
  }

  // Verify all required elements exist
  const elements = {
    panel: document.getElementById('rideSummaryPanel'),
    totalRideTime: document.getElementById('summaryTotalRideTime'),
    totalStopTime: document.getElementById('summaryTotalStopTime'),
    totalMovingTime: document.getElementById('summaryTotalMovingTime'),
    totalChargingTime: document.getElementById('summaryTotalChargingTime')
  };

  // Debug: Log element existence
  console.log('🔍 Ride Summary Elements Check:', {
    panel: !!elements.panel,
    totalRideTime: !!elements.totalRideTime,
    totalStopTime: !!elements.totalStopTime,
    totalMovingTime: !!elements.totalMovingTime,
    totalChargingTime: !!elements.totalChargingTime
  });

  // Update all time fields
  if (elements.totalRideTime) {
    elements.totalRideTime.textContent = summary.totalRideTime || '--:--:--';
    console.log('✅ Updated totalRideTime:', summary.totalRideTime);
  }
  
  if (elements.totalStopTime) {
    elements.totalStopTime.textContent = summary.totalStopTime || '--:--:--';
    console.log('✅ Updated totalStopTime:', summary.totalStopTime);
  }
  
  if (elements.totalMovingTime) {
    elements.totalMovingTime.textContent = summary.totalMovingTime || '--:--:--';
    console.log('✅ Updated totalMovingTime:', summary.totalMovingTime);
  }
  
  if (elements.totalChargingTime) {
    elements.totalChargingTime.textContent = summary.totalChargingTime || '--:--:--';
    console.log('✅ Updated totalChargingTime:', summary.totalChargingTime);
  }

  // Make the panel visible
  if (elements.panel) {
    elements.panel.classList.remove('hidden');
    console.log('✅ rideSummaryPanel is now visible');
  } else {
    console.error('❌ rideSummaryPanel element not found in DOM!');
    console.error('💡 Hint: Make sure setupPlaybackControls() has been called first');
  }
}

// Expose to global window for analytics integration
window.populateRideSummary = populateRideSummary;

// ===================================================
// TIMELINE GENERATION HELPERS - ADAPTIVE INTERVALS
// ===================================================
/**
 * Generate tick marks based on journey duration.
 * Adapts interval based on total duration (1hr or 2hr gaps).
 */
function generateTickMarks(journeyDurationMs) {
  const durationHours = journeyDurationMs / (1000 * 60 * 60);
  
  // Determine interval based on journey duration
  let intervalHours;
  if (durationHours <= 6) {
    intervalHours = 1; // 1-hour intervals for short trips
  } else if (durationHours <= 12) {
    intervalHours = 2; // 2-hour intervals for medium trips
  } else {
    intervalHours = 3; // 3-hour intervals for long trips
  }
  
  const tickCount = Math.ceil(durationHours / intervalHours);
  let ticks = '';
  
  for (let i = 0; i <= tickCount; i++) {
    const position = (i / tickCount) * 100;
    ticks += `<div class="absolute bg-slate-300 opacity-40" style="left: ${position}%; width: 1px; height: 60%; top: 20%; transform: translateX(-0.5px);"></div>`;
  }
  return ticks;
}

/**
 * Generate time labels with adaptive intervals.
 * Shows start time and intervals (1hr, 2hr, or 3hr) based on journey duration.
 */
function generateTimeLabels(startTime, endTime, journeyDurationMs) {
  const durationHours = journeyDurationMs / (1000 * 60 * 60);
  
  // Determine interval based on journey duration
  let intervalHours;
  if (durationHours <= 6) {
    intervalHours = 1; // 1-hour intervals for short trips (≤6 hours)
  } else if (durationHours <= 12) {
    intervalHours = 2; // 2-hour intervals for medium trips (6-12 hours)
  } else {
    intervalHours = 3; // 3-hour intervals for long trips (>12 hours)
  }
  
  const labels = [];
  const tickCount = Math.ceil(durationHours / intervalHours);
  
  for (let i = 0; i <= tickCount; i++) {
    const fraction = i / tickCount;
    const timestamp = new Date(startTime.getTime() + (journeyDurationMs * fraction));
    const timeStr = formatTime(timestamp);
    labels.push(`
      <div class="absolute" style="left: ${fraction * 100}%; transform: translateX(-50%);">
        <span class="whitespace-nowrap text-[11px] font-medium text-slate-700">${timeStr}</span>
      </div>
    `);
  }
  return labels.join('');
}

function formatTime(date) {
  const hours = date.getHours();
  const minutes = date.getMinutes();
  const ampm = hours >= 12 ? 'PM' : 'AM';
  const displayHours = hours % 12 || 12;
  const displayMinutes = minutes.toString().padStart(2, '0');
  return `${displayHours}:${displayMinutes} ${ampm}`;
}

// ===================================================
// EVENT DETECTION AND VISUALIZATION
// ===================================================

// ===================================================
// INDUSTRY-STANDARD COLOR CONVENTIONS
// ===================================================
// Following ISO 3864 and EV/UI industry standards:
// - Green = Moving (healthy operation)
// - Red = Stopped (urgent attention, exception)
// - Blue = Charging (EV/UI blue for electricity, charging points)
// - Orange/Amber = Idling (caution, inefficiency, semi-unhealthy state)

const INDUSTRY_COLORS = {
  MOVING: '#22c55e',        // Green - universally recognized for "go" / healthy operation
  STOPPED: '#ef4444',       // Red - urgent, attention, exception (ISO 3864)
  CHARGING: '#3b82f6',      // Blue - EV/UI blue for electricity, charging points
  IDLING: '#fb923c'         // Orange/Amber - caution, inefficiency
};

// Event detection thresholds (matching alert_constants.py)
const EVENT_THRESHOLDS = {
  UNPLANNED_STOP_SECONDS: 10 * 60,      // 10 minutes
  CHARGING_OVER_SECONDS: 90 * 60,       // 90 minutes
  LOADING_DWELL_SECONDS: 20 * 60,       // 20 minutes
  UNLOADING_DWELL_SECONDS: 15 * 60,     // 15 minutes
  FEED_GAP_SECONDS: 3 * 60,             // 3 minutes
  SPEED_THRESHOLD: 1,                   // km/h (below = stopped)
  CHARGING_SOC_INCREASE: 5              // Minimum SOC increase to consider charging
};

/**
 * Detect events from playback data
 * @param {Array} data - Array of playback data points
 * @returns {Array} Array of detected events
 */
function detectEventsFromData(data) {
  if (!data || data.length === 0) return [];
  
  const events = [];
  let currentEvent = null;
  
  for (let i = 0; i < data.length; i++) {
    const point = data[i];
    const nextPoint = data[i + 1];
    
    if (!point.gps_time) continue;
    
    const speed = parseFloat(point.speed) || 0;
    const status = point.vehicle_status || '';
    const soc = parseFloat(point.soc) || 0;
    const timestamp = new Date(point.gps_time);
    
    // Determine event type for this point using industry conventions
    let eventType = 'moving';
    let eventLabel = 'Moving';
    
    // Priority 1: Charging (Blue) - Check if actively charging
    if (status === 'Charging' || (speed < EVENT_THRESHOLDS.SPEED_THRESHOLD && soc > 0 && nextPoint && parseFloat(nextPoint.soc) > soc + EVENT_THRESHOLDS.CHARGING_SOC_INCREASE)) {
      eventType = 'charging';
      eventLabel = 'Charging';
    } 
    // Priority 2: Stopped (Red) - Completely stopped
    else if (speed < EVENT_THRESHOLDS.SPEED_THRESHOLD) {
      eventType = 'stopped';
      eventLabel = 'Stopped';
    } 
    // Priority 3: Idling (Orange) - Moving but very slow (inefficient)
    else if (speed < 5) {
      eventType = 'idling';
      eventLabel = 'Idling';
    }
    // Default: Moving (Green) - Normal operation
    else {
      eventType = 'moving';
      eventLabel = 'Moving';
    }
    
    // Group consecutive points of same type into events
    if (!currentEvent || currentEvent.type !== eventType) {
      // Save previous event if it exists
      if (currentEvent) {
        events.push(currentEvent);
      }
      
      // Start new event
      currentEvent = {
        type: eventType,
        label: eventLabel,
        startTime: timestamp,
        endTime: timestamp,
        startIndex: i,
        endIndex: i,
        points: [point]
      };
    } else {
      // Continue current event
      currentEvent.endTime = timestamp;
      currentEvent.endIndex = i;
      currentEvent.points.push(point);
    }
  }
  
  // Add final event
  if (currentEvent) {
    events.push(currentEvent);
  }
  
  // Post-process events to identify specific types
  const processedEvents = events.map(event => {
    const durationSeconds = (new Date(event.endTime) - new Date(event.startTime)) / 1000;
    
    // Classify stopped events
    if (event.type === 'stopped') {
      if (durationSeconds >= EVENT_THRESHOLDS.UNPLANNED_STOP_SECONDS) {
        event.label = `Unplanned Stop (${Math.round(durationSeconds / 60)}min)`;
        event.type = 'unplanned_stop';
      } else {
        event.label = `Brief Stop (${Math.round(durationSeconds / 60)}min)`;
      }
    }
    
    // Classify charging events
    if (event.type === 'charging') {
      if (durationSeconds >= EVENT_THRESHOLDS.CHARGING_OVER_SECONDS) {
        event.label = `Charging (${Math.round(durationSeconds / 60)}min - Extended)`;
      } else {
        event.label = `Charging (${Math.round(durationSeconds / 60)}min)`;
      }
    }
    
    event.duration = durationSeconds;
    return event;
  });
  
  console.log(`✅ Detected ${processedEvents.length} events from ${data.length} data points`);
  return processedEvents;
}

/**
 * Add event blocks to the timeline
 * @param {Array} events - Array of event objects with {startTime, endTime, type, label}
 */
function addEventBlocksToTimeline(events) {
  const eventsContainer = document.getElementById('eventsContainer');
  
  console.log('🎨 addEventBlocksToTimeline called with', events.length, 'events');
  console.log('📦 eventsContainer:', eventsContainer);
  console.log('📊 playbackData length:', playbackData.length);
  
  if (!eventsContainer) {
    console.error('❌ eventsContainer not found!');
    return;
  }
  
  if (!playbackData.length) {
    console.error('❌ playbackData is empty!');
    return;
  }
  
  const journeyStart = new Date(playbackData[0].gps_time).getTime();
  const journeyEnd = new Date(playbackData[playbackData.length - 1].gps_time).getTime();
  const journeyDuration = journeyEnd - journeyStart;
  
  console.log('⏰ Journey duration:', journeyDuration, 'ms');
  
  // Clear existing event blocks
  eventsContainer.innerHTML = '';
  console.log('🧹 Cleared existing event blocks');
  
  // Industry-standard event type colors
  const eventColors = {
    'charging': 'bg-blue-500',            // Blue for charging (EV/UI standard)
    'moving': 'bg-green-500',             // Green for moving (healthy operation)
    'unplanned_stop': 'bg-red-600',       // Red for unplanned stops (urgent)
    'stopped': 'bg-red-500',              // Red for stopped (attention needed)
    'idling': 'bg-orange-400',            // Orange for idling (caution/inefficiency)
    'idle': 'bg-orange-400',              // Orange for idle (caution/inefficiency)
    'maintenance': 'bg-purple-400'        // Purple for maintenance
  };
  
  events.forEach((event, index) => {
    const eventStart = new Date(event.startTime).getTime();
    const eventEnd = new Date(event.endTime).getTime();
    
    // Calculate position and width as percentage
    const leftPercent = ((eventStart - journeyStart) / journeyDuration) * 100;
    const widthPercent = Math.max(((eventEnd - eventStart) / journeyDuration) * 100, 0.5); // Minimum 0.5% width for visibility
    
    console.log(`🎨 Event ${index + 1}/${events.length}: ${event.type} at ${leftPercent.toFixed(2)}% width ${widthPercent.toFixed(2)}%`);
    
    const colorClass = eventColors[event.type] || 'bg-gray-400';
    const eventBlock = document.createElement('div');
    eventBlock.className = `absolute ${colorClass} opacity-80 hover:opacity-100 transition-all cursor-pointer z-10`;
    eventBlock.style.left = `${leftPercent}%`;
    eventBlock.style.width = `${widthPercent}%`;
    eventBlock.style.height = '100%';
    eventBlock.style.borderRadius = '2px';
    eventBlock.title = `${event.label}\n${formatTime(new Date(event.startTime))} - ${formatTime(new Date(event.endTime))}`;
    // Add border for moving (white) events for visibility
    if (event.type === 'moving') {
      eventBlock.style.border = '2px solid #cbd5e1'; // slate-300
    }
    eventsContainer.appendChild(eventBlock);
  });
  
  console.log(`✅ Added ${events.length} event blocks to timeline`);
}

// Export for future use
window.addEventBlocksToTimeline = addEventBlocksToTimeline;
window.detectEventsFromData = detectEventsFromData;

// ===================================================
// PLAYBACK PATH VISUALIZATION WITH COLOR-CODED SEGMENTS
// ===================================================

function drawPlaybackPath() {
  if (!playbackData.length) return;

  // Clear existing layers
  if (playbackPolyline) {
    playbackMap.removeLayer(playbackPolyline);
    playbackPolyline = null;
  }
  
  // Clear existing segments
  playbackPolylineSegments.forEach(segment => {
    if (segment.polyline) {
      playbackMap.removeLayer(segment.polyline);
    }
  });
  playbackPolylineSegments = [];
  
  if (playbackMarker) {
    playbackMap.removeLayer(playbackMarker);
  }

  // Industry-standard polyline colors (matching timeline and conventions)
  const eventPolylineColors = {
    'charging': INDUSTRY_COLORS.CHARGING,      // Blue for charging
    'moving': INDUSTRY_COLORS.MOVING,          // Green for normal movement
    'unplanned_stop': INDUSTRY_COLORS.STOPPED, // Red for unplanned stops
    'stopped': INDUSTRY_COLORS.STOPPED,        // Red for brief stops
    'idling': INDUSTRY_COLORS.IDLING,          // Orange for idling
    'idle': INDUSTRY_COLORS.IDLING,            // Orange for idle/slow
    'maintenance': '#a855f7'                   // Purple for maintenance
  };

  // Draw color-coded segments if events detected
  if (detectedEvents && detectedEvents.length > 0) {
    console.log('🎨 Drawing color-coded route segments...');
    
    detectedEvents.forEach(event => {
      if (!event.points || event.points.length === 0) return;
      
      const latlngs = event.points.map(point => [
        parseFloat(point.latitude),
        parseFloat(point.longitude)
      ]).filter(coords => !isNaN(coords[0]) && !isNaN(coords[1]));
      
      if (latlngs.length < 2) return; // Need at least 2 points for a line
      
      const color = eventPolylineColors[event.type] || '#6b7280'; // Default gray
      
      const segment = L.polyline(latlngs, {
        color: color,
        weight: 5,
        opacity: 0.8,
        lineJoin: 'round',
        lineCap: 'round'
      }).addTo(playbackMap);
      
      // Add popup with event info
      segment.bindPopup(`
        <div class="font-sans">
          <div class="font-semibold text-sm">${event.label}</div>
          <div class="text-xs text-gray-600 mt-1">
            ${formatTime(new Date(event.startTime))} - ${formatTime(new Date(event.endTime))}
          </div>
          <div class="text-xs text-gray-500 mt-1">
            Duration: ${Math.round(event.duration / 60)} minutes
          </div>
        </div>
      `);
      
      playbackPolylineSegments.push({
        event: event,
        polyline: segment
      });
    });
    
    console.log(`✅ Drew ${playbackPolylineSegments.length} color-coded route segments`);
    
    // Fit map to all segments
    if (playbackPolylineSegments.length > 0) {
      const group = L.featureGroup(playbackPolylineSegments.map(s => s.polyline));
      playbackMap.fitBounds(group.getBounds(), { padding: [20, 20] });
    }
    
  } else {
    // Fallback: Draw single blue polyline if no events detected
    console.log('📍 Drawing single-color route (no events detected)');
    
    const latlngs = playbackData.map(point => [
      parseFloat(point.latitude),
      parseFloat(point.longitude)
    ]).filter(coords => !isNaN(coords[0]) && !isNaN(coords[1]));

    if (latlngs.length === 0) return;

    // Draw the full path
    playbackPolyline = L.polyline(latlngs, {
      color: '#3b82f6',
      weight: 4,
      opacity: 0.7
    }).addTo(playbackMap);

    // Fit map to path bounds
    playbackMap.fitBounds(playbackPolyline.getBounds(), { padding: [20, 20] });
  }

  // Create vehicle marker at starting position
  const startPoint = playbackData[0];
  if (startPoint && startPoint.latitude && startPoint.longitude) {
    const startPos = [parseFloat(startPoint.latitude), parseFloat(startPoint.longitude)];
    playbackMarker = L.marker(startPos, { icon: busIcon }).addTo(playbackMap);
  }

  // Update progress slider
  const progressSlider = document.getElementById('progressSlider');
  if (progressSlider) {
    progressSlider.max = playbackData.length - 1;
    progressSlider.value = 0;
  }

  updateProgressDisplay();
}

// ===================================================
// PLAYBACK CONTROLS WITH EVENT-BASED MOVEMENT
// ===================================================
/**
 * Start playback with intelligent event handling.
 * Vehicle will NOT move during RED (stopped) segments on the playbar.
 * Vehicle moves only during: GREEN (moving), BLUE (charging), ORANGE (idling).
 */
function playPlayback() {
  if (playbackInterval) return; // Already playing

  // Toggle button visibility
  const playBtn = document.getElementById('playBtn');
  const pauseBtn = document.getElementById('pauseBtn');
  
  playBtn.classList.add('hidden');
  pauseBtn.classList.remove('hidden');
  pauseBtn.classList.add('flex');

  playbackInterval = setInterval(() => {
    if (currentIndex >= playbackData.length - 1) {
      stopPlayback();
      return;
    }

    // ===================================================
    // CRITICAL: Event-based movement control
    // ===================================================
    // Find the current event for this data point
    const currentEvent = findEventAtIndex(currentIndex);
    
    if (currentEvent) {
      // Check if vehicle should move based on event type
      const shouldMove = shouldVehicleMoveInEvent(currentEvent.type);
      
      if (shouldMove) {
        // Move the vehicle normally for GREEN/BLUE/ORANGE segments
        currentIndex++;
        updateMarkerPosition();
        updateProgressDisplay();
      } else {
        // RED (stopped) segment - Skip to the end of this stopped event
        console.log(`⏭️ Skipping stopped event from index ${currentIndex} to ${currentEvent.endIndex}`);
        currentIndex = currentEvent.endIndex;
        updateMarkerPosition();
        updateProgressDisplay();
      }
    } else {
      // No event found, move normally (fallback)
      currentIndex++;
      updateMarkerPosition();
      updateProgressDisplay();
    }
  }, playbackSpeed);
}

/**
 * Find which event contains the given data point index.
 * @param {number} index - Data point index
 * @returns {object|null} Event object or null
 */
function findEventAtIndex(index) {
  if (!detectedEvents || detectedEvents.length === 0) return null;
  
  for (const event of detectedEvents) {
    if (index >= event.startIndex && index <= event.endIndex) {
      return event;
    }
  }
  return null;
}

/**
 * Determine if vehicle should move during this event type.
 * Following industry conventions:
 * - GREEN (moving): Vehicle moves ✅
 * - BLUE (charging): Vehicle stationary but can show position ✅
 * - RED (stopped): Vehicle should NOT animate ❌
 * - ORANGE (idling): Vehicle moves slowly ✅
 * 
 * @param {string} eventType - Event type (moving, charging, stopped, idling)
 * @returns {boolean} True if vehicle should move
 */
function shouldVehicleMoveInEvent(eventType) {
  switch (eventType) {
    case 'moving':
      return true;  // GREEN - Normal movement
    case 'charging':
      return true;  // BLUE - Show position (stationary but visible)
    case 'idling':
      return true;  // ORANGE - Slow movement
    case 'stopped':
    case 'unplanned_stop':
      return false; // RED - Do NOT move (skip entire segment)
    default:
      return true;  // Default to moving
  }
}

function pausePlayback() {
  if (playbackInterval) {
    clearInterval(playbackInterval);
    playbackInterval = null;
  }

  // Toggle button visibility
  const playBtn = document.getElementById('playBtn');
  const pauseBtn = document.getElementById('pauseBtn');
  
  pauseBtn.classList.add('hidden');
  pauseBtn.classList.remove('flex');
  playBtn.classList.remove('hidden');
  playBtn.classList.add('flex');
}

function stopPlayback() {
  pausePlayback();
  currentIndex = 0;
  updateMarkerPosition();
  updateProgressDisplay();
}

function resetPlayback() {
  stopPlayback();
  drawPlaybackPath();
}

function seekToPosition(value) {
  currentIndex = parseInt(value);
  updateMarkerPosition();
  updateProgressDisplay();
}

// Expose globally for timeline slider
window.seekToPosition = seekToPosition;

// ===================================================
// MARKER UPDATES & ANALYTICS INTEGRATION
// ===================================================
function updateMarkerPosition() {
  if (!playbackMarker || !playbackData[currentIndex]) return;

  const point = playbackData[currentIndex];
  const lat = parseFloat(point.latitude);
  const lng = parseFloat(point.longitude);

  if (isNaN(lat) || isNaN(lng)) return;

  playbackMarker.setLatLng([lat, lng]);

  // Update popup with current data
  const popupContent = `
    <strong>${point.registration_number || 'Vehicle'}</strong><br/>
    <strong>Time:</strong> ${new Date(point.gps_time).toLocaleString()}<br/>
    <strong>Speed:</strong> ${point.speed || 0} km/h<br/>
    <strong>Battery:</strong> ${point.soc || 'N/A'}%<br/>
    <strong>Lat/Lng:</strong> ${lat.toFixed(6)}, ${lng.toFixed(6)}
  `;
  
  playbackMarker.bindPopup(popupContent).openPopup();

  // Update real-time analytics during playback
  updatePlaybackAnalytics(point, currentIndex);
}

// ===================================================
// REAL-TIME ANALYTICS UPDATE DURING PLAYBACK
// ===================================================
function updatePlaybackAnalytics(currentPoint, currentIdx) {
  // Update current status with playback position data
  if (currentPoint) {
    updateElement('vehicleStatus', currentPoint.speed > 1 ? 'Moving' : 'Stopped');
    updateElement('vehicleSpeed', `${currentPoint.speed || 0} km/h`);
    updateElement('vehicleBattery', `${currentPoint.soc || 'N/A'}%`);
    updateElement('lastUpdate', formatDateTime(currentPoint.gps_time));
  }

  // Update trip analytics FROM START (index 0) TO CURRENT POSITION
  // This shows cumulative distance/time as vehicle moves forward
  const dataFromStartToCurrent = playbackData.slice(0, currentIdx + 1);
  
  if (dataFromStartToCurrent.length > 1) {
    const tripMetrics = calculateTripMetrics(dataFromStartToCurrent);
    updateElement('totalDistance', `${tripMetrics.totalDistance.toFixed(1)} km`);
    updateElement('tripDuration', formatDurationToHours(tripMetrics.duration));
    updateElement('avgSpeed', `${tripMetrics.avgSpeed.toFixed(1)} km/h`);
    updateElement('maxSpeed', `${tripMetrics.maxSpeed} km/h`);
    updateElement('stopsCount', tripMetrics.stopsCount);
  } else {
    // At the very start (index 0), show 0 distance
    updateElement('totalDistance', '0.0 km');
    updateElement('tripDuration', '0.0 hrs');
    updateElement('avgSpeed', '0.0 km/h');
    updateElement('maxSpeed', '0 km/h');
    updateElement('stopsCount', 0);
  }
}

// ===================================================
// ANALYTICS CALCULATION FUNCTIONS (FOR PLAYBACK)
// ===================================================
function calculateTripMetrics(data) {
  if (!data || data.length === 0) {
    return { totalDistance: 0, duration: 0, avgSpeed: 0, maxSpeed: 0, stopsCount: 0 };
  }
  
  let totalDistance = 0;
  let maxSpeed = 0;
  let stopsCount = 0;
  let totalSpeed = 0;
  let speedCount = 0;
  
  // Calculate distance between consecutive points
  for (let i = 1; i < data.length; i++) {
    const prev = data[i-1];
    const curr = data[i];
    
    if (prev.latitude && prev.longitude && curr.latitude && curr.longitude) {
      const distance = calculateDistance(
        prev.latitude, prev.longitude,
        curr.latitude, curr.longitude
      );
      totalDistance += distance;
    }
    
    // Track speeds
    if (curr.speed) {
      maxSpeed = Math.max(maxSpeed, curr.speed);
      totalSpeed += curr.speed;
      speedCount++;
      
      // Count stops (speed < 1 km/h)
      if (curr.speed < 1 && (i === 1 || data[i-1].speed >= 1)) {
        stopsCount++;
      }
    }
  }
  
  // Calculate duration (difference between first and last timestamp)
  // After reversal: data[0] is START (oldest), data[last] is END (newest)
  const startTime = new Date(data[0].gps_time);
  const endTime = new Date(data[data.length - 1].gps_time);
  const durationMs = endTime - startTime;
  const duration = Math.max(0, Math.round(durationMs / (1000 * 60))); // minutes, ensure positive
  
  const avgSpeed = speedCount > 0 ? totalSpeed / speedCount : 0;
  
  return {
    totalDistance,
    duration,
    avgSpeed,
    maxSpeed,
    stopsCount
  };
}

function calculateDistance(lat1, lon1, lat2, lon2) {
  const R = 6371; // Earth's radius in km
  const dLat = (lat2 - lat1) * Math.PI / 180;
  const dLon = (lon2 - lon1) * Math.PI / 180;
  const a = Math.sin(dLat/2) * Math.sin(dLat/2) +
            Math.cos(lat1 * Math.PI / 180) * Math.cos(lat2 * Math.PI / 180) *
            Math.sin(dLon/2) * Math.sin(dLon/2);
  const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1-a));
  return R * c;
}

function updateElement(id, value) {
  const element = document.getElementById(id);
  if (element) {
    element.textContent = value;
  }
}

function formatDateTime(dateString) {
  if (!dateString) return 'N/A';
  try {
    return new Date(dateString).toLocaleString();
  } catch {
    return 'Invalid Date';
  }
}

/**
 * Format duration from minutes to hours display
 * Matches the format used by analytics API
 * @param {number} minutes - Duration in minutes
 * @returns {string} Formatted string like "2.5 hrs" or "0.8 hrs"
 */
function formatDurationToHours(minutes) {
  if (!minutes || minutes === 0) return '0.0 hrs';
  const hours = minutes / 60;
  return `${hours.toFixed(1)} hrs`;
}

function updateProgressDisplay() {
  const progressSlider = document.getElementById('progressSlider');
  const progressIndicator = document.getElementById('progressIndicator');

  // Update progress slider value
  if (progressSlider) {
    progressSlider.value = currentIndex;
  }

  // Update progress indicator position (playhead)
  if (progressIndicator && playbackData.length > 0) {
    const percentage = (currentIndex / (playbackData.length - 1)) * 100;
    progressIndicator.style.left = `${percentage}%`;
    
    // Debug logging (can be removed after testing)
    if (currentIndex % 10 === 0) { // Log every 10th update to avoid spam
      console.log(`📍 Progress: ${percentage.toFixed(1)}% (${currentIndex}/${playbackData.length - 1})`);
    }
  } else {
    if (!progressIndicator) {
      console.error('❌ progressIndicator element not found!');
    }
  }
}

// ===================================================
// UTILITY FUNCTIONS
// ===================================================
function showSpinner(show, message = 'Please wait') {
  // Use global loading functions from base.html
  if (show) {
    window.showLoading?.(message);
  } else {
    window.hideLoading?.();
  }
}

// ===================================================
// GLOBAL ACCESS
// ===================================================
window.initializeVehiclePlayback = initializeVehiclePlayback;
window.seekToPosition = seekToPosition;