# El Grande Android

This Android app runs the current El Grande shop desk, outreach/inbox service, and authenticated Qwen controller from the repository's current source in local Python servers and SQLite databases. The APK includes the current inbox, email drafts, campaigns, email send/receive flows, and the Qwen controller. It is not the older 0.14.0 gold dashboard branch.

The Android project uses Chaquopy and an embedded WebView for the existing app screens. The shop desk binds to phone loopback on port 8765, outreach/inbox binds to 5050, and the authenticated Qwen controller binds to 8766. The APK bundles the Android ARM64 Ollama 0.6.7 runtime and its `libc++_shared.so` dependency in the app native-library directory used by the runtime linker. El Grande starts its local foreground service on launch using the Android runtime's app-private binary directory and environment; the Settings model action can set up Ollama, wait for its API, and then download the selected Qwen model. Ollama output is captured and startup failures are shown in the model card. The runtime binds only to `127.0.0.1:11434`. No companion app or model website is required. Email actions use the configured Gmail SMTP/IMAP connection from the app's private settings. The Android build bundles `tzdata` so `America/Detroit` is available when the dashboard renders.

## Build

Run GitHub Actions **El Grande Android APK** on this branch, or stage the pinned runtime with `bash fetch-ollama-runtime.sh` and use `gradle :app:assembleDebug` from this directory with Java 17, Android SDK 35, and Python 3.12 installed. The workflow publishes a debug APK artifact.

## Android scope

Shop desk routes and UI come from current main, including work orders, inventory, payments, cashbook, appointments, POS, and current dashboard styling. The outreach service and Qwen controller use private app storage; the sender email is refreshed from the same saved settings file at each draft. Desktop-only systemd scheduling is not started by this Android app. Third-party email connections still need device configuration.

Each Android install has its own private database. Uninstalling the app removes those local records. Keep the same release signing key for in-place upgrades.
