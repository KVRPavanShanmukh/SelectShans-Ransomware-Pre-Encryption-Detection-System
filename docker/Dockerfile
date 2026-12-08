# =====================================================
# Stage 0: TLS-Enabled PostgreSQL Database Service
# =====================================================
FROM postgres:16-alpine AS db
RUN apk add --no-cache openssl && \
    printf '#!/bin/sh\nset -e\nmkdir -p /var/lib/postgresql/ssl\nif [ ! -f /var/lib/postgresql/ssl/server.crt ]; then\n  openssl req -new -x509 -days 3650 -nodes -out /var/lib/postgresql/ssl/server.crt -keyout /var/lib/postgresql/ssl/server.key -subj "/CN=db"\nfi\nchown -R postgres:postgres /var/lib/postgresql/ssl\nchmod 600 /var/lib/postgresql/ssl/server.key\nchmod 644 /var/lib/postgresql/ssl/server.crt\nexec docker-entrypoint.sh postgres -c ssl=on -c ssl_cert_file=/var/lib/postgresql/ssl/server.crt -c ssl_key_file=/var/lib/postgresql/ssl/server.key "$@"\n' > /usr/local/bin/docker-postgres-ssl.sh && \
    chmod +x /usr/local/bin/docker-postgres-ssl.sh
ENTRYPOINT ["/usr/local/bin/docker-postgres-ssl.sh"]

# =====================================================
# Stage 1: Build the React Frontend Application
# =====================================================
FROM node:20-slim AS frontend-builder
WORKDIR /app
COPY frontend/package.json ./
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# =====================================================
# Stage 2: Backend Python Flask Service
# =====================================================
FROM python:3.10-slim AS backend
WORKDIR /app

# Install system dependencies (for reportlab/matplotlib compilation & healthcheck)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    libpng-dev \
    libjpeg-dev \
    libfreetype6-dev \
    && rm -rf /var/lib/apt/lists/*

# Copy and install python dependencies
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy backend files
COPY backend/ ./

# Run as dedicated non-root user
RUN addgroup --system --gid 10001 appgroup && \
    adduser --system --uid 10001 --ingroup appgroup --no-create-home appuser && \
    chown -R appuser:appgroup /app
USER appuser

EXPOSE 5000

ENV PYTHONUNBUFFERED=1
ENV FLASK_APP=app.py
ENV MPLCONFIGDIR=/tmp/matplotlib

# Single worker + multi-thread preserves in-memory detector heartbeat map
CMD ["gunicorn", "-b", "0.0.0.0:5000", "--workers", "1", "--threads", "4", "--timeout", "120", "app:app"]

# =====================================================
# Stage 3: Frontend Nginx Web Server (Non-Root)
# =====================================================
FROM nginx:alpine AS frontend

# Copy built frontend assets from Stage 1
COPY --from=frontend-builder /app/dist /usr/share/nginx/html

# Custom hardened nginx configuration & non-root directories
COPY docker/frontend/nginx.conf /etc/nginx/conf.d/default.conf
RUN sed -i -E 's|(/var)?/run/nginx\.pid|/tmp/nginx.pid|g' /etc/nginx/nginx.conf && \
    sed -i '/^user\s/d' /etc/nginx/nginx.conf && \
    chown -R nginx:nginx /var/cache/nginx /var/log/nginx /etc/nginx/conf.d /usr/share/nginx/html

USER nginx

EXPOSE 8080

CMD ["nginx", "-g", "daemon off;"]
