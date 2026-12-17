// Drives a headless Chrome over the DevTools protocol (Node's built-in
// WebSocket) for tests/test_roster_single_click.py.  Prints one JSON line.
//
// Usage: node roster_click_browser.mjs <chrome> <roster-url> <debug-port>
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [chromePath, url, portArg] = process.argv.slice(2);
const port = Number(portArg);
const profile = mkdtempSync(join(tmpdir(), "ws-skim-click-"));
const chrome = spawn(chromePath, [
  "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run",
  "--remote-debugging-port=" + port, "--user-data-dir=" + profile, "about:blank",
], { stdio: "ignore" });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function pageSocket() {
  for (let i = 0; i < 100; i++) {
    try {
      const tabs = await (await fetch("http://127.0.0.1:" + port + "/json")).json();
      const page = tabs.find((t) => t.type === "page");
      if (page) return page.webSocketDebuggerUrl;
    } catch (_) { /* not up yet */ }
    await sleep(200);
  }
  throw new Error("headless Chrome did not start");
}

let nextId = 0;
const pending = new Map();
function send(ws, method, params = {}) {
  const id = ++nextId;
  ws.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}

async function main() {
  const ws = new WebSocket(await pageSocket());
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) {
      const p = pending.get(m.id); pending.delete(m.id);
      if (m.error) p.reject(new Error(JSON.stringify(m.error))); else p.resolve(m.result);
    }
  };
  const evaluate = async (expression) => {
    const r = await send(ws, "Runtime.evaluate", { expression, returnByValue: true });
    if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails));
    return r.result.value;
  };
  await send(ws, "Page.navigate", { url });
  let rows = 0;
  for (let i = 0; i < 50 && rows < 2; i++) {
    await sleep(200);
    rows = await evaluate("document.querySelectorAll('#ros-body tr[data-row]').length").catch(() => 0);
  }
  const out = {};
  out.rows = rows;
  out.titles = await evaluate(
    "[...document.querySelectorAll('#ros-body tr[data-row]')].map(t => [t.dataset.row, t.title])");
  const rowCell = (row) =>
    "'#ros-body tr[data-row=\"' + " + JSON.stringify(row) + " + '\"] td'";
  const centre = (row) => evaluate(
    "(() => { const r = document.querySelector(" + rowCell(row) + ").getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()");
  const mouse = (type, x, y, extra = {}) =>
    send(ws, "Input.dispatchMouseEvent", { type, x, y, clickCount: 1, button: "left", ...extra });
  const press = async (row, extra = {}) => {
    const [x, y] = await centre(row);
    await mouse("mousePressed", x, y, extra);
    await mouse("mouseReleased", x, y, extra);
    await sleep(300);
  };
  const A = "K1ABC|FN42", B = "W2XYZ|FN20";
  out.steps = [];
  const step = (name) => out.steps.push(name);

  await press(A); step("single click on A");
  await press(A); step("second click on A within 600 ms");
  await sleep(800);
  await press(A); step("click on A after 600 ms");
  await press(B); step("click on B right after A");
  await sleep(800);
  await press(B, { modifiers: 2 }); step("Ctrl-click on B");
  await press(B, { button: "right", buttons: 2 }); step("right-click on B");
  await sleep(800);
  { // table redraw between the press and the release
    const [x, y] = await centre(A);
    await mouse("mousePressed", x, y);
    await evaluate("rosDraw()");
    await mouse("mouseReleased", x, y);
    await sleep(300);
  }
  step("click on A with a redraw between press and release");
  await sleep(800);
  { // press on a button inside the row must not work it
    await evaluate("(() => { const td = document.querySelector(" + rowCell(B) + "); const b = document.createElement('button'); b.id = 'probe-btn'; b.textContent = 'x'; td.appendChild(b); })()");
    const [x, y] = await evaluate(
      "(() => { const r = document.getElementById('probe-btn').getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()");
    await mouse("mousePressed", x, y);
    await mouse("mouseReleased", x, y);
    await sleep(300);
    await evaluate("document.getElementById('probe-btn').remove()");
  }
  step("click on a button inside row B");
  out.workLine = await evaluate("document.getElementById('work-line').textContent");
  out.pageText = await evaluate("document.body.innerText");
  ws.close();
  return out;
}

main().then((out) => { console.log(JSON.stringify(out)); })
  .catch((e) => { console.log(JSON.stringify({ error: String(e && e.stack || e) })); })
  .finally(() => {
    chrome.kill();
    setTimeout(() => { try { rmSync(profile, { recursive: true, force: true }); } catch (_) {} process.exit(0); }, 500);
  });
