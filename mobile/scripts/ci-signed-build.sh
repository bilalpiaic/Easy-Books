#!/usr/bin/env bash
# Build the Easy-Books Android app and, when Play credentials exist, upload it.
#
# Always syncs the Capacitor wrapper. When the Android SDK is present this
# produces an installable APK. A release AAB signed with ANDROID_KEYSTORE_*
# is what Google Play accepts. PLAY_SERVICE_ACCOUNT_JSON then uploads that
# AAB to the internal track (override with PLAY_TRACK).
set -euo pipefail
cd "$(dirname "$0")/.."

npm ci
if [ ! -d android ]; then npx cap add android; fi
if [ ! -d ios ]; then npx cap add ios || echo "ios template skipped (non-mac is fine)"; fi
npx cap sync

eval "$(python3 scripts/version_code.py --export)"
export ORG_GRADLE_PROJECT_VERSION_NAME="$VERSION_NAME"
export ORG_GRADLE_PROJECT_VERSION_CODE="$VERSION_CODE"
if [ -z "${PLAY_TRACK:-}" ]; then
  PLAY_TRACK=internal
fi
export PLAY_TRACK
echo "Android versionName=${VERSION_NAME} versionCode=${VERSION_CODE} track=${PLAY_TRACK}"

if [ -n "${ANDROID_KEYSTORE_BASE64:-}" ]; then
  if [ -z "${ANDROID_KEYSTORE_PASSWORD:-}" ] || [ -z "${ANDROID_KEY_ALIAS:-}" ] || [ -z "${ANDROID_KEY_PASSWORD:-}" ]; then
    echo "ANDROID_KEYSTORE_BASE64 is set but ANDROID_KEYSTORE_PASSWORD, ANDROID_KEY_ALIAS, or ANDROID_KEY_PASSWORD is empty." >&2
    exit 1
  fi
  mkdir -p /tmp/eb-keystore
  echo "$ANDROID_KEYSTORE_BASE64" | base64 -d > /tmp/eb-keystore/release.jks
  export ANDROID_KEYSTORE_FILE=/tmp/eb-keystore/release.jks
fi

if [ -z "${ANDROID_HOME:-}" ] && [ -z "${ANDROID_SDK_ROOT:-}" ]; then
  echo "Android SDK not installed — Capacitor sync only. No APK or AAB was built." >&2
  exit 1
fi
export ANDROID_HOME="${ANDROID_HOME:-$ANDROID_SDK_ROOT}"

mkdir -p dist
cd android
GRADLE=(./gradlew -PVERSION_NAME="$VERSION_NAME" -PVERSION_CODE="$VERSION_CODE")

if [ -n "${ANDROID_KEYSTORE_FILE:-}" ]; then
  "${GRADLE[@]}" bundleRelease assembleRelease
  shopt -s nullglob
  aab=(app/build/outputs/bundle/release/*.aab)
  apk=(app/build/outputs/apk/release/*.apk)
  if [ "${#aab[@]}" -eq 0 ] || [ "${#apk[@]}" -eq 0 ]; then
    echo "Gradle finished without a release AAB and APK." >&2
    exit 1
  fi
  cp "${aab[0]}" "../dist/Easy-Books-${VERSION_NAME}.aab"
  cp "${apk[0]}" "../dist/Easy-Books-${VERSION_NAME}.apk"
  echo "Signed release: ../dist/Easy-Books-${VERSION_NAME}.aab"
  if [ -n "${PLAY_SERVICE_ACCOUNT_JSON:-}" ]; then
    python3 ../scripts/play-publish.py \
      --aab "../dist/Easy-Books-${VERSION_NAME}.aab" \
      --version-name "$VERSION_NAME" \
      --track "${PLAY_TRACK:-internal}"
  else
    echo "PLAY_SERVICE_ACCOUNT_JSON is not set — AAB is signed but was not sent to Play."
  fi
else
  "${GRADLE[@]}" assembleDebug
  shopt -s nullglob
  apk=(app/build/outputs/apk/debug/*.apk)
  if [ "${#apk[@]}" -eq 0 ]; then
    echo "Gradle finished without a debug APK." >&2
    exit 1
  fi
  cp "${apk[0]}" "../dist/Easy-Books-${VERSION_NAME}-debug.apk"
  echo "No upload keystore — wrote a debug-signed APK only: ../dist/Easy-Books-${VERSION_NAME}-debug.apk"
  echo "Play upload needs ANDROID_KEYSTORE_* and PLAY_SERVICE_ACCOUNT_JSON."
fi
