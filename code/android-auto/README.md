# Streamnico Music for Android Auto

A small native Android app that puts the music app (server.py on :8091) in the car through Android Auto.
The car draws the screens; the app supplies the browse tree, search, voice and playback (Media3).

- Tabs: Playlists, Mixes (Top played + genre mixes), Recent albums, Artists. Every list starts with "Shuffle".
- Voice: "Hey Google, play BR Metal on Streamnico Music".
- Server: `http://streamnico:8091` (Tailscale), fallback home address; change both on the phone screen.
- targetSdk 34 on purpose (Android 15 denies audio focus to apps targeting 35 that start in the background).

Install (sideload): download the APK on the phone, allow installing from the browser, then in Android Auto:
Settings -> tap "Version" 10 times -> menu -> Developer settings -> enable "Unknown sources".

Build: `JAVA_HOME=$(brew --prefix openjdk@17) ANDROID_HOME=<sdk> ./gradlew assembleRelease`
Test (emulator, needs the music app reachable): `./gradlew connectedDebugAndroidTest -Pandroid.testInstrumentationRunnerArguments.server=http://10.0.2.2:18091`
