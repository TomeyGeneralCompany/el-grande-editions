#!/usr/bin/env bash
set -euo pipefail

ANDROID_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ASSET_DIR="$ANDROID_DIR/app/src/main/assets/ollama"
JNILIBS_DIR="$ANDROID_DIR/app/src/main/jniLibs/arm64-v8a"
APK_FILE="$(mktemp)"
OLLAMA_TMP="$JNILIBS_DIR/libollama.so.new"
trap 'rm -f "$APK_FILE" "$OLLAMA_TMP"' EXIT

mkdir -p "$ASSET_DIR" "$JNILIBS_DIR"
curl --fail --silent --show-error --location --retry 3 \
    "https://github.com/sunshine0523/OllamaServer/releases/download/v0.0.5/app-arm64-v8a-release.apk" \
    --output "$APK_FILE"

echo "bdbdaf2b0c03b044598637318f49f049ca6a4542f47a67661a75716e89ec6f82  $APK_FILE" | sha256sum --check --status
unzip -p "$APK_FILE" assets/arm64-v8a/ollama > "$OLLAMA_TMP"
echo "ca9947c902eb6ee875a74aafaecf9de1534623cbea641a530d654a35e1586785  $OLLAMA_TMP" | sha256sum --check --status
chmod 755 "$OLLAMA_TMP"
mv "$OLLAMA_TMP" "$JNILIBS_DIR/libollama.so"
rm -f "$ASSET_DIR/ollama-arm64-v8a"

test -f "$JNILIBS_DIR/libc++_shared.so"
test "$(tr -d '\r\n' < "$ASSET_DIR/version.txt")" = "0.6.7"
echo "Staged the pinned ARM64 Ollama 0.6.7 runtime into jniLibs/arm64-v8a/libollama.so."
