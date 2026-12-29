#!/bin/sh
set -eu
umask 077
mkdir -p certs
cd certs
if [ -f ready ]; then exit 0; fi
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj /CN=DemoCA -keyout ca.key -out ca.crt
for name in broker server gw-01; do
  openssl req -newkey rsa:2048 -nodes -subj "/CN=$name" -keyout "$name.key" -out req.csr
  echo "subjectAltName=DNS:$name,DNS:localhost" > ext
  openssl x509 -req -in req.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 90 -extfile ext -out "$name.crt"
  mkdir -p "$name"
  cp ca.crt "$name.key" "$name.crt" "$name/"
done
rm req.csr ext ca.key
touch ready
