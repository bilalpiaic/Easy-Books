# Easy-Books mobile shell (Capacitor)

Thin **iOS + Android** WebView around the existing Next.js PWA (#226 / #307).
This is **not** a React Native rewrite. Offline UX is the same Serwist service
worker, `/~offline` fallback, and `OfflineBanner` already in the web app.

## Point the WebView at the PWA

`npx cap sync` bakes the WebView origin into the native project. With
`CAPACITOR_SERVER_URL` unset or blank, that origin is
`https://app.easy-books.app`. Set the variable to another `https://` host to
override it. Set `CAPACITOR_SERVER_URL=off` to keep the local splash in
`www/index.html` (the cream page that only explains the shell).

```bash
cd mobile
npm ci
# optional override (blank already points at production):
# export CAPACITOR_SERVER_URL=https://your-easy-books-host
# export CAPACITOR_SERVER_URL=off
npx cap add android   # once
npx cap add ios       # once, on macOS for Xcode
npx cap sync
npx cap open android
npx cap open ios
```

`FRONTEND_ORIGIN` on the API must include that host. Capacitor local origins
(`capacitor://localhost`, `https://localhost`) are always added to CORS.

Uninstall the current Easy-Books app before sideloading a new APK. Android
rejects the update when the signing key differs (a debug sideload versus the
Play upload key) and reports "App not installed". The first launch needs a
network: the service worker and offline banner exist only after
`https://app.easy-books.app` has loaded once.

## Push (overdue / approvals)

After login, `CapacitorPush` in the dashboard layout requests permission and
`POST /api/devices` with the FCM/APNs token.

`emit_alert` fans out **only** for `overdue_invoice` and `approval_needed`.
Delivery:

| Env | Behaviour |
| --- | --- |
| unset | Hook runs, status `skipped_no_provider` (default / CI) |
| `PUSH_WEBHOOK_URL` | JSON POST `{token, platform, title, body, data}` |
| `FCM_SERVER_KEY` | Legacy FCM HTTP `https://fcm.googleapis.com/fcm/send` |

Tapping a notification opens `data.href` (same paths as the in-app bell).

## Store listing assets

See `store/STORE_LISTING.md`. Icons are copied from `frontend/public/icons/`.

## Android release and Play

`mobile/scripts/ci-signed-build.sh` runs from `.github/workflows/release.yml`
and from **Actions → Android**. The package id is `app.easybooks.mobile`.
`versionName` is `mobile/package.json`. `versionCode` is
`major * 10000 + minor * 100 + patch` (`3.3.1` → `30301`), so each release
sorts after the previous one on Play. Minor and patch stay below 100.

| Secrets / variables | Effect |
| --- | --- |
| none | Debug-signed APK on the GitHub Release (`Easy-Books-<version>-debug.apk`). Installable for sideload. Not sent to Play. |
| `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD` | Signed release AAB and APK (`Easy-Books-<version>.aab` / `.apk`). This keystore is the Play **upload** key. |
| those, plus `PLAY_SERVICE_ACCOUNT_JSON` | Uploads the AAB to the Play track in `PLAY_TRACK` (repository variable, default `internal`). |
| `CAPACITOR_SERVER_URL` (repository variable) | WebView origin baked in at `cap sync`. Blank uses `https://app.easy-books.app`. `off` keeps the local splash. |

Play Console cannot be created by the API. Once, in Play Console:

1. Create the app with package name `app.easybooks.mobile`.
2. Turn on Play App Signing and register the upload key from the keystore above.
3. Create a service account with the Play Console API permission and store its JSON in `PLAY_SERVICE_ACCOUNT_JSON`.
4. Finish the store listing (icon, feature graphic, screenshots). See `store/STORE_LISTING.md`.

The release workflow then puts the AAB on the internal track. Promote internal → production in Play Console, or set `PLAY_TRACK` to `production` after the listing is approved.

**Actions → Android** builds the same artifacts from the branch you select and attaches them to an existing GitHub Release (`release_tag`, default `v3.3.1`) without rebuilding the Windows and Linux installers. A blank `CAPACITOR_SERVER_URL` repository variable still opens `https://app.easy-books.app`.

iOS IPA signing still requires a macOS runner and Apple secrets (same pattern as Electron notarization in `release.yml`).
