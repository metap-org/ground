#!/usr/bin/env bash
# node-cert.sh <thư mục> <tên> <SAN, phẩy> <số ngày> <ký lại khi còn dưới số ngày>
# Tạo hoặc ký lại <tên>.key, <tên>.crt. In CHANGED khi có chứng chỉ mới.
set -euo pipefail
umask 077
cd "$1"; n="$2" san="$3" days="$4" renew="$5"
if [ -s "$n.crt" ] && [ -s "$n.key" ] && [ "$(cat "$n.san" 2>/dev/null)" = "$san" ] \
  && openssl x509 -in "$n.crt" -noout -checkend $((renew * 86400)) >/dev/null \
  && openssl verify -CAfile ca.crt "$n.crt" >/dev/null 2>&1; then exit 0; fi
[ -s "$n.key" ] || openssl ecparam -name prime256v1 -genkey -noout -out "$n.key"
printf 'subjectAltName=%s\nextendedKeyUsage=serverAuth,clientAuth\nkeyUsage=critical,digitalSignature\nbasicConstraints=critical,CA:false\n' "$san" >"$n.ext"
openssl req -new -key "$n.key" -subj "/CN=$n" |
  openssl x509 -req -CA ca.crt -CAkey ca.key -set_serial "0x01$(openssl rand -hex 15)" -days "$days" -sha256 -extfile "$n.ext" -out "$n.crt.new" 2>/dev/null
mv "$n.crt.new" "$n.crt"
printf '%s' "$san" >"$n.san"; rm -f "$n.ext"
echo CHANGED
