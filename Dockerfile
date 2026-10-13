FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN pip install --upgrade pip
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Admin panel (embedded at /admin, see admin_embed.py): gather its static
# files at build time. Only touches STATIC_ROOT, never a database.
RUN DJANGO_DEBUG=false VOLTRACK_PROD_DB_URL=postgresql://x:x@localhost/x \
    python admin_panel/manage.py collectstatic --noinput

ENV PORT=8017

# `prepare` creates the admin's own SQLite tables and first login once, before
# the workers start (so they don't race on the file). It never blocks startup.
CMD sh -c "python admin_embed.py prepare; uvicorn main:app --host 0.0.0.0 --port ${PORT} --workers 2"