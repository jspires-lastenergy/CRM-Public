FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
RUN groupadd --system app && useradd --system --gid app app
COPY --chown=app:app . .
RUN mkdir -p /app/staticfiles && chown app:app /app/staticfiles
USER app
FROM base AS development
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
FROM base AS production
ENV APP_ENV=production DEV_LOGIN_ENABLED=false
RUN APP_ENV=development DJANGO_SECRET_KEY=collectstatic-build-only POSTGRES_DB=unused POSTGRES_USER=unused POSTGRES_PASSWORD=unused python manage.py collectstatic --noinput
EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--access-logfile", "-", "--error-logfile", "-", "--access-logformat", "%(h)s %(m)s %(U)s %(s)s %(L)s", "--timeout", "60"]
