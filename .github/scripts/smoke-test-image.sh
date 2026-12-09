#!/usr/bin/env bash
# Start the image as in production (read-only root filesystem, writable /tmp), annotate a plasmid with it, and
# compare its features with tests/test_files/pACYC184_expected_features.txt. Then check that every line it logged is
# JSON. Used by CI and by releases, on each architecture, so that the image gives the same annotations on all of them.
#
# Usage: .github/scripts/smoke-test-image.sh <image> [port]
set -euo pipefail

image="$1"
port="${2:-8000}"
name="plannotate-api-smoke-test"
expected="tests/test_files/pACYC184_expected_features.txt"
output="$(mktemp)"

docker rm -f "$name" > /dev/null 2>&1 || true
docker run -d --name "$name" -p "$port:8000" --read-only --tmpfs /tmp:rw,noexec,nosuid,size=256M "$image" > /dev/null
trap 'docker logs "$name"; docker rm -f "$name" > /dev/null' EXIT

for _ in $(seq 1 60); do
    curl -sf "http://localhost:$port/docs" > /dev/null && break
    sleep 1
done

curl -sSf -F "file=@tests/test_files/pACYC184.fa" "http://localhost:$port/annotate?circular=true" -o "$output"
head -n 1 "$output"

# Feature lines (type and location), labels and database references
if ! diff -u "$expected" <(grep -E '^     [^ ]|/label=|/db_xref=' "$output"); then
    echo "The features of pACYC184 differ from $expected" >&2
    exit 1
fi
echo "pACYC184: features as expected"

# Every line logged is a JSON object, and the annotation was logged as request_completed
logs="$(docker logs "$name" 2>&1)"
if ! jq -se 'all(type == "object")' <<< "$logs" > /dev/null; then
    echo "The logs are not all JSON objects" >&2
    exit 1
fi
if ! jq -se 'any(.message == "request_completed" and .route == "/annotate" and .status == 200)' <<< "$logs" \
    > /dev/null; then
    echo "The annotation was not logged as request_completed" >&2
    exit 1
fi
echo "Logs: JSON"
