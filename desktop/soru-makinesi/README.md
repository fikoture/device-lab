# Soru Makinesi (desktop)

A small desktop window (Electron) around the quiz page on your own AI server (`ai/quiz`). Download the installer from
this repo's **Releases** page: `.dmg` for Mac, `.exe` for Windows.

- First launch asks for the server address: at home `http://192.168.1.2:8091`, away from home your Tailscale address
  (`https://<server>.<tailnet>.ts.net`). Change it later from the menu: Soru Makinesi > Sunucu adresini degistir.
- The app only shows your own server inside its window; other links open in your normal browser. The page has no
  access to your files (no Node integration, sandboxed).
- Not code-signed: on Mac right-click > Open the first time; on Windows SmartScreen > More info > Run anyway.

Build locally: `npm ci && npm run dist`. CI build: push a tag `soru-vX.Y.Z` (see .github/workflows/soru-makinesi.yml).
