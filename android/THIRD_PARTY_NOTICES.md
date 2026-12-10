# Third-party runtime notice

El Grande Android includes the Ollama 0.6.7 ARM64 Android executable at
`app/src/main/assets/ollama/ollama-arm64-v8a`. The binary is distributed under
the MIT License; its license text is included beside the binary. The executable
was obtained from the ARM64 asset in OllamaServer v0.0.5 and is intended to run
locally as El Grande's Ollama service. Its SHA-256 is
`ca9947c902eb6ee875a74aafaecf9de1534623cbea641a530d654a35e1586785`.

Qwen model files are not bundled in the APK. El Grande downloads the selected
model from its in-app Qwen picker through the local Ollama API.
