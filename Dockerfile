FROM node:24-bookworm-slim AS ui
WORKDIR /ui
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY transport.py contracts.py .
COPY gateway/ gateway/
COPY simulator/ simulator/
COPY server/ server/
COPY db/ db/
COPY --from=ui /ui/dist web/dist
