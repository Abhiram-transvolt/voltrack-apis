// ===================================================
// playback.js
// Handles vehicle playback visualization.
// Triggered from map.js via window.enterPlaybackMode().
// 
// INDUSTRY COLOR CONVENTIONS:
// - GREEN = Moving (healthy operation)
// - RED = Stopped (urgent attention, exception)
// - BLUE = Charging (EV/UI blue for electricity)
// - ORANGE = Idling (caution, inefficiency)
// ===================================================

import { fetchVehicleOneDay } from './api_handler.js';
import { addGeofences } from "./geofence.js";

let playbackMap, playbackPolyline, playbackMarker;
let playbackData = [];
let currentIndex = 0;
let playbackInterval = null;
let playbackSpeed = 500; // ms per frame
let playbackContainer;

// Industry-standard colors
const INDUSTRY_COLORS = {
  MOVING: '#22c55e',    // Green
  STOPPED: '#ef4444',   // Red
  CHARGING: '#3b82f6',  // Blue
  IDLING: '#fb923c'     // Orange
};


// Bus icon
const busIcon = L.icon({
  iconUrl: '/static/livetracker/images/truck.png',
  iconSize: [40, 40],
  iconAnchor: [20, 40],
  popupAnchor: [0, -40],
});

// ===================================================
// 1️⃣ MAIN ENTRY POINT
// ===================================================
window.enterPlaybackMode = async function (registration_number) {
  try {
    // console.log(`🎬 Entering playback mode for ${registration_number}...`);
    showSpinner(true);

    // ✅ Corrected: Fetch playback data using the proper query param
    const data = await fetchVehicleOneDay(registration_number);

    if (!Array.isArray(data) || data.length === 0) {
      throw new Error('No playback data found.');
    }

    playbackData = data;
    setupPlaybackUI();
    drawPlaybackPath();
    showSpinner(false);

  } catch (err) {
    console.error('❌ Playback error:', err);
    alert('Playback failed: ' + err.message);
    showSpinner(false);
    exitPlaybackMode();
  }
};

// ===================================================
// 2️⃣ UI SETUP
// ===================================================
function setupPlaybackUI() {
  const oldContainer = document.getElementById('playbackContainer');
  if (oldContainer) oldContainer.remove();

  playbackContainer = document.createElement('div');
  playbackContainer.id = 'playbackContainer';
  playbackContainer.style.cssText = `
    position: fixed;
    top: 0; left: 0;
    width: 100vw; height: 100vh;
    background: #f8f9fa;
    z-index: 99999;
    display: flex;
    flex-direction: column;
  `;
  document.body.appendChild(playbackContainer);

  // Toolbar
  const toolbar = document.createElement('div');
  toolbar.style.cssText = `
    display: flex;
    justify-content: center;
    align-items: center;
    gap: 12px;
    padding: 10px;
    background: #ffffff;
    border-bottom: 1px solid #ddd;
  `;
  playbackContainer.appendChild(toolbar);

  const makeBtn = (label, cb) => {
    const btn = document.createElement('button');
    btn.textContent = label;
    btn.style.cssText = `
      padding: 6px 12px;
      font-size: 14px;
      border-radius: 6px;
      cursor: pointer;
      border: 1px solid #ccc;
      background: #f5f5f5;
    `;
    btn.addEventListener('click', cb);
    toolbar.appendChild(btn);
  };

  makeBtn('⏯️ Play/Pause', togglePlayback);
  makeBtn('⏮️ Reset', resetPlayback);
  makeBtn('⏩ Speed+', increaseSpeed);
  makeBtn('⏬ Speed-', decreaseSpeed);
  makeBtn('↩️ Back', exitPlaybackMode);

  // Map area
  const mapDiv = document.createElement('div');
  mapDiv.id = 'playbackMap';
  mapDiv.style.cssText = `flex-grow: 1; width: 100%;`;
  playbackContainer.appendChild(mapDiv);

  // Initialize playback map
  playbackMap = L.map(mapDiv).setView([20.59, 78.96], 5);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; OpenStreetMap contributors'
  }).addTo(playbackMap);

  // ✅ Add geofences overlay
  addGeofences(playbackMap);
}





// ===================================================
// 3️⃣ DRAW PATH AND MARKER
// ===================================================
function drawPlaybackPath() {
  const latlngs = playbackData
    .filter(pt => pt.latitude && pt.longitude)
    .map(pt => [parseFloat(pt.latitude), parseFloat(pt.longitude)]);

  if (!latlngs.length) {
    alert('No valid coordinates found.');
    return;
  }

  if (playbackPolyline) playbackMap.removeLayer(playbackPolyline);
  playbackPolyline = L.polyline(latlngs, {
    color: INDUSTRY_COLORS.MOVING,  // Green for general route path
    weight: 4,
    opacity: 0.7,
  }).addTo(playbackMap);

  playbackMap.fitBounds(playbackPolyline.getBounds(), { padding: [30, 30] });

  if (playbackMarker) playbackMap.removeLayer(playbackMarker);
  playbackMarker = L.marker(latlngs[0], { icon: busIcon }).addTo(playbackMap);
  playbackMarker.bindPopup(`Start: ${playbackData[0].gps_time}`).openPopup();

  currentIndex = 0;
}

// ===================================================
// 4️⃣ PLAYBACK CONTROLS
// ===================================================
function startPlayback() {
  if (playbackInterval) return;
  // console.log('▶️ Playback started at speed:', playbackSpeed, 'ms/frame');
  playbackInterval = setInterval(() => {
    if (currentIndex >= playbackData.length - 1) {
      stopPlayback();
      // console.log('⏹️ Playback finished.');
      return;
    }
    currentIndex++;
    const pt = playbackData[currentIndex];
    const lat = parseFloat(pt.latitude);
    const lng = parseFloat(pt.longitude);
    if (lat && lng) {
      playbackMarker.setLatLng([lat, lng]);
      playbackMarker.bindPopup(`
       <strong>GPS Time:</strong> ${pt.gps_time}<br/>
      <strong>Event Time:</strong> ${pt.event_datetime}<br/>
      <strong>Speed:</strong> ${pt.speed ?? 'N/A'} km/h<br/>
      <strong>SOC:</strong> ${pt.soc ?? 'N/A'}%<br/>
      <strong>Latitude:</strong> ${pt.latitude}<br/>
      <strong>Longitude:</strong> ${pt.longitude}<br/>
      <strong>Altitude:</strong> ${pt.altitude ?? 'N/A'} m<br/>
      <strong>Address:</strong> ${pt.address ?? 'N/A'}<br/>
      <strong>Odometer:</strong> ${pt.odometer ?? 'N/A'} km<br/>
      <strong>Heading:</strong> ${pt.head ?? 'N/A'}°<br/>
      `);
      playbackMap.panTo([lat, lng], { animate: true });
    }
  }, playbackSpeed);
}

function stopPlayback() {
  clearInterval(playbackInterval);
  playbackInterval = null;
  // console.log('⏸️ Playback paused.');
}

function togglePlayback() {
  playbackInterval ? stopPlayback() : startPlayback();
}

function resetPlayback() {
  stopPlayback();
  if (!playbackData.length) return;
  currentIndex = 0;
  const pt = playbackData[0];
  playbackMarker.setLatLng([pt.latitude, pt.longitude]);
  playbackMarker.bindPopup(`Start: ${pt.gps_time}`).openPopup();
  playbackMap.panTo([pt.latitude, pt.longitude]);
}

function increaseSpeed() {
  if (playbackSpeed > 100) playbackSpeed -= 100;
  restartPlayback();
}

function decreaseSpeed() {
  playbackSpeed += 100;
  restartPlayback();
}

function restartPlayback() {
  if (playbackInterval) {
    stopPlayback();
    startPlayback();
  }
  // console.log(`⚙️ Playback speed adjusted: ${playbackSpeed} ms/frame`);
}

// ===================================================
// 5️⃣ EXIT BACK TO LIVE MAP
// ===================================================
function exitPlaybackMode() {
  stopPlayback();
  if (playbackContainer) playbackContainer.remove();
  // console.log('↩️ Returning to live map mode.');
  if (window.LiveMap) window.LiveMap.map.invalidateSize();
}

// ===================================================
// 6️⃣ SPINNER HANDLER (Shared from map.js)
// ===================================================
function showSpinner(show) {
  let spinner = document.getElementById('globalSpinner');
  if (!spinner && show) {
    spinner = document.createElement('div');
    spinner.id = 'globalSpinner';
    spinner.className = 'fixed inset-0 flex items-center justify-center bg-white bg-opacity-75 z-[999999]';
    spinner.innerHTML = `<div class="animate-spin rounded-full h-16 w-16 border-t-4 border-blue-500"></div>`;
    document.body.appendChild(spinner);
  }
  if (spinner && !show) spinner.remove();
}
