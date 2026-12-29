#!/bin/sh
# CI only: separate TLS broker. No published ports, no production credentials.
set -eu
test "${GITHUB_ACTIONS:-}" = true
umask 077
sh deploy/certs.sh
mkdir certs/field
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=field-broker \
  -addext subjectAltName=DNS:field-broker,DNS:localhost \
  -keyout certs/field/server.key -out certs/field/server.crt
cp certs/field/server.crt certs/server/field-ca.crt
cat >certs/field/mosquitto.conf <<'CONF'
listener 8883
allow_anonymous false
password_file /tmp/users
certfile /field/server.crt
keyfile /field/server.key
CONF
cat >compose.override.yaml <<'YAML'
services:
  field-broker:
    image: eclipse-mosquitto:2.0.21
    user: "${DEMO_UID}:${DEMO_GID}"
    volumes:
      - ./certs/field:/field:ro
    entrypoint: ["sh","-ec","mosquitto_passwd -b -c /tmp/users check ci-only && exec mosquitto -c /field/mosquitto.conf"]
  server:
    environment:
      FIELD_MQTT_HOST: field-broker
      FIELD_MQTT_PREFIX: "farm/"
      FIELD_MQTT_USER: check
      FIELD_MQTT_PASSWORD: ci-only
YAML
