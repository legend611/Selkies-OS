# Selkies Proxy

Cloud Chrome + Desktop shell powered by `lscr.io/linuxserver/chrome` on GitHub Codespaces, tuned for gaming, video, personal browsing, direct copy/paste, and in-tab app launching.

## Quick Setup
1. Create a Codespace from this repo (4-core / 16 GB machine).
2. Open the forwarded **Selkies Proxy (3001)** port while signed into GitHub (port stays private by default).
3. In your local Chrome, Edge, or Brave, click the icon left of the address bar → **Site settings** → set **Clipboard** to **Allow** and reload so `Ctrl+V` pastes straight from your computer.
4. Optional: Enable **GitHub Pages** on `main` / `/ (root)` to host `index.html` as your launcher.

## Controls & Features
- **Gaming Mode (`Ctrl+Shift+X`):** Fullscreen + pointer lock + keyboard lock (`Alt+Tab` / `Ctrl+Tab` inside the remote session on Windows/Linux Chromium). Press `Esc` **3 times** to unlock.
- **Turbo Mode:** Press `Ctrl+Shift+M` → toggle **Turbo** during FPS games or 60fps video; turn it off when reading text.
- **Install & Launch Apps in the Same Tab:** Open `Ctrl+Shift+M` → **Apps** (persists across rebuilds via `/config`), then launch installed apps from the bottom panel start menu. If a `.deb`/`apt` app does not show up right away, run `touch ~/.config/panel-reload` in the container terminal.
- **Slow Wi-Fi:** Drop FPS from `60` to `30`–`45` first, or raise CRF (`24` → `28`).
- **GeForce NOW:** Available as a quick shortcut (`play.geforcenow.com`). Note that cloud gaming inside a Codespace adds double-streaming delay compared to opening it directly on your device.

## Fallback `Alt+Tab` Lock Bookmarklet
If `Alt+Tab` still escapes Gaming Mode in your browser, save this as a local bookmark URL and click it once inside the remote `https://` tab:

```js
javascript:(async()=>{try{if(!document.fullscreenElement){await document.documentElement.requestFullscreen()}if(navigator.keyboard&&navigator.keyboard.lock){await navigator.keyboard.lock();console.log("Keyboard Lock active")}else{alert("Requires Chrome, Edge, or Brave over HTTPS.")}}catch(e){alert("Lock failed: "+e.message)}})();
