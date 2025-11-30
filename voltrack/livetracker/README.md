# LiveTracker Django Application

A Django-based web application for vehicle tracking, analytics, and fleet management. Provides comprehensive vehicle telemetry analysis, trip tracking, and real-time monitoring capabilities.

## Features

- **Real-time Vehicle Tracking**: Live GPS tracking with map visualization
- **Trip Analytics**: Comprehensive trip analysis including distance, duration, and efficiency
- **Energy Efficiency Monitoring**: SOC (State of Charge) tracking and energy consumption analysis
- **Fleet Dashboard**: Multi-vehicle overview and management
- **Analytics API**: RESTful API for vehicle data and analytics

## Technology Stack

- **Backend**: Django 4.x, Python 3.8+
- **Database**: PostgreSQL, SQLite (development)
- **Frontend**: HTML, CSS, JavaScript (with map integration)
- **Task Queue**: Celery with Redis
- **APIs**: Django REST Framework

## Installation

### Prerequisites

```bash
# System requirements
python >= 3.8
postgresql >= 12
redis >= 6.0
```

### Setup

1. **Navigate to the Django project**:
```bash
cd dev_folder
```

2. **Install dependencies**:
```bash
pip install -r requirements.txt
```

3. **Environment Configuration**:
Create a `.env` file in the `voltrack/` directory:
```env
# Database
DATABASE_URL=postgresql://user:password@localhost:5432/livetracker
DEBUG=True
SECRET_KEY=your-secret-key-here

# Redis (for Celery)
REDIS_URL=redis://localhost:6379/0

# External APIs
EXTERNAL_API_BASE_URL=http://127.0.0.1:9081

# Media and Static files
MEDIA_ROOT=/path/to/media
STATIC_ROOT=/path/to/static
```

4. **Database Setup**:
```bash
python manage.py makemigrations
python manage.py migrate
python manage.py createsuperuser
```

5. **Run the Development Server**:
```bash
python manage.py runserver 8000
```

6. **Start Celery Worker** (in a separate terminal):
```bash
celery -A voltrack worker -l info
```

7. **Start Celery Beat** (for scheduled tasks):
```bash
celery -A voltrack beat -l info
```

## Application Structure

```
livetracker/
├── views.py                 # Main view controllers
├── urls.py                  # URL routing
├── models.py               # Database models (currently minimal)
├── analytics/              # Analytics engine
│   ├── analytics_service.py  # Main analytics logic
│   ├── distance_utils.py     # GPS and distance calculations
│   ├── soc_analytics.py      # Battery/energy analytics
│   └── energy_efficiency.py  # Efficiency calculations
├── static/                 # CSS, JS, images
└── templates/             # HTML templates
    └── livetracker/
        ├── all.html         # Fleet overview page
        ├── vehicle.html     # Single vehicle page
        └── logs.html        # System logs page
```

## Key Components

### Analytics Engine

The analytics engine provides comprehensive vehicle telemetry analysis:

#### 1. **Trip Analytics** (`distance_utils.py`)
- GPS coordinate parsing and validation
- Trip segmentation and detection
- Distance calculations using Haversine formula
- Speed analysis and statistics

#### 2. **Energy Analytics** (`soc_analytics.py`)
- State of Charge (SOC) monitoring
- Battery health analysis
- Charging/discharging patterns
- Energy consumption tracking

#### 3. **Efficiency Calculations** (`energy_efficiency.py`)
- Energy consumption per kilometer
- Efficiency comparisons and benchmarks
- Performance optimization insights

### API Endpoints

#### Vehicle Analytics API
```
GET /livetracker/api/analytics/{registration_number}/
```

**Response Structure**:
```json
{
    "registration_number": "KA01AB1234",
    "current_status": {
        "status": "Moving",
        "soc": 85,
        "last_update": "2024-01-15 14:30:00",
        "location": {"lat": 12.9716, "lng": 77.5946},
        "driver_name": "John Doe"
    },
    "trip_analytics": {
        "total_distance": 125.5,
        "total_trips": 8,
        "average_trip_distance": 15.69,
        "max_speed": 65.2,
        "average_speed": 45.8
    },
    "soc_analytics": {
        "current_soc": 85,
        "min_soc": 15,
        "max_soc": 100,
        "average_soc": 67.3,
        "soc_trend": "stable"
    },
    "efficiency_metrics": {
        "energy_consumed": 45.2,
        "efficiency_per_km": 0.36,
        "efficiency_rating": "Good"
    }
}
```

### Web Views

#### 1. **Fleet Overview** (`/livetracker/`)
- Interactive map showing all vehicles
- Real-time status indicators
- Quick vehicle selection and filtering

#### 2. **Vehicle Details** (`/livetracker/{registration_number}/`)
- Detailed analytics dashboard
- Trip history and playback
- Real-time telemetry data
- Performance charts and graphs

#### 3. **System Logs** (`/livetracker/logs/`)
- Application logs and system status
- Error tracking and debugging information

## Configuration

### Django Settings

Key settings in `voltrack/settings.py`:

```python
# Database
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': 'livetracker',
        'USER': 'your_user',
        'PASSWORD': 'your_password',
        'HOST': 'localhost',
        'PORT': '5432',
    }
}

# Celery Configuration
CELERY_BROKER_URL = 'redis://localhost:6379/0'
CELERY_RESULT_BACKEND = 'redis://localhost:6379/0'

# External APIs
EXTERNAL_API_BASE_URL = 'http://127.0.0.1:<PORT>'
```

### URL Configuration

Main URL routing in `voltrack/urls.py`:
```python
urlpatterns = [
    path('admin/', admin.site.urls),
    path('livetracker/', include('livetracker.urls')),
    path('dashboard/', include('dashboard.urls')),
    path('api/', include('api.urls')),
]
```

## Development

### Running Tests
```bash
python manage.py test livetracker
```

### Code Style
The project follows PEP 8 style guidelines. Use tools like `flake8` or `black` for code formatting:
```bash
pip install black flake8
black .
flake8 .
```

### Database Migrations
When making model changes:
```bash
python manage.py makemigrations livetracker
python manage.py migrate
```

## Deployment

### Production Settings

1. **Environment Variables**:
```bash
export DEBUG=False
export ALLOWED_HOSTS=your-domain.com
export DATABASE_URL=postgresql://user:pass@prod-db:5432/livetracker
```

2. **Static Files**:
```bash
python manage.py collectstatic --noinput
```

3. **Web Server**: Use Gunicorn with Nginx:
```bash
pip install gunicorn
gunicorn voltrack.wsgi:application --bind 0.0.0.0:8000
```

### Docker Deployment

Create a `Dockerfile` in the project root:
```dockerfile
FROM python:3.9
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
CMD ["gunicorn", "voltrack.wsgi:application", "--bind", "0.0.0.0:8000"]
```

## Monitoring and Logging

### Application Logging
Logs are configured in Django settings and stored in the `logs/` directory:
- `django.log` - Application logs
- `celery.log` - Background task logs
- `analytics.log` - Analytics processing logs

### Performance Monitoring
- Database query optimization using Django Debug Toolbar
- Celery task monitoring via Flower
- Application performance monitoring with Django extensions

## Troubleshooting

### Common Issues

1. **Database Connection Errors**:
   - Check PostgreSQL service status
   - Verify database credentials in settings

2. **Celery Tasks Not Running**:
   - Ensure Redis is running
   - Check Celery worker logs
   - Verify CELERY_BROKER_URL setting

3. **Analytics API Errors**:
   - Check external API connectivity
   - Verify API endpoint URLs
   - Review analytics service logs

### Debug Mode
Enable debug logging by setting:
```python
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'file': {
            'level': 'DEBUG',
            'class': 'logging.FileHandler',
            'filename': 'logs/django_debug.log',
        },
    },
    'loggers': {
        'livetracker': {
            'handlers': ['file'],
            'level': 'DEBUG',
            'propagate': True,
        },
    },
}
```

## API Integration

The LiveTracker app integrates with external APIs for vehicle data:

- **Smart FastAPI**: Vehicle metadata and trip data
- **Live API**: Real-time telemetry and GPS data
- **External Telemetry APIs**: Direct integration with vehicle hardware

For API documentation and integration examples, see the main project README.