FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

COPY . .

# Django's own control tables (auth_user, sessions, admin log) live in this
# SQLite file, mounted from a PersistentVolume at runtime — see
# helm/templates/admin-deployment.yaml. Defaulted here so `docker run`
# without the volume still works for a quick local check.
ENV DJANGO_DB_PATH=/data/db.sqlite3
ENV PORT=8000

# Baked in at build time so the image needs no database connection just to
# gather its own static assets — collectstatic only touches STATIC_ROOT, it
# never touches the 'voltrack' database.
RUN mkdir -p /data && DJANGO_DEBUG=false VOLTRACK_PROD_DB_URL=postgresql://x:x@localhost/x \
    python manage.py collectstatic --noinput

CMD sh -c "python manage.py migrate --noinput && \
           python manage.py ensure_superuser && \
           gunicorn voltrack_admin.wsgi:application --bind 0.0.0.0:${PORT} --workers 2"
