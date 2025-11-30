# 🧭 Directional Arrow Implementation Guide

## Overview
Replaced truck PNG images with **color-coded directional arrows** for better route visualization on the LiveTracker map.

---

## 🎨 Color Coding System

### **Blue Arrow (Dhar → Dhule)**
- **Direction**: Southward travel (heading 90° to 270°)
- **Route**: Dhar (22.6°N) to Dhule (21.0°N)
- **Color**: `#3b82f6` (Tailwind blue-500)

### **Green Arrow (Dhule → Dhar)**
- **Direction**: Northward travel (heading 270° to 90° through 0°)
- **Route**: Dhule (21.0°N) to Dhar (22.6°N)
- **Color**: `#10b981` (Tailwind green-500)

---

## 🔧 Technical Implementation

### 1. **Icon Size Scaling**
```javascript
function getIconSize(zoom) {
  const minSize = 35;
  const maxSize = 55;
  const scaleFactor = zoom / 14;
  const size = Math.max(minSize, Math.min(maxSize, minSize * scaleFactor));
  return [size, size];
}
```
- Dynamically scales arrows from 35px to 55px based on zoom level
- Prevents clutter at low zoom, ensures visibility at high zoom

### 2. **Color Determination Logic**
```javascript
function getArrowColor(heading, latitude) {
  const normalizedHeading = ((heading % 360) + 360) % 360;
  
  if (normalizedHeading >= 90 && normalizedHeading <= 270) {
    return '#3b82f6'; // Blue - southward (Dhar → Dhule)
  } else {
    return '#10b981'; // Green - northward (Dhule → Dhar)
  }
}
```
- Uses GPS heading to determine travel direction
- Normalizes heading to 0-360° range
- Simple quadrant-based color assignment

### 3. **SVG Arrow Icon**
```javascript
function createBusIcon(zoom, heading = 0, latitude = 0) {
  const size = getIconSize(zoom);
  const color = getArrowColor(heading, latitude);

  return L.divIcon({
    className: "custom-bus-icon",
    html: `
      <div style="transform: rotate(${heading}deg); transition: transform 0.3s ease;">
        <svg width="${size[0]}" height="${size[1]}" viewBox="0 0 24 24">
          <!-- White circle background for contrast -->
          <circle cx="12" cy="12" r="10" fill="white" fill-opacity="0.9" 
                  stroke="${color}" stroke-width="1.5"/>
          <!-- Directional arrow -->
          <path d="M12 5L12 19M12 5L8 9M12 5L16 9" 
                stroke="${color}" 
                stroke-width="2.5" 
                stroke-linecap="round" 
                stroke-linejoin="round"/>
        </svg>
      </div>
    `,
    iconSize: size,
    iconAnchor: [size[0] / 2, size[1] / 2],
    popupAnchor: [0, -size[1] / 2],
  });
}
```

---

## ✨ Key Features

### **Automatic Updates**
- Arrows update in real-time with vehicle position and heading
- Smooth rotation transitions (0.3s ease)
- Color changes automatically based on direction

### **Responsive Sizing**
- Scales with map zoom level
- Maintains readability at all zoom levels
- Consistent appearance across devices

### **High Contrast Design**
- White circular background for visibility
- Bold stroke width (2.5px) for clarity
- Colored border matching arrow color

---

## 🚀 Benefits

| Feature | Before (PNG) | After (SVG Arrows) |
|---------|-------------|-------------------|
| **Route Visibility** | ❌ Single color | ✅ Blue/Green segregation |
| **Direction Clarity** | ⚠️ Rotation only | ✅ Color + rotation |
| **File Size** | 🐌 External PNG | ⚡ Inline SVG (no HTTP request) |
| **Scalability** | ❌ Pixelation at zoom | ✅ Vector graphics (crisp) |
| **User Experience** | 😐 Generic | 😊 Route-aware |

---

## 📊 Usage Example

```javascript
// When creating/updating a marker:
const heading = parseFloat(latest.gps_heading || latest.heading || 0);
const lat = parseFloat(latest.latitude);

// Create icon with color based on direction
const icon = createBusIcon(map.getZoom(), heading, lat);
marker.setIcon(icon);
marker.heading = heading; // Store for zoom updates
```

---

## 🔄 Update Cycle

1. **Vehicle data received** → Extract heading and latitude
2. **getArrowColor()** → Determines blue (south) or green (north)
3. **createBusIcon()** → Generates SVG with correct color and rotation
4. **Marker updated** → Icon applied with smooth transition
5. **Zoom changes** → Icons re-rendered with new size, preserved color/heading

---

## 🎯 User Benefits

- **Quick Route Identification**: Instantly see Dhar-bound vs Dhule-bound vehicles
- **Fleet Monitoring**: Easily track traffic patterns and route imbalances
- **Visual Clarity**: No confusion about vehicle direction
- **Professional Appearance**: Clean, modern vector graphics

---

## 🛠️ Files Modified

- `livetracker/static/livetracker/js/map.js`
  - Updated `getIconSize()` - reduced icon size range
  - Added `getArrowColor()` - direction-based color logic
  - Updated `createBusIcon()` - SVG arrow implementation with color
  - Updated marker creation/update logic - pass latitude parameter
  - Updated zoom handler - preserve color on resize
  - Removed unused `busIcon` variable

---

## 📝 Notes

- Arrow points in the direction of vehicle heading (0° = North)
- Color is based on general direction (north/south quadrants)
- Heading data comes from GPS (gps_heading field)
- Fallback to 0° heading if GPS data unavailable
- Smooth 0.3s rotation transition prevents jarring updates
