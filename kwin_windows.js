// Pushes the visible normal-window list (bottom -> top in stacking order) to
// the desktop pet over the session D-Bus whenever windows appear, vanish,
// move, resize, minimize/restore, or change desktops. Loaded and unloaded
// dynamically by kwin_bridge.py; never installed permanently.
//
// Note: workspace.stackingOrderChanged does not exist in Plasma 6, so raises
// are picked up via windowActivated (raising a window activates it in all
// but exotic cases).

const SERVICE = "local.desktop_pet";
const PATH = "/desktop_pet";
const IFACE = "local.desktop_pet";

function collect() {
    const current = workspace.currentDesktop;
    const wins = [];
    const stack = workspace.stackingOrder;
    for (let i = 0; i < stack.length; ++i) {
        const w = stack[i];
        if (!w.normalWindow || w.minimized) continue;
        if (!w.onAllDesktops && w.desktops.indexOf(current) === -1) continue;
        const g = w.frameGeometry;
        wins.push({
            id: String(w.internalId),
            x: Math.round(g.x), y: Math.round(g.y),
            w: Math.round(g.width), h: Math.round(g.height),
        });
    }
    return wins;
}

function push() {
    callDBus(SERVICE, PATH, IFACE, "UpdateWindows", JSON.stringify(collect()));
}

function track(w) {
    if (!w.normalWindow) return;
    w.frameGeometryChanged.connect(push);
    w.minimizedChanged.connect(push);
    w.desktopsChanged.connect(push);
}

workspace.windowAdded.connect(function (w) { track(w); push(); });
workspace.windowRemoved.connect(push);
workspace.windowActivated.connect(push);
workspace.currentDesktopChanged.connect(push);

const stack = workspace.stackingOrder;
for (let i = 0; i < stack.length; ++i) track(stack[i]);
push();
