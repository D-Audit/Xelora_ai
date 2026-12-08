const { app, BrowserWindow, shell, Menu, ipcMain, screen, globalShortcut } = require('electron');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const { autoUpdater } = require('electron-updater');
const localAgent = require('./agent');

const { xelora } = require('./package.json');

// XELORA_WEB_URL overrides; installed builds use package.json "xelora.webUrl",
// `npm start` uses the local Next.js dev server.
const WEB_APP_URL = process.env.XELORA_WEB_URL
  || (app.isPackaged ? xelora.webUrl : 'http://localhost:3000/dashboard');

let mainWindow;
let floatingModeEnabled = false;

// Works while Excel has the keyboard. Ctrl+Shift+F is not used here: Excel owns it.
const FLOAT_SHORTCUT = 'CommandOrControl+Alt+X';
let floatShortcutActive = false;

// ── Sign in with Google/Microsoft in the system browser ───────────────────
// Google blocks OAuth inside embedded app windows. The app opens the user's
// browser with a one-time secret; the website finishes sign-in and sends a
// short-lived code back through xelora://auth. The code is exchanged only
// together with that secret, which never leaves this process.
const PROTOCOL = 'xelora';
const HANDOFF_TTL_MS = 10 * 60 * 1000;
let pendingHandoff = null; // { secret, createdAt }

if (!app.requestSingleInstanceLock()) {
  app.quit();
}
if (process.defaultApp) {
  app.setAsDefaultProtocolClient(PROTOCOL, process.execPath, [path.resolve(process.argv[1] || '.')]);
} else {
  app.setAsDefaultProtocolClient(PROTOCOL);
}

function startBrowserSignIn(provider) {
  if (!['google', 'microsoft', 'email', 'signup'].includes(provider)) throw new Error('Unknown sign-in provider.');
  // Reuse a live secret so an earlier browser tab still works after "Open the browser again".
  const live = pendingHandoff && Date.now() - pendingHandoff.createdAt < HANDOFF_TTL_MS;
  const secret = live ? pendingHandoff.secret : crypto.randomBytes(32).toString('base64url');
  pendingHandoff = { secret, createdAt: Date.now() };
  const origin = new URL(WEB_APP_URL).origin;
  const q = `desktop=${encodeURIComponent(secret)}`;
  const target = provider === 'email' ? `${origin}/login?${q}`
    : provider === 'signup' ? `${origin}/register?${q}`
    : `${origin}/api/auth/${provider}/start?${q}`;
  shell.openExternal(target);
  return true;
}

// xelora://open?path=/dashboard/... comes from the website's "Open Xelora
// Desktop" page. Only paths on the Xelora web app are loaded.
function openLinkTarget(parsed) {
  const origin = new URL(WEB_APP_URL).origin;
  const requested = parsed.searchParams.get('path') || '';
  if (!requested.startsWith('/') || requested.startsWith('//') || requested.includes('\\')) return WEB_APP_URL;
  try {
    const target = new URL(requested, origin);
    return target.origin === origin ? target.href : WEB_APP_URL;
  } catch {
    return WEB_APP_URL;
  }
}

function parseDeepLink(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === `${PROTOCOL}:` ? parsed : null;
  } catch {
    return null;
  }
}

function showMainWindow() {
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

function handleDeepLink(url) {
  const parsed = parseDeepLink(url);
  if (!parsed) return;
  if (parsed.hostname === 'open') {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    showMainWindow();
    mainWindow.loadURL(openLinkTarget(parsed));
    return;
  }
  if (parsed.hostname !== 'auth') return;
  const code = parsed.searchParams.get('code');
  const handoff = pendingHandoff;
  pendingHandoff = null;
  if (!code || !handoff || Date.now() - handoff.createdAt > HANDOFF_TTL_MS || !mainWindow || mainWindow.isDestroyed()) return;
  const origin = new URL(WEB_APP_URL).origin;
  const complete = `${origin}/api/auth/desktop/complete?code=${encodeURIComponent(code)}&secret=${encodeURIComponent(handoff.secret)}`;
  showMainWindow();
  mainWindow.loadURL(complete);
}

app.on('second-instance', (_event, argv) => {
  const link = argv.find((arg) => arg.startsWith(`${PROTOCOL}://`));
  if (link) handleDeepLink(link);
  else if (mainWindow) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.focus();
  }
});
app.on('open-url', (event, url) => { event.preventDefault(); handleDeepLink(url); });
let windowBeforeFloating = null;

// ── Window colours follow the app theme (dark unless the user picks light) ─
const THEMES = {
  dark: { background: '#0F0F10', symbol: '#F4F4F5' },
  light: { background: '#FAFAFA', symbol: '#18181B' },
};
const themeFile = () => path.join(app.getPath('userData'), 'theme.json');

function savedTheme() {
  try {
    const { theme } = JSON.parse(fs.readFileSync(themeFile(), 'utf8'));
    return THEMES[theme] ? theme : 'dark';
  } catch {
    return 'dark';
  }
}

function applyTheme(theme) {
  if (!THEMES[theme] || !mainWindow || mainWindow.isDestroyed()) return;
  const colors = THEMES[theme];
  mainWindow.setBackgroundColor(colors.background);
  if (process.platform !== 'darwin') {
    mainWindow.setTitleBarOverlay({ color: colors.background, symbolColor: colors.symbol, height: 36 });
  }
  try { fs.writeFileSync(themeFile(), JSON.stringify({ theme })); } catch { /* not critical */ }
}

function createWindow(startUrl = WEB_APP_URL) {
  const colors = THEMES[savedTheme()];
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1100,
    minHeight: 700,
    title: 'Xelora',
    backgroundColor: colors.background,
    icon: path.join(__dirname, 'assets', process.platform === 'win32' ? 'icon.ico' : 'icon.png'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      additionalArguments: [
        `--xelora-version=${app.getVersion()}`,
        ...(floatShortcutActive ? [`--xelora-shortcut=${process.platform === 'darwin' ? '⌘⌥X' : 'Ctrl+Alt+X'}`] : []),
      ],
      nodeIntegration: false,
      contextIsolation: true,
      spellcheck: false,
    },
    titleBarStyle: 'hidden',
    titleBarOverlay: {
      color: colors.background,
      symbolColor: colors.symbol,
      height: 36,
    },
    show: false,
  });

  mainWindow.once('ready-to-show', () => {
    mainWindow.show();
  });

  // Show the animated logo at once; it stays on screen until the app's page arrives.
  mainWindow.loadFile(path.join(__dirname, 'assets', 'splash.html'))
    .catch(() => {})
    .then(() => mainWindow.loadURL(startUrl))
    .catch((error) => {
      // ERR_ABORTED means another navigation (a xelora:// link) took over.
      if (error?.code !== 'ERR_ABORTED') mainWindow.loadFile(path.join(__dirname, 'assets', 'offline.html'));
    });

  // Ctrl+Shift+F (Cmd+Shift+F on a Mac) floats Xelora over Excel and back.
  mainWindow.webContents.on('before-input-event', (event, input) => {
    if (input.type === 'keyDown' && input.shift && (input.control || input.meta) && input.key.toLowerCase() === 'f') {
      event.preventDefault();
      setFloatingMode(!floatingModeEnabled);
    }
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });

  // No visible menu bar, but keep an Edit menu so Ctrl+C / Ctrl+V / Ctrl+X /
  // Ctrl+A / Ctrl+Z work in every text field, and add a right-click menu.
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    {
      label: 'Edit',
      submenu: [
        { role: 'undo' }, { role: 'redo' }, { type: 'separator' },
        { role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' },
      ],
    },
  ]));
  mainWindow.setMenuBarVisibility(false);

  mainWindow.webContents.on('context-menu', (_event, params) => {
    if (!params.isEditable && !params.selectionText) return;
    Menu.buildFromTemplate([
      ...(params.isEditable ? [{ role: 'cut' }] : []),
      { role: 'copy' },
      ...(params.isEditable ? [{ role: 'paste' }] : []),
      { type: 'separator' },
      { role: 'selectAll' },
    ]).popup({ window: mainWindow });
  });
}

// Floating mode keeps a small Xelora window on top of Excel. Three sizes;
// the last one chosen is remembered.
const FLOATING_SIZES = {
  small: { width: 380, height: 540 },
  medium: { width: 480, height: 700 },
  large: { width: 640, height: 860 },
};
const floatingFile = () => path.join(app.getPath('userData'), 'floating.json');
let floatingSize = (() => {
  try {
    const { size } = JSON.parse(fs.readFileSync(floatingFile(), 'utf8'));
    return FLOATING_SIZES[size] ? size : 'medium';
  } catch {
    return 'medium';
  }
})();

function floatingState() {
  return { enabled: floatingModeEnabled, size: floatingSize, sizes: Object.keys(FLOATING_SIZES) };
}

function notifyFloating() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.webContents.send('floating:changed', floatingModeEnabled);
  mainWindow.webContents.send('floating:state-changed', floatingState());
}

/** Size the floating window, keeping its bottom-right corner where it is (or the screen corner). */
function applyFloatingBounds(anchorToCorner) {
  const current = mainWindow.getBounds();
  const display = screen.getDisplayMatching(current);
  const { x, y, width: workWidth, height: workHeight } = display.workArea;
  const target = FLOATING_SIZES[floatingSize];
  const width = Math.min(target.width, workWidth - 48);
  const height = Math.min(target.height, workHeight - 48);
  const right = anchorToCorner ? x + workWidth - 24 : current.x + current.width;
  const bottom = anchorToCorner ? y + workHeight - 24 : current.y + current.height;
  mainWindow.setBounds({
    x: Math.max(x, Math.min(right - width, x + workWidth - width)),
    y: Math.max(y, Math.min(bottom - height, y + workHeight - height)),
    width,
    height,
  });
}

function setFloatingMode(enabled, size) {
  if (size && FLOATING_SIZES[size]) {
    floatingSize = size;
    try { fs.writeFileSync(floatingFile(), JSON.stringify({ size })); } catch { /* not critical */ }
  }
  const wasFloating = floatingModeEnabled;
  floatingModeEnabled = Boolean(enabled);
  if (!mainWindow || mainWindow.isDestroyed()) return floatingModeEnabled;

  if (floatingModeEnabled) {
    if (!windowBeforeFloating) {
      windowBeforeFloating = {
        bounds: mainWindow.getBounds(),
        wasMaximized: mainWindow.isMaximized(),
        minimumSize: mainWindow.getMinimumSize(),
      };
    }
    if (mainWindow.isMaximized()) mainWindow.unmaximize();
    mainWindow.setMinimumSize(340, 460);
    applyFloatingBounds(!wasFloating);
  } else if (windowBeforeFloating) {
    mainWindow.setMinimumSize(...windowBeforeFloating.minimumSize);
    if (windowBeforeFloating.wasMaximized) {
      mainWindow.maximize();
    } else {
      mainWindow.setBounds(windowBeforeFloating.bounds);
    }
    windowBeforeFloating = null;
  }

  mainWindow.setAlwaysOnTop(floatingModeEnabled, floatingModeEnabled ? 'screen-saver' : 'normal');
  mainWindow.setVisibleOnAllWorkspaces(floatingModeEnabled, { visibleOnFullScreen: floatingModeEnabled });
  notifyFloating();
  return floatingModeEnabled;
}

app.whenReady().then(() => {
  // Launched by a xelora://open link (Windows passes it on the command line).
  const launchLink = parseDeepLink(process.argv.find((arg) => arg.startsWith(`${PROTOCOL}://`)) || '');
  floatShortcutActive = globalShortcut.register(FLOAT_SHORTCUT, () => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    if (floatingModeEnabled && mainWindow.isFocused()) {
      setFloatingMode(false);
      return;
    }
    showMainWindow();
    setFloatingMode(true);
  });
  createWindow(launchLink && launchLink.hostname === 'open' ? openLinkTarget(launchLink) : WEB_APP_URL);
  localAgent.init((status) => {
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('agent:changed', status);
  });

  if (app.isPackaged) {
    autoUpdater.checkForUpdatesAndNotify();
  }

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('before-quit', () => localAgent.stop());
app.on('will-quit', () => globalShortcut.unregisterAll());

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

ipcMain.on('reload', () => {
  if (mainWindow) mainWindow.loadURL(WEB_APP_URL);
});

ipcMain.handle('floating:set', (_event, enabled, size) => setFloatingMode(enabled, size));
ipcMain.handle('floating:state', () => floatingState());
ipcMain.handle('auth:browser-sign-in', (event, provider) => {
  if (!fromWebApp(event)) throw new Error('Not allowed.');
  return startBrowserSignIn(provider);
});
ipcMain.handle('floating:get', () => floatingModeEnabled);
ipcMain.handle('theme:set', (event, theme) => {
  if (!fromWebApp(event)) throw new Error('Not allowed.');
  applyTheme(theme);
});

// Only the Xelora web app loaded in this window may pair or control the agent.
const WEB_APP_ORIGIN = new URL(WEB_APP_URL).origin;
function fromWebApp(event) {
  try {
    return new URL(event.senderFrame.url).origin === WEB_APP_ORIGIN;
  } catch {
    return false;
  }
}
function agentHandler(handler) {
  return (event, ...args) => {
    if (!fromWebApp(event)) throw new Error('Not allowed.');
    return handler(...args);
  };
}
ipcMain.handle('agent:status', agentHandler(() => localAgent.getStatus()));
ipcMain.handle('agent:start', agentHandler(() => localAgent.start()));
ipcMain.handle('agent:pair', agentHandler((details) => localAgent.pair(details)));
ipcMain.handle('agent:unpair', agentHandler(() => localAgent.unpair()));
