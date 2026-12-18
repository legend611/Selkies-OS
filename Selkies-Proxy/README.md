# Selkies Proxy

Cloud Chrome + Desktop shell powered by `lscr.io/linuxserver/chrome` on GitHub Codespaces, tuned for gaming, video, personal browsing, direct copy/paste, in-tab app launching, left-click-only touch fix, and full pointer lock.

## Quick Setup
1. Create a Codespace from this repo (4-core / 16 GB machine).
2. Open the forwarded **Selkies Proxy (3001)** port while signed into GitHub (port stays private by default).
3. In your local Chrome, Edge, or Brave, click the icon left of the address bar → **Site settings** → set **Clipboard** to **Allow** and reload so `Ctrl+V` pastes straight from your computer.
4. On Windows touchscreens, turn off **Control Panel → Hardware and Sound → Pen and Touch → Press and hold (Right-click)**.
5. Optional: Host `index.html` in a public GitHub Pages repo (`main` / `/ (root)`) as your launcher.

## Controls & Features
- **Gaming Mode (`Ctrl+Shift+X`):** Fullscreen + raw pointer lock + keyboard lock (`Alt+Tab` / `Ctrl+Tab` on Windows/Linux Chromium). Hold `Esc` for 2+ seconds (or press `Esc` 3× if session shortcuts are forwarded) to unlock.
- **Windowed Cursor Lock (`Ctrl+Shift+Left Click`):** Locks mouse pointer to the game without fullscreen (`Esc` unlocks).
- **Turbo Mode:** Press `Ctrl+Shift+M` → toggle **Turbo** during FPS games or 60fps video; turn it off when reading text.
- **Apps in Same Tab:** Press `Ctrl+Shift+M` → **Apps** (persists in `/config`), then launch installed apps from the bottom panel start menu. If a `.deb`/`apt` app does not appear right away, run `touch ~/.config/panel-reload` in the container terminal.
- **GeForce NOW:** Shortcut included (`play.geforcenow.com`). Note that double-streaming inside a Codespace adds noticeable delay compared to opening it directly on your device.

## Browser Bookmarklets (Save in Your Local Browser)

### Touch Left Only (Try First)
```js
javascript:(()=>{if(window.__spTouchFix){alert("Touch fix already active");return}window.__spTouchFix=true;let lastTouch=0;const onC=e=>e.target&&e.target.closest&&e.target.closest("canvas");const kill=e=>{e.preventDefault();e.stopImmediatePropagation()};document.addEventListener("touchstart",()=>{lastTouch=Date.now()},{capture:true,passive:true});document.addEventListener("pointerdown",e=>{if(e.pointerType==="touch")lastTouch=Date.now()},{capture:true,passive:true});document.addEventListener("contextmenu",e=>{if(onC(e)&&Date.now()-lastTouch<2000)kill(e)},{capture:true});const killRight=e=>{if(!onC(e))return;const isTouch=e.pointerType==="touch"||Date.now()-lastTouch<2000;if(isTouch&&(e.button===2||e.which===3||e.type==="auxclick"))kill(e)};["pointerdown","pointerup","mousedown","mouseup","auxclick"].forEach(t=>document.addEventListener(t,killRight,{capture:true}));alert("Touch right-click guard active on the stream!")})();
```

### Strict Touch Fix (Stops Selkies Long-Press Right-Click)
```js
javascript:(()=>{if(window.__spStrictTouch){alert("Strict touch fix already active");return}window.__spStrictTouch=true;let activeId=null,target=null,lastX=0,lastY=0,lastTouch=0;const onC=e=>e.target&&e.target.closest&&e.target.closest("canvas");const kill=e=>{e.preventDefault();e.stopImmediatePropagation()};const emit=(el,type,x,y,btn,btns)=>{if(!el)return;el.dispatchEvent(new PointerEvent(type,{bubbles:true,cancelable:true,composed:true,clientX:x,clientY:y,button:btn,buttons:btns,pointerId:1,pointerType:"mouse",isPrimary:true}))};const drop=()=>{if(activeId!==null){emit(target,"pointerup",lastX,lastY,0,0);activeId=null;target=null}};document.addEventListener("pointerdown",e=>{if(!e.isTrusted||e.pointerType!=="touch"||!onC(e))return;lastTouch=Date.now();if(e.button===2){kill(e);return}if(e.isPrimary&&activeId===null){activeId=e.pointerId;target=e.target;lastX=e.clientX;lastY=e.clientY;kill(e);emit(target,"pointerdown",lastX,lastY,0,1)}},{capture:true,passive:false});document.addEventListener("pointermove",e=>{if(!e.isTrusted||e.pointerType!=="touch"||e.pointerId!==activeId)return;lastTouch=Date.now();lastX=e.clientX;lastY=e.clientY;kill(e);emit(target,"pointermove",lastX,lastY,-1,1)},{capture:true,passive:false});const endP=e=>{if(!e.isTrusted||e.pointerType!=="touch"||e.pointerId!==activeId)return;lastTouch=Date.now();lastX=e.clientX;lastY=e.clientY;kill(e);const t=target;activeId=null;target=null;emit(t,"pointerup",lastX,lastY,0,0)};document.addEventListener("pointerup",endP,{capture:true,passive:false});document.addEventListener("pointercancel",endP,{capture:true,passive:false});document.addEventListener("touchstart",e=>{if(!onC(e))return;lastTouch=Date.now();if(e.touches.length===1)kill(e);else drop()},{capture:true,passive:false});document.addEventListener("touchmove",e=>{if(onC(e)&&e.touches.length===1)kill(e)},{capture:true,passive:false});const endT=e=>{if(onC(e)&&e.touches.length===0)kill(e)};document.addEventListener("touchend",endT,{capture:true,passive:false});document.addEventListener("touchcancel",endT,{capture:true,passive:false});document.addEventListener("contextmenu",e=>{if(onC(e)&&Date.now()-lastTouch<2000)kill(e)},{capture:true});["mousedown","mouseup","auxclick"].forEach(t=>document.addEventListener(t,e=>{if(onC(e)&&Date.now()-lastTouch<2000&&(e.button===2||e.which===3||e.type==="auxclick"))kill(e)},{capture:true}));alert("Strict touch fix active: left-click only!")})();
```

### Game Pointer Lock + Alt+Tab Lock
```js
javascript:(async()=>{const c=document.querySelector("canvas");if(!c){alert("No stream canvas found.");return}const lock=async()=>{try{await c.requestPointerLock({unadjustedMovement:true})}catch{try{await c.requestPointerLock()}catch(e){alert("Pointer lock blocked: "+e.message)}}};if(!document.fullscreenElement){try{await document.documentElement.requestFullscreen()}catch{}}if(navigator.keyboard&&navigator.keyboard.lock){try{await navigator.keyboard.lock()}catch{}}await lock();c.addEventListener("click",()=>{if(!document.pointerLockElement)lock()},{once:true})})();
```

## Optional Secrets (Settings → Secrets and variables → Codespaces)
- `SELKIES_PASSWORD` (and optional `SELKIES_USER`, default `admin`): Enables HTTP Basic Auth.
- `CLOUDFLARE_TURN_TOKEN_ID` & `CLOUDFLARE_TURN_API_TOKEN`: Switches transport automatically from WebSockets to **WebRTC via Cloudflare TURN** for lower-latency gaming.
