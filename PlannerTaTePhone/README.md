# PlannerTaTe для телефона (Android)

Исходники приложения-компаньона PlannerTaTe (Kotlin, WebView). Полный исходный код —
в этом же репозитории, лицензия **GPL v3** (см. `../LICENSE`).

## Что внутри

- `app/src/main/java/com/plannertate/phone/` — экраны и логика (главный экран, планировщик в WebView,
  чаты Hermes/Codex, будильники, синхронизация с ПК, голосовой ввод).
- `native/` — распознавание речи: `tinyasr` (копия исходников библиотеки, GPL v3,
  <https://github.com/dkaraush/tinyasr>), `tinyasr_jni` (JNI-мост, cdylib) и `hosttest` (проверка на ПК).
- `app/src/main/assets/speech/` — модель `en-ru-uk.tzf.gz` (GPL v3, TinyASR) и Silero VAD
  (`silero_vad.onnx.gz`, MIT); при сборке aapt2 сам распаковывает их в APK.
- `app/src/main/jniLibs/arm64-v8a/libtinyasr_jni.so` — собранная нативная библиотека.

## Сборка

1. Нативная часть (нужны Rust и Android NDK):

   ```bash
   export PATH="$HOME/.cargo/bin:$PATH"
   export ANDROID_NDK_HOME="<путь к android-ndk-r27c>"
   cd native/tinyasr_jni
   cargo ndk -t arm64-v8a -o ../../app/src/main/jniLibs build --release
   ```

2. APK (Android Studio JBR или любая JDK 17+):

   ```bash
   JAVA_HOME="<путь к jbr>" sh gradlew assembleDebug --console=plain
   ```

   Результат — `app/build/outputs/apk/debug/app-debug.apk`.

## Голосовой ввод

Значки RU и EN в чате и в форме новой задачи: запись с микрофона → `TinyAsr.kt` (JNI) →
`tinyasr` на устройстве (модель `en-ru-uk`), текст появляется в поле по мере распознавания.
