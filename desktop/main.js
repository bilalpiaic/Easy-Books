const { app, BrowserWindow, dialog, ipcMain } = require("electron")
const { autoUpdater } = require("electron-updater")
const { spawn, execFileSync } = require("child_process")
const fs = require("fs")
const path = require("path")
const http = require("http")

const BACKEND_PORT = 8000, FRONTEND_PORT = 3000
let backend, frontend, win
let _logBuf = ""
let _backendExit = null
let _frontendExit = null
let _spawnErr = ""

const resDir = () => app.isPackaged
  ? process.resourcesPath
  : path.join(__dirname, "resources")
const exe = (p) => process.platform === "win32" ? `${p}.exe` : p

function logFile() {
  try { return path.join(app.getPath("userData"), "sidecar.log") } catch (_) { return null }
}

function appendLog(chunk) {
  const text = String(chunk)
  _logBuf = (_logBuf + text).slice(-8000)
  const dest = logFile()
  if (!dest) return
  try { fs.appendFileSync(dest, text) } catch (_) {}
}

function attachProcess(child, label) {
  if (!child) return
  const onData = (d) => appendLog(`[${label}] ${d}`)
  if (child.stdout) child.stdout.on("data", onData)
  if (child.stderr) child.stderr.on("data", onData)
  child.on("error", (e) => {
    _spawnErr = `${label}: ${e}`
    appendLog(`[${label}] spawn error: ${e}\n`)
  })
}

function sidecarEnv(extra) {
  const env = { ...process.env, ...extra }
  // A system Python install's PYTHONPATH/HOME will break the frozen backend.
  delete env.PYTHONPATH
  delete env.PYTHONHOME
  delete env.PYTHONEXECUTABLE
  delete env.VIRTUAL_ENV
  env.PYTHONNOUSERSITE = "1"
  env.PYTHONUNBUFFERED = "1"
  env.PYTHONDONTWRITEBYTECODE = "1"
  // Frozen Python on Windows defaults to cp1252; unicode in a print() kills the exe.
  env.PYTHONIOENCODING = "utf-8"
  env.PYTHONUTF8 = "1"
  // LiteLLM import reads a bundled JSON; don't fetch GitHub on every start.
  env.LITELLM_LOCAL_MODEL_COST_MAP = env.LITELLM_LOCAL_MODEL_COST_MAP || "true"
  return env
}

function waitMs(ms) {
  try {
    if (Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms) === "timed-out") return
  } catch (_) {}
  const end = Date.now() + ms
  while (Date.now() < end) { /* spin */ }
}

function listenerPids(port) {
  const pids = new Set()
  try {
    if (process.platform === "win32") {
      const out = execFileSync("netstat", ["-ano", "-p", "tcp"], {
        encoding: "utf8", windowsHide: true, timeout: 8000,
      })
      const re = new RegExp(`:${port}\\s+\\S+\\s+LISTENING\\s+(\\d+)`, "gi")
      let m
      while ((m = re.exec(out))) pids.add(Number(m[1]))
    } else {
      const out = execFileSync("lsof", ["-nP", `-iTCP:${port}`, "-sTCP:LISTEN", "-t"], {
        encoding: "utf8", timeout: 5000,
      })
      for (const line of String(out).split(/\s+/)) {
        const n = Number(line)
        if (n) pids.add(n)
      }
    }
  } catch (_) {}
  pids.delete(0)
  pids.delete(process.pid)
  return [...pids]
}

function execPathForPid(pid) {
  try {
    if (process.platform === "win32") {
      const out = execFileSync("powershell.exe", [
        "-NoProfile", "-NonInteractive", "-Command",
        `try { (Get-CimInstance Win32_Process -Filter "ProcessId=${Number(pid)}").ExecutablePath } catch { "" }`,
      ], { encoding: "utf8", windowsHide: true, timeout: 8000 })
      return String(out).trim()
    }
    return fs.readlinkSync(`/proc/${pid}/exe`)
  } catch (_) {
    return ""
  }
}

function isOurSidecarExe(exePath) {
  const p = String(exePath || "").toLowerCase().replace(/\//g, "\\")
  if (!p) return false
  if (p.includes("easybooks-backend")) return true
  let root = ""
  try { root = resDir().toLowerCase().replace(/\//g, "\\") } catch (_) { return false }
  return !!root && (p.startsWith(root + "\\") || p.startsWith(root + "/"))
}

function windowsTaskkill(pid) {
  // Packaged Electron often has no System32 on PATH. A bare "taskkill"
  // lookup then raises ENOENT asynchronously, which Electron shows as
  // "A JavaScript error occurred in the main process" while quitting.
  const root = process.env.SystemRoot || process.env.windir || "C:\\Windows"
  const bin = path.join(root, "System32", "taskkill.exe")
  execFileSync(bin, ["/pid", String(pid), "/t", "/f"], {
    windowsHide: true, timeout: 8000, stdio: "ignore",
  })
}

function killPid(pid) {
  const n = Number(pid)
  if (!n || n === process.pid) return
  try {
    if (process.platform === "win32") windowsTaskkill(n)
    else process.kill(n, "SIGTERM")
  } catch (_) {}
}

function freeStaleSidecars() {
  // 3.1.6: leftover easybooks-backend.exe / bundled node from a crashed
  // Electron or an overwrite-install still held 127.0.0.1:8000 and :3000
  // (WinError 10048 / EADDRINUSE). Only kill OUR listeners.
  for (const port of [BACKEND_PORT, FRONTEND_PORT]) {
    for (const pid of listenerPids(port)) {
      const exePath = execPathForPid(pid)
      if (!isOurSidecarExe(exePath)) {
        appendLog(`[startup] port ${port} held by pid ${pid} (${exePath || "unknown"}) - not ours\n`)
        continue
      }
      appendLog(`[startup] killing stale sidecar pid=${pid} on ${port}: ${exePath}\n`)
      killPid(pid)
    }
  }
  waitMs(400)
  for (const port of [BACKEND_PORT, FRONTEND_PORT]) {
    for (const pid of listenerPids(port)) {
      if (isOurSidecarExe(execPathForPid(pid))) killPid(pid)
    }
  }
  waitMs(400)
  const busy = [BACKEND_PORT, FRONTEND_PORT].filter((port) => listenerPids(port).length)
  if (busy.length) {
    _spawnErr = `Port ${busy.join(" and ")} already in use. Close the other Easy-Books window (Task Manager: easybooks-backend.exe) and try again.`
    appendLog(`[startup] ${_spawnErr}\n`)
  }
}

function startSidecars() {
  const env = sidecarEnv({
    // Cloud-folder installs set EB_DATA_DIR to the synced data folder
    // (OneDrive / Drive). Do not clobber an explicit env override.
    EB_DATA_DIR: process.env.EB_DATA_DIR || app.getPath("userData"),
    SEED_DEMO: process.env.SEED_DEMO || "true",  // auto-load demo on first launch; run_packaged seeds only an empty DB
    APP_ENV: "local",
    EB_STANDALONE: process.env.EB_STANDALONE || "true",  // 15-day demo-login trial
    EB_PORTABLE: process.env.EB_PORTABLE || "",
    EB_CLOUD_SAFE_SQLITE: process.env.EB_CLOUD_SAFE_SQLITE || "",
    // The window loads http://127.0.0.1:3000 and the UI calls http://localhost:8000,
    // so the backend must allow BOTH origins or the browser CORS-blocks every API
    // call (signup/login fail with "Failed to fetch").
    FRONTEND_ORIGIN: "http://127.0.0.1:3000,http://localhost:3000",
    PORT: String(BACKEND_PORT),
  })

  const dest = logFile()
  if (dest) {
    try { fs.writeFileSync(dest, `Easy-Books start ${new Date().toISOString()}\n`) } catch (_) {}
  }

  freeStaleSidecars()
  if (_spawnErr) return

  const backendDir = path.join(resDir(), "backend")
  const backendPath = exe(path.join(backendDir, "easybooks-backend"))
  const nodePath = exe(path.join(resDir(), "node", process.platform === "win32" ? "node" : "bin/node"))
  const frontendDir = path.join(resDir(), "frontend")
  const frontendServer = path.join(frontendDir, "server.js")

  if (!fs.existsSync(backendPath)) {
    _spawnErr = `Backend not found: ${backendPath}`
    appendLog(_spawnErr + "\n")
    return
  }
  if (!fs.existsSync(nodePath) || !fs.existsSync(frontendServer)) {
    _spawnErr = `Frontend runtime missing:\n  node=${nodePath}\n  server=${frontendServer}`
    appendLog(_spawnErr + "\n")
    return
  }

  // Drain stdout+stderr. If either pipe fills (~64KB on Windows) the child
  // blocks forever and waitForServer reports a generic "timeout".
  const spawnOpts = { env, windowsHide: true }
  backend = spawn(backendPath, [], { ...spawnOpts, cwd: backendDir })
  attachProcess(backend, "backend")
  backend.on("exit", (code, signal) => {
    _backendExit = code
    appendLog(`[backend] exited code=${code} signal=${signal}\n`)
  })

  frontend = spawn(nodePath, [frontendServer], {
    ...spawnOpts,
    cwd: frontendDir,
    env: sidecarEnv({
      ...env,
      PORT: String(FRONTEND_PORT),
      HOSTNAME: "127.0.0.1",
    }),
  })
  attachProcess(frontend, "frontend")
  frontend.on("exit", (code, signal) => {
    _frontendExit = code
    appendLog(`[frontend] exited code=${code} signal=${signal}\n`)
  })
}

function waitForServer(port, tries, died) {
  return new Promise((resolve, reject) => {
    const tick = () => {
      if (typeof died === "function") {
        const why = died()
        if (why) return reject(new Error(why))
      }
      const req = http.get({ host: "127.0.0.1", port, timeout: 1000 }, (res) => {
        res.resume()
        resolve()
      })
      req.on("timeout", () => req.destroy())
      req.on("error", () => {
        if (--tries <= 0) {
          reject(new Error(`timeout waiting for 127.0.0.1:${port}`))
        } else {
          setTimeout(tick, 500)
        }
      })
    }
    tick()
  })
}

function failDetail(err) {
  const log = logFile()
  // Windows error boxes are short. Keep Traceback/FATAL from the TAIL —
  // 3.1.4 hid FileNotFoundError behind Alembic INFO because we sliced from 0.
  let output = (_logBuf || "").trim()
  if (output) {
    const crashAt = Math.max(
      output.lastIndexOf("Traceback"),
      output.lastIndexOf("[migrate] FATAL"),
      output.lastIndexOf("FileNotFoundError"),
      output.lastIndexOf("ModuleNotFoundError"),
      output.lastIndexOf("EADDRINUSE"),
      output.lastIndexOf("Errno 10048"),
      output.lastIndexOf("address already in use"),
      output.lastIndexOf("only one usage of each socket"),
    )
    if (crashAt >= 0) output = output.slice(crashAt)
    else if (output.length > 2500) output = output.slice(-2500)
  }
  const errText = String(err && err.message ? err.message : err)
  const portClash = /EADDRINUSE|10048|address already in use|only one usage of each socket/i.test(`${errText}\n${output}`)
  const parts = [
    errText,
    portClash && "Port 3000 or 8000 is already in use. Close Easy-Books in Task Manager (easybooks-backend.exe) and try again.",
    _spawnErr && `Spawn: ${_spawnErr}`,
    _backendExit !== null && `Backend exit code: ${_backendExit}`,
    _frontendExit !== null && `Frontend exit code: ${_frontendExit}`,
    log && `Log file: ${log}`,
    output && `--- last output ---\n${output}`,
  ].filter(Boolean)
  return parts.join("\n\n").slice(0, 3500)
}

// Packaged: extraResources copies splash.html + icon.png/.ico next to app.asar
// (process.resourcesPath). A file:// URL into app.asar cannot be used as an
// <img src> from a data: HTML document, which is why first-run splash showed
// Electron's default mark instead of the Easy-Books icon.
function brandDir() {
  if (app.isPackaged) return process.resourcesPath
  return path.join(__dirname, "build")
}

function firstExisting(paths) {
  for (const p of paths) {
    if (p && fs.existsSync(p)) return p
  }
  return undefined
}

function appIconPath() {
  const dir = brandDir()
  return firstExisting([
    path.join(dir, "icon.ico"),
    path.join(dir, "icon.png"),
  ])
}

function splashHtmlPath() {
  return firstExisting([path.join(brandDir(), "splash.html")])
}

function splashUrl() {
  // Text-only fallback if splash.html is missing (should not happen in builds).
  return "data:text/html;charset=utf-8," + encodeURIComponent(
    `<!doctype html><meta charset="utf-8"><body style="margin:0;height:100vh;display:flex;align-items:center;justify-content:center;font-family:system-ui,Segoe UI,Arial;background:#f6f3ee;color:#1a1814">
     <div style="text-align:center">
       <div style="font:600 22px/1.2 Georgia,serif">Easy-Books</div>
       <div style="margin-top:10px;font-size:13px;color:#1a1814aa">Starting up… first-time setup may take a few minutes.</div>
     </div></body>`
  )
}

async function loadSplash(window) {
  const html = splashHtmlPath()
  if (html) {
    await window.loadFile(html)
    return
  }
  await window.loadURL(splashUrl())
}

async function createWindow() {
  win = new BrowserWindow({
    width: 1280, height: 840, show: false,
    icon: appIconPath(),
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, nodeIntegration: false },
  })
  win.once("ready-to-show", () => win.show())
  // Show a splash immediately, then wait for BOTH sidecars before loading the
  // app — never show the UI before the API is ready. The backend may run a
  // one-time demo seed on first launch, so allow a generous window.
  await loadSplash(win)
  try {
    if (_spawnErr) throw new Error(_spawnErr)
    await waitForServer(BACKEND_PORT, 1200, () => {  // up to ~10 min, covers slow first-run seed
      if (_spawnErr) return _spawnErr
      if (_backendExit !== null) {
        return `backend exited before it was ready (code ${_backendExit})`
      }
      return null
    })
    await waitForServer(FRONTEND_PORT, 120, () => {
      if (_frontendExit !== null) {
        return `frontend exited before it was ready (code ${_frontendExit})`
      }
      return null
    })
    await win.loadURL(`http://127.0.0.1:${FRONTEND_PORT}/login`)
  } catch (e) {
    dialog.showErrorBox("Easy-Books failed to start", failDetail(e))
    app.quit()
  }
}

// When the repo has no PRODUCTION release with an update manifest yet,
// electron-updater throws (no published versions / can't parse the releases
// feed / missing latest.yml / 404 / 406). That's not a real failure — there's
// simply nothing to update to. Treat that whole class as "up to date" instead
// of surfacing a scary error in the UI. Genuine errors (network, etc.) still
// propagate.
function isNoReleaseError(err) {
  const m = String(err).toLowerCase()
  return (
    m.includes("no published versions") ||
    m.includes("unable to find latest version") ||
    m.includes("please ensure a production release exists") ||
    m.includes("cannot parse releases feed") ||
    m.includes("latest.yml") ||        // missing update manifest (incl. latest-mac.yml)
    m.includes("httperror: 404") ||
    m.includes("httperror: 406") ||
    // B.2: GitHub serves releases.atom with text/html content-type; treat as "no update"
    m.includes("unexpected content type") ||
    // B.7: macOS auto-update fails with signing errors if cert absent; degrade gracefully
    m.includes("code signature") ||
    m.includes("could not be verified") ||
    m.includes("not signed") ||
    m.includes("certificate")
  )
}

function wireAutoUpdater() {
  let _checking = false
  const send = (status) => { try { if (win) win.webContents.send("eb:update-status", status) } catch (_) {} }
  autoUpdater.on("checking-for-update", () => send({ state: "checking" }))
  autoUpdater.on("update-available",    (i) => send({ state: "available", version: i && i.version }))
  autoUpdater.on("update-not-available",() => { _checking = false; send({ state: "none" }) })
  autoUpdater.on("error",               (e) => { _checking = false; send(isNoReleaseError(e) ? { state: "none" } : { state: "error", message: String(e) }) })
  autoUpdater.on("download-progress",   (p) => send({ state: "downloading", percent: Math.round(p.percent || 0) }))
  autoUpdater.on("update-downloaded",   (i) => { _checking = false; send({ state: "downloaded", version: i && i.version }) })
  ipcMain.handle("eb:check-for-updates", async () => {
    if (_checking) return { ok: true }   // startup check already in progress — events will arrive
    _checking = true
    try { await autoUpdater.checkForUpdates(); return { ok: true } }
    catch (e) { _checking = false; return isNoReleaseError(e) ? { ok: true } : { ok: false, error: String(e) } }
  })
  ipcMain.handle("eb:install-update", () => { try { autoUpdater.quitAndInstall() } catch (_) {} })
  return {
    startCheck: () => { _checking = true },
    clearCheck: () => { _checking = false },
  }
}

const gotLock = app.requestSingleInstanceLock()
if (!gotLock) { app.quit() } else {
  app.on("second-instance", () => { if (win) { win.show(); win.focus() } })
  app.whenReady().then(() => {
    startSidecars(); createWindow()
    const { startCheck, clearCheck } = wireAutoUpdater()
    // Check GitHub Releases for a newer version and notify the user. Inert
    // until a release feed exists (see electron-builder.yml `publish`).
    try {
      startCheck()   // mark in-progress before startup check so modal check yields
      const p = autoUpdater.checkForUpdatesAndNotify()
      if (p && typeof p.finally === "function") p.finally(() => { /* _checking cleared by event handlers */ })
    } catch (_) { clearCheck() }   // reset flag if startup check throws synchronously
  })
}

let _sidecarsKilled = false
function killSidecars() {
  if (_sidecarsKilled) return
  _sidecarsKilled = true
  for (const p of [backend, frontend]) {
    if (!p || !p.pid) continue
    killPid(p.pid)
    try { p.kill() } catch (_) {}
  }
}
app.on("window-all-closed", () => { killSidecars(); app.quit() })
app.on("before-quit", killSidecars)
process.on("exit", killSidecars)
