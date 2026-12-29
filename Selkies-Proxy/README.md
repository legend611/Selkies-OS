# Selkies Proxy

Cloud Chrome + Desktop shell powered by `lscr.io/linuxserver/chrome` on GitHub Codespaces, fronted by a server-side passcode lock gate (`gate.py`) on port `3001`, tuned for gaming, video, direct copy/paste, touchscreen left-click-only guards, and full pointer lock.

## Quick Setup
1. Keep this repository **Private** (recommended).
2. Add your passcode secret in **Settings → Secrets and variables → Codespaces → New repository secret**:
   - **Name:** `SELKIES_PASSWORD` — **Secret:** your passcode (plain text, no quotes or spaces).
   - *(Optional alternative)* **Name:** `SELKIES_PASS_HASH` — **Secret:** a 64-character lowercase SHA-256 hex hash instead of plain text.
   - *(Optional WebRTC)* `CLOUDFLARE_TURN_TOKEN_ID` and `CLOUDFLARE_TURN_API_TOKEN` to switch from WebSockets to WebRTC via Cloudflare TURN.
3. Launch or restart a **4-core / 16 GB** Codespace (Secrets only load when a Codespace starts up).
4. Open the forwarded **Selkies Proxy (3001)** port (keep Visibility **Private**) and enter your passcode at **Selkies Proxy Locked**.
5. In your local Chrome, Edge, or Brave, click the icon left of the address bar → **Site settings** → set **Clipboard** to **Allow**, then reload so `Ctrl+V` pastes straight from your computer.
6. On Windows touchscreens, turn off **Control Panel → Hardware and Sound → Pen and Touch → Press and hold (Right-click)**.
7. Optional: Host `index.html` in a separate public GitHub Pages repo (`main` / `/ (root)`) as your launcher.

## Controls & Lock Gate
- **Re-lock port 3001:** Visit `/__sp_lock` on your `*-3001.app.github.dev` address (5 wrong guesses trigger a 15-second cooldown).
- **Gaming Mode (`Ctrl+Shift+X`):** Fullscreen + raw pointer lock + keyboard lock (`Alt+Tab` / `Ctrl+Tab` on Windows/Linux Chromium). Hold `Esc` for 2+ seconds (or press `Esc` 3× if session shortcuts are forwarded) to unlock.
- **Windowed Cursor Lock (`Ctrl+Shift+Left Click`):** Locks mouse pointer without fullscreen (`Esc` unlocks).
- **Turbo Mode & Apps (`Ctrl+Shift+M`):** Toggle **Turbo** for FPS games or 60fps video, or install/launch apps under **Apps**.
- **Check gate & secret in Codespace Terminal:**
  ```bash
  [ -n "${SELKIES_PASSWORD:-}${SELKIES_PASS_HASH:-}" ] && echo "Secret loaded" || echo "Secret missing"
  docker logs selkies-gate
  ```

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
