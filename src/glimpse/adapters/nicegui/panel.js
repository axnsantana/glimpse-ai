// The browser side of the assistant panel.
//
// Isolation: everything lives in a Shadow DOM attached to <body>, so host selectors cannot
// reach the panel and panel CSS cannot reach the host. A host rule such as
// `* { color: red !important }` still matches the shadow host itself, and the host's values
// would be inherited. So nothing here inherits from the host: `.root` resets everything and
// is the top of the panel's own inheritance (UI-3).
//
// Safety: the server sends a sanitized tree of blocks, and this file builds DOM nodes from
// it using textContent only. Nothing from a model is ever parsed as HTML, so no image loads
// and no script runs (SEC-2). Do not add innerHTML here.

const STYLE = `
:host { all: initial; }
.root { all: initial; display: block; --bg: #ffffff; --bg-soft: #f5f6f8; --bg-hover: #eceef2; --fg: #1c2024; --fg-soft: #5f6773;
  --line: #dfe2e7; --accent: #3b5bdb; --accent-fg: #ffffff; --danger: #c92a2a; --mark: #e7ecff;
  font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  font-size: 14px; line-height: 1.5; color: var(--fg); }
.root.dark { --bg: #1b1e23; --bg-soft: #24282e; --bg-hover: #2d3238; --fg: #e8eaed; --fg-soft: #a2a9b3;
  --line: #363b43; --accent: #7c93f5; --accent-fg: #10131a; --danger: #ff8787; --mark: #2d3556; }
*, *::before, *::after { box-sizing: border-box; }
button, textarea { font: inherit; color: inherit; }
button { cursor: pointer; border: 0; background: none; padding: 0; }
button:focus-visible, textarea:focus-visible, summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }

.launcher { position: fixed; right: 20px; bottom: 20px; height: 44px; padding: 0 18px; border-radius: 22px;
  background: var(--accent); color: var(--accent-fg); font-weight: 600; box-shadow: 0 4px 14px rgba(0,0,0,.25);
  display: flex; align-items: center; gap: 8px; }
.launcher:hover { filter: brightness(1.08); }

.panel { position: fixed; top: 0; right: 0; bottom: 0; width: var(--width); max-width: 100vw; display: flex;
  flex-direction: column; background: var(--bg); border-left: 1px solid var(--line);
  box-shadow: -4px 0 18px rgba(0,0,0,.08); }
.panel[hidden], .launcher[hidden], .comment[hidden], .log[hidden] { display: none; }
.grip { position: absolute; top: 0; bottom: 0; left: -4px; width: 8px; cursor: ew-resize; touch-action: none; z-index: 1; }
.grip::after { content: ""; position: absolute; top: 0; bottom: 0; left: 3px; width: 2px; background: transparent; }
.grip:hover::after, .grip:focus-visible::after, .grip.dragging::after { background: var(--accent); }
.grip:focus-visible { outline: none; }
.root.resizing { user-select: none; cursor: ew-resize; }

header { display: flex; align-items: center; gap: 8px; padding: 10px 12px 10px 16px; border-bottom: 1px solid var(--line); }
header h2 { margin: 0; flex: 1; font-size: 15px; font-weight: 600; }
.icon { min-width: 30px; height: 30px; padding: 0 8px; border-radius: 6px; color: var(--fg-soft); font-size: 13px; }
.icon:hover { background: var(--bg-hover); color: var(--fg); }

.banner { padding: 8px 16px; background: var(--bg-soft); color: var(--fg-soft); border-bottom: 1px solid var(--line); font-size: 12.5px; }

.log { flex: 1; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 16px; overscroll-behavior: contain; }
.empty { color: var(--fg-soft); margin: auto 0; display: flex; flex-direction: column; gap: 12px; }
.empty p { margin: 0; }
.suggestions { display: flex; flex-direction: column; gap: 6px; align-items: flex-start; }
.suggestion, .follow-up { text-align: left; padding: 7px 12px; border: 1px solid var(--line); border-radius: 8px; color: var(--fg); }
.suggestion:hover, .follow-up:hover { background: var(--bg-hover); }
.follow-ups { margin-top: 10px; }
.follow-up { padding: 5px 10px; }

.question { align-self: flex-end; max-width: 88%; padding: 8px 12px; border-radius: 12px 12px 2px 12px;
  background: var(--mark); white-space: pre-wrap; overflow-wrap: anywhere; }
.answer { display: flex; flex-direction: column; gap: 8px; overflow-wrap: anywhere; }
.turn { display: flex; flex-direction: column; gap: 10px; }

.progress { color: var(--fg-soft); font-size: 13px; display: flex; align-items: center; gap: 8px; }
.progress::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: var(--accent); animation: pulse 1.1s ease-in-out infinite; }
@keyframes pulse { 0%, 100% { opacity: .25; } 50% { opacity: 1; } }
@media (prefers-reduced-motion: reduce) { .progress::before { animation: none; } }

.error { color: var(--danger); }
.notice { color: var(--fg-soft); font-size: 12.5px; }
.note { color: var(--fg-soft); font-style: italic; }
.body > * { margin: 0 0 8px; }
.body > *:last-child { margin-bottom: 0; }
.body h1, .body h2, .body h3, .body h4 { font-size: 14px; font-weight: 650; margin: 12px 0 4px; }
.body ul, .body ol { padding-left: 20px; }
.body li { margin: 2px 0; }
.body blockquote { border-left: 3px solid var(--line); padding-left: 10px; color: var(--fg-soft); margin-left: 0; margin-right: 0; }
.body hr { border: 0; border-top: 1px solid var(--line); }
.body code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12.5px; background: var(--bg-soft); padding: 1px 4px; border-radius: 4px; }
.body pre { background: var(--bg-soft); padding: 10px; border-radius: 6px; overflow-x: auto; margin: 0 0 8px; }
.body pre code { background: none; padding: 0; }
.body a { color: var(--accent); }
.tablewrap { overflow-x: auto; }
.body table { border-collapse: collapse; font-size: 13px; }
.body th, .body td { border: 1px solid var(--line); padding: 3px 8px; text-align: left; }
.body th { background: var(--bg-soft); font-weight: 600; }
.ref { display: inline; font-size: 11.5px; padding: 0 5px; border-radius: 4px; background: var(--mark); color: var(--accent); white-space: nowrap; vertical-align: 1px; }
.ref:hover { filter: brightness(.95); }

.meta { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 12px; color: var(--fg-soft); }
.source { padding: 2px 8px; border: 1px solid var(--line); border-radius: 10px; color: var(--fg-soft); font-size: 12px; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.source:hover { background: var(--bg-hover); color: var(--fg); }
.source:disabled { cursor: default; opacity: 0.7; background: none; }

.question.agent { align-self: flex-start; background: var(--bg-soft); color: var(--fg-soft); font-size: 12.5px; border-radius: 12px; }
.agent-dot { display: none; width: 8px; height: 8px; border-radius: 50%; background: #2f9e44; }
.paired .agent-dot { display: inline-block; }
.connect { border: 1px solid var(--line); border-radius: 10px; padding: 12px; display: flex; flex-direction: column; gap: 8px; background: var(--bg-soft); }
.connect h3 { margin: 0; font-size: 13.5px; font-weight: 650; }
.connect p { margin: 0; font-size: 12.5px; color: var(--fg-soft); }
.connect pre { margin: 0; padding: 8px; border-radius: 6px; background: var(--bg); border: 1px solid var(--line); font-size: 11.5px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; overflow-wrap: anywhere; user-select: all; }
.connect .buttons { display: flex; gap: 8px; flex-wrap: wrap; }
.connect .buttons button { padding: 4px 10px; border-radius: 6px; border: 1px solid var(--line); font-size: 12.5px; }
.connect .buttons .danger { color: var(--danger); }

.approval { border: 1px solid var(--accent); border-radius: 10px; padding: 10px 12px; display: flex; flex-direction: column; gap: 6px; background: var(--bg-soft); }
.approval.consequential { border-color: var(--danger); }
.approval h3 { margin: 0; font-size: 13.5px; font-weight: 650; }
.approval p { margin: 0; color: var(--fg-soft); font-size: 12.5px; white-space: pre-wrap; }
.approval dl { margin: 0; display: grid; grid-template-columns: auto 1fr; gap: 2px 10px; font-size: 13px; }
.approval dt { color: var(--fg-soft); }
.approval dd { margin: 0; overflow-wrap: anywhere; }
.approval .buttons { display: flex; gap: 8px; margin-top: 4px; }
.approval .approve { padding: 5px 12px; border-radius: 6px; background: var(--accent); color: var(--accent-fg); font-weight: 600; }
.approval .decline { padding: 5px 12px; border-radius: 6px; border: 1px solid var(--line); }
.actions { display: flex; flex-wrap: wrap; gap: 6px; font-size: 12px; }
.action { padding: 2px 8px; border-radius: 10px; border: 1px solid var(--line); color: var(--fg-soft); max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.action.done { border-color: var(--accent); color: var(--fg); }
.undo { padding: 2px 8px; border-radius: 10px; color: var(--accent); font-size: 12px; text-decoration: underline; }
.undo:disabled { opacity: .5; cursor: default; }

.toolbar { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; font-size: 12px; color: var(--fg-soft); }
.tool { display: inline-flex; align-items: center; gap: 4px; min-width: 26px; height: 26px; padding: 0 6px; border-radius: 6px; color: var(--fg-soft); }
.tool:hover { background: var(--bg-hover); color: var(--fg); }
.tool[aria-pressed="true"] { background: var(--mark); color: var(--accent); }
.tool svg { width: 15px; height: 15px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.comment { flex-basis: 100%; display: flex; gap: 6px; align-items: flex-end; margin-top: 4px; }
.comment textarea { min-height: 34px; padding: 6px 8px; font-size: 13px; }
.comment button { height: 34px; padding: 0 12px; border: 1px solid var(--line); border-radius: 8px; color: var(--fg); }
.comment button:hover { background: var(--bg-hover); }

.save-status { padding: 6px 14px; font-size: 12.5px; color: var(--danger); border-top: 1px solid var(--line); }
.save-status:empty, .send-status:empty { display: none; }
.send-status { padding: 6px 14px 0; font-size: 12.5px; color: var(--fg-soft); }
.history { flex: 1; overflow-y: auto; padding: 14px; display: flex; flex-direction: column; gap: 8px; }
.history p { margin: 0; color: var(--fg-soft); font-size: 13px; }
.history .back { align-self: flex-start; padding: 4px 10px; border: 1px solid var(--line); border-radius: 6px; font-size: 13px; }
.history .back:hover { background: var(--bg-hover); }
.history .problem { color: var(--danger); }
.saved { display: flex; align-items: stretch; border: 1px solid var(--line); border-radius: 8px; }
.saved .reopen { flex: 1; min-width: 0; padding: 8px 10px; text-align: left; border-radius: 8px; }
.saved .reopen:hover { background: var(--bg-hover); }
.saved .title { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.saved .when { display: block; font-size: 12px; color: var(--fg-soft); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.saved .remove { flex: none; padding: 0 10px; font-size: 12px; color: var(--fg-soft); }
.saved .remove.sure { color: var(--danger); font-weight: 600; }
.asked { align-self: flex-end; font-size: 11.5px; color: var(--fg-soft); }

details { font-size: 12.5px; color: var(--fg-soft); }
summary { cursor: pointer; }
.inspection { margin-top: 8px; display: flex; flex-direction: column; gap: 8px; }
.inspection pre { margin: 0; max-height: 320px; overflow: auto; padding: 8px; background: var(--bg-soft); border-radius: 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.5px; white-space: pre-wrap; overflow-wrap: anywhere; color: var(--fg); }
.meter { display: flex; height: 6px; border-radius: 3px; background: var(--bg-hover); overflow: hidden; }
.meter span { background: var(--accent); }
.parts { display: grid; grid-template-columns: 1fr auto; gap: 1px 12px; }
.images { display: flex; flex-wrap: wrap; gap: 8px; }
.images figure { margin: 0; max-width: 100%; }
.images canvas { display: block; max-width: 100%; max-height: 200px; border: 1px solid var(--line); border-radius: 4px; }
.images figcaption { font-size: 12px; color: var(--fg-soft); }

form { border-top: 1px solid var(--line); padding: 10px 12px; display: flex; gap: 8px; align-items: flex-end; }
textarea { flex: 1; resize: none; border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; background: var(--bg); min-height: 38px; max-height: 140px; }
.send { height: 38px; padding: 0 14px; border-radius: 8px; background: var(--accent); color: var(--accent-fg); font-weight: 600; }
.send:hover { filter: brightness(1.08); }
.send.stop { background: var(--bg-hover); color: var(--fg); }
@media (max-width: 640px) { .panel { width: 100vw; } .grip { display: none; } }
`;

// Only applies while the panel is open with push on. It only moves the page's edge.
const PUSH_STYLE = `
body.glimpse-open { padding-right: var(--glimpse-width) !important; }
body.glimpse-open .q-header, body.glimpse-open .q-footer { right: var(--glimpse-width) !important; }
body.glimpse-open .q-drawer--right { right: var(--glimpse-width) !important; }
@media (max-width: 640px) { body.glimpse-open { padding-right: 0 !important; } }
`;

const WIDTH_KEY = "glimpse-panel-width";
const MIN_WIDTH = 320;
const MAX_SHARE = 0.7;
const WIDTH_STEP = 24;

// A question stays in sessionStorage, for this tab only, until the server says it has it. NiceGUI reloads the page when
// a connection was away for too long, and the question would be lost with it.
const UNSENT_KEY = "glimpse-unsent";
const SLOW_SEND_MS = 1500;
const LOST_SEND_MS = 10000;

const SAFE_IMAGE = /^data:image\/(png|jpeg|webp);base64,([A-Za-z0-9+/]+={0,2})$/;

function make(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const ICONS = {
  copy: "M9 9h11v11H9z M5 15H4V4h11v1",
  up: "M7 11v9H3v-9z M7 11l4-8c1.7 0 3 1.3 3 3v3h5a2 2 0 0 1 2 2.3l-1.2 7a2 2 0 0 1-2 1.7H7",
  down: "M17 13V4h4v9z M17 13l-4 8c-1.7 0-3-1.3-3-3v-3H5a2 2 0 0 1-2-2.3l1.2-7a2 2 0 0 1 2-1.7H17",
};

function icon(name) {
  const space = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(space, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(space, "path");
  path.setAttribute("d", ICONS[name]);
  svg.appendChild(path);
  return svg;
}

// An answer as plain text and as HTML. Both come from the sanitized blocks, so a paste holds only what the panel
// showed. Citations are left out, as they mean nothing outside the page. A table is tab-separated in the text.
const inlineText = (nodes) => nodes.map((node) => (node.t === "ref" ? "" : node.c ? inlineText(node.c) : node.v)).join("");
const tidy = (text) => text.replace(/[ \t]+([.,;:!?)])/g, "$1").replace(/[ \t]{2,}/g, " ").trim();
const cellText = (nodes) => tidy(inlineText(nodes));
// A pasted cell that starts like a formula would run in a spreadsheet, and a formula can send data out. An
// apostrophe keeps it as text. Plain signed numbers stay as they are.
const isFormula = (text) => /^[=@]/.test(text) || (/^[+-]/.test(text) && !/^[+-][\d.,\s]*%?$/.test(text));
const tableCell = (nodes) => {
  const text = cellText(nodes);
  return isFormula(text) ? `'${text}` : text;
};

function blockText(block) {
  switch (block.t) {
    case "code":
      return block.v;
    case "hr":
      return "---";
    case "ul":
      return block.items.map((item) => `- ${cellText(item)}`).join("\n");
    case "ol":
      return block.items.map((item, index) => `${index + 1}. ${cellText(item)}`).join("\n");
    case "table":
      return [block.head, ...block.rows].map((row) => row.map(tableCell).join("\t")).join("\n");
    default:
      return cellText(block.c || []);
  }
}

function writeClipboard(text, html) {
  // The copy event carries both formats and, unlike navigator.clipboard, also works on a page served over plain HTTP.
  let written = false;
  const fill = (event) => {
    event.preventDefault();
    event.stopImmediatePropagation();
    event.clipboardData.setData("text/plain", text);
    event.clipboardData.setData("text/html", html);
    written = true;
  };
  document.addEventListener("copy", fill, true);
  try {
    document.execCommand("copy");
  } catch (e) { /* reported below */ } finally {
    document.removeEventListener("copy", fill, true);
  }
  if (written) return Promise.resolve();
  if (!navigator.clipboard) return Promise.reject(new Error("no clipboard"));
  return navigator.clipboard.writeText(text);
}

export default {
  template: '<span style="display: none"></span>',
  props: { config: Object },
  mounted() {
    this.turnNodes = new Map();
    this.follow = true;
    this.buildPanel();
    this.setOpen(Boolean(this.config.open));
    this.setAgentStatus(this.config.paired);
    if (this.config.chat !== false) this.restoreUnsent();
    if (this.config.mcp) {
      // The agent works on the tab used most recently, so tell the server when this one is used.
      this.onFocus = () => { if (document.visibilityState === "visible") this.$emit("glimpse_focus", {}); };
      window.addEventListener("focus", this.onFocus);
      document.addEventListener("visibilitychange", this.onFocus);
    }
  },
  unmounted() {
    if (this.onFocus) {
      window.removeEventListener("focus", this.onFocus);
      document.removeEventListener("visibilitychange", this.onFocus);
    }
    this.stopWaiting();
    if (this.onWindowResize) window.removeEventListener("resize", this.onWindowResize);
    this.setPushed(false);
    this.themeObserver?.disconnect();
    this.host?.remove();
  },
  methods: {
    t(name, values = {}) {
      // One of the panel's own texts, in the app's words. Always goes in as text, never as HTML.
      return this.config.labels[name].replace(/\{(\w+)\}/g, (_, key) => String(values[key] ?? ""));
    },
    buildPanel() {
      const config = this.config;
      this.host = make("div");
      this.host.dataset.glimpse = "panel";
      this.host.style.cssText = "position: fixed; z-index: 5900; top: 0; left: 0; width: 0; height: 0;";
      document.body.appendChild(this.host);
      const shadow = this.host.attachShadow({ mode: "open" });
      shadow.appendChild(make("style", "", STYLE));
      this.root = make("div", "root");
      shadow.appendChild(this.root);
      this.wanted = config.width;
      if (config.resizable !== false) {
        const saved = Number(this.readSavedWidth());
        if (saved > 0) this.wanted = saved;
      }
      this.width = this.clampWidth(this.wanted);
      this.root.style.setProperty("--width", `${this.width}px`);

      this.launcher = make("button", "launcher", this.t("ask"));
      this.launcher.type = "button";
      this.launcher.setAttribute("aria-label", this.t("open_panel", { title: config.title }));
      this.launcher.addEventListener("click", () => this.setOpen(true));
      this.root.appendChild(this.launcher);

      this.panel = make("section", "panel");
      this.panel.setAttribute("aria-label", config.title);
      this.root.appendChild(this.panel);
      if (config.resizable !== false) this.buildGrip();

      const header = make("header");
      header.appendChild(make("h2", "", config.title));
      if (config.mcp) {
        this.connectButton = make("button", "icon connect-button");
        this.connectButton.type = "button";
        this.connectButton.appendChild(make("span", "agent-dot"));
        this.connectButton.appendChild(document.createTextNode(` ${this.t("agent")}`));
        this.connectButton.title = this.t("agent_connect");
        this.connectButton.setAttribute("aria-label", this.t("agent_connect"));
        this.connectButton.addEventListener("click", () => this.$emit("glimpse_mcp_open", {}));
        header.appendChild(this.connectButton);
      }
      if (config.chat !== false) {
        const clear = make("button", "icon", this.t("new_chat"));
        clear.type = "button";
        clear.addEventListener("click", () => {
          this.hideHistory();
          this.$emit("glimpse_clear", {});
        });
        header.appendChild(clear);
        if (config.history) {
          this.historyButton = make("button", "icon", this.t("history"));
          this.historyButton.type = "button";
          this.historyButton.addEventListener("click", () => {
            if (this.historyBox) this.hideHistory();
            else this.showHistory(null, "");
          });
          header.insertBefore(this.historyButton, clear);
        }
      }
      const close = make("button", "icon", this.t("close"));
      close.type = "button";
      close.addEventListener("click", () => this.setOpen(false));
      header.appendChild(close);
      this.panel.appendChild(header);

      if (config.banner) this.panel.appendChild(make("div", "banner", config.banner));

      this.log = make("div", "log");
      this.log.setAttribute("aria-live", "polite");
      this.log.addEventListener("scroll", () => {
        this.follow = this.log.scrollHeight - this.log.scrollTop - this.log.clientHeight < 40;
      });
      this.panel.appendChild(this.log);
      this.connectBox = null;
      this.showEmpty();
      this.saveStatus = make("div", "save-status");
      this.saveStatus.setAttribute("role", "status");
      this.panel.appendChild(this.saveStatus);

      this.sendStatus = make("div", "send-status");
      this.sendStatus.setAttribute("role", "status");
      this.panel.appendChild(this.sendStatus);

      const form = make("form");
      this.input = make("textarea");
      this.input.rows = 1;
      this.input.placeholder = this.t("question_placeholder");
      this.input.setAttribute("aria-label", this.t("question"));
      this.input.addEventListener("input", () => {
        this.fitInput();
        // Emptying the box gives up a question that was not sent.
        if (!this.input.value.trim() && this.unsent && !this.waiting) this.forgetUnsent();
      });
      this.input.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
          event.preventDefault();
          this.submit();
        }
        event.stopPropagation();
      });
      this.input.addEventListener("keyup", (event) => event.stopPropagation());
      form.appendChild(this.input);
      this.sendButton = make("button", "send", this.t("send"));
      this.sendButton.type = "submit";
      form.appendChild(this.sendButton);
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        this.submit();
      });
      if (config.chat !== false) this.panel.appendChild(form);

      this.panel.addEventListener("keydown", (event) => {
        if (event.key === "Escape") this.setOpen(false);
      });

      const syncTheme = () => this.root.classList.toggle("dark", document.body.classList.contains("body--dark"));
      syncTheme();
      this.themeObserver = new MutationObserver(syncTheme);
      this.themeObserver.observe(document.body, { attributes: true, attributeFilter: ["class"] });
    },
    fitInput() {
      this.input.style.height = "auto";
      this.input.style.height = `${Math.min(this.input.scrollHeight + 2, 140)}px`;
    },
    submit() {
      if (this.busy) {
        this.$emit("glimpse_cancel", {});
        return;
      }
      const text = this.input.value.trim();
      if (text) this.ask(text, true);
    },
    ask(text, inBox = false) {
      if (this.waiting) return;
      this.follow = true;
      this.hideHistory();
      // The same question again keeps its id, so the server answers it once even if the first one still arrives.
      const id = this.unsent?.text === text ? this.unsent.id : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      this.unsent = { id, text, inBox };
      this.storeUnsent(JSON.stringify({ id, text }));
      this.sendStatus.textContent = "";
      this.waiting = [
        setTimeout(() => {
          this.showUnsent();
          this.sendStatus.textContent = this.t("send_waiting");
        }, SLOW_SEND_MS),
        setTimeout(() => {
          this.stopWaiting();
          this.sendStatus.textContent = this.t("send_failed");
        }, LOST_SEND_MS),
      ];
      this.$emit("glimpse_send", { text, id });
    },
    received(id, accepted) {
      // The server has the question. Until now it stayed in the box, or could come back to it.
      if (this.unsent?.id !== id) return;
      this.stopWaiting();
      if (!accepted) {
        this.showUnsent();
        this.sendStatus.textContent = this.t("send_busy");
        return;
      }
      const { text, inBox } = this.unsent;
      const value = this.input.value.trimStart();
      if (inBox && value.startsWith(text)) {
        // Keep what the user typed after it in the meantime.
        this.input.value = value.slice(text.length).trimStart();
        this.fitInput();
      }
      this.forgetUnsent();
    },
    stopWaiting() {
      for (const timer of this.waiting || []) clearTimeout(timer);
      this.waiting = null;
    },
    showUnsent() {
      // A question from a button is not in the box yet. A draft in the box stays, below it.
      if (this.unsent.inBox) return;
      this.unsent.inBox = true;
      const draft = this.input.value;
      this.input.value = draft.trim() ? `${this.unsent.text}\n${draft}` : this.unsent.text;
      this.fitInput();
    },
    forgetUnsent() {
      this.unsent = null;
      this.storeUnsent(null);
      this.sendStatus.textContent = "";
    },
    unsentKey() {
      return `${UNSENT_KEY}:${window.location.pathname}${window.location.search}`;
    },
    storeUnsent(value) {
      try {
        if (value === null) sessionStorage.removeItem(this.unsentKey());
        else sessionStorage.setItem(this.unsentKey(), value);
      } catch (e) { /* storage may be off or full */ }
    },
    restoreUnsent() {
      // Never sent by itself: the page may have changed, so the user decides.
      let saved = null;
      try { saved = JSON.parse(sessionStorage.getItem(this.unsentKey())); } catch (e) { /* storage may be off */ }
      if (typeof saved?.text !== "string" || !saved.text) return;
      this.unsent = { id: String(saved.id), text: saved.text, inBox: false };
      this.setOpen(true);
      this.showUnsent();
      this.sendStatus.textContent = this.t("send_restored");
    },
    buildGrip() {
      // A handle on the panel's left edge: drag it, use the arrow keys on it, or double-click it to reset.
      const grip = make("div", "grip");
      grip.tabIndex = 0;
      grip.title = this.t("resize_hint");
      grip.setAttribute("role", "separator");
      grip.setAttribute("aria-orientation", "vertical");
      grip.setAttribute("aria-label", this.t("resize"));
      grip.setAttribute("aria-valuemin", String(Math.min(MIN_WIDTH, this.config.width)));
      this.grip = grip;
      this.updateGrip();
      grip.addEventListener("pointerdown", (event) => {
        if (event.button !== 0) return;
        event.preventDefault();
        grip.setPointerCapture(event.pointerId);
        grip.classList.add("dragging");
        this.root.classList.add("resizing");
        const startX = event.clientX;
        const startWidth = this.width;
        const move = (e) => this.setWidth(startWidth + startX - e.clientX, false);
        const stop = () => {
          grip.removeEventListener("pointermove", move);
          grip.removeEventListener("pointerup", stop);
          grip.removeEventListener("pointercancel", stop);
          grip.classList.remove("dragging");
          this.root.classList.remove("resizing");
          this.setWidth(this.width, true);
        };
        grip.addEventListener("pointermove", move);
        grip.addEventListener("pointerup", stop);
        grip.addEventListener("pointercancel", stop);
      });
      grip.addEventListener("dblclick", () => {
        try { localStorage.removeItem(WIDTH_KEY); } catch (e) { /* storage may be off */ }
        this.setWidth(this.config.width, true, false);
      });
      grip.addEventListener("keydown", (event) => {
        const step = event.key === "ArrowLeft" ? WIDTH_STEP : event.key === "ArrowRight" ? -WIDTH_STEP : 0;
        if (!step) return;
        event.preventDefault();
        this.setWidth(this.width + step, true);
      });
      // A smaller window narrows the panel, and a larger one gives the chosen width back.
      this.onWindowResize = () => {
        if (this.clampWidth(this.wanted) !== this.width) this.applyWidth();
      };
      window.addEventListener("resize", this.onWindowResize);
      this.panel.appendChild(grip);
    },
    clampWidth(width) {
      // An app may ask for a narrower panel than MIN_WIDTH. Dragging never goes below what it asked for.
      const least = Math.min(MIN_WIDTH, this.config.width);
      const most = Math.max(least, Math.floor(window.innerWidth * MAX_SHARE));
      return Math.round(Math.min(most, Math.max(least, Number(width) || least)));
    },
    readSavedWidth() {
      try { return localStorage.getItem(WIDTH_KEY); } catch (e) { return null; }
    },
    applyWidth() {
      this.width = this.clampWidth(this.wanted);
      this.root.style.setProperty("--width", `${this.width}px`);
      document.body.style.setProperty("--glimpse-width", `${this.width}px`);
      this.updateGrip();
    },
    setWidth(width, done, save = true) {
      this.wanted = this.clampWidth(width);
      this.applyWidth();
      if (!done) return;
      if (save) {
        try { localStorage.setItem(WIDTH_KEY, String(this.width)); } catch (e) { /* storage may be off */ }
      }
      // Charts and grids re-measure themselves on this.
      if (document.body.classList.contains("glimpse-open")) window.dispatchEvent(new Event("resize"));
    },
    updateGrip() {
      if (!this.grip) return;
      this.grip.setAttribute("aria-valuenow", String(this.width));
      this.grip.setAttribute("aria-valuemax", String(this.clampWidth(Infinity)));
    },
    setOpen(open) {
      this.panel.hidden = !open;
      this.launcher.hidden = open;
      this.setPushed(open && this.config.push);
      if (open && this.config.chat !== false) this.input.focus();
      if (open && this.onFocus) this.onFocus();
    },
    setAgentStatus(paired) {
      this.root.classList.toggle("paired", Boolean(paired));
      if (this.connectButton) {
        const label = this.t(paired ? "agent_connected" : "agent_connect");
        this.connectButton.title = label;
        this.connectButton.setAttribute("aria-label", label);
      }
    },
    showConnect(info) {
      // Every value here comes from the server, and is set with textContent only.
      this.hideConnect();
      const box = make("div", "connect");
      box.setAttribute("role", "dialog");
      box.setAttribute("aria-label", this.t("agent_connect"));
      box.appendChild(make("h3", "", this.t("agent_connect")));
      box.appendChild(make("p", "", info.intro));
      for (const [label, text] of info.snippets) {
        box.appendChild(make("p", "", label));
        box.appendChild(make("pre", "", text));
      }
      for (const note of info.notes) box.appendChild(make("p", "", note));
      const buttons = make("div", "buttons");
      if (info.paired && info.can_disconnect) {
        const disconnect = make("button", "danger", this.t("agent_disconnect"));
        disconnect.type = "button";
        disconnect.addEventListener("click", () => {
          this.$emit("glimpse_mcp_disconnect", {});
          this.hideConnect();
        });
        buttons.appendChild(disconnect);
      }
      const close = make("button", "", this.t("close"));
      close.type = "button";
      close.addEventListener("click", () => this.hideConnect());
      buttons.appendChild(close);
      box.appendChild(buttons);
      this.connectBox = box;
      this.log.prepend(box);
      this.log.scrollTop = 0;
      this.setOpen(true);
    },
    hideConnect() {
      if (this.connectBox) this.connectBox.remove();
      this.connectBox = null;
    },
    setPushed(pushed) {
      if (pushed && !document.getElementById("glimpse-push-style")) {
        const style = make("style", "", PUSH_STYLE);
        style.id = "glimpse-push-style";
        document.head.appendChild(style);
      }
      document.body.style.setProperty("--glimpse-width", `${this.width}px`);
      document.body.classList.toggle("glimpse-open", pushed);
      // Charts and grids re-measure themselves on this.
      window.dispatchEvent(new Event("resize"));
    },
    showEmpty() {
      this.log.replaceChildren();
      if (this.connectBox) this.log.appendChild(this.connectBox);
      const empty = make("div", "empty");
      empty.appendChild(make("p", "", this.t(this.config.chat === false ? "empty_agent" : "empty")));
      if (this.config.suggestions.length && this.config.chat !== false) {
        const list = make("div", "suggestions");
        for (const suggestion of this.config.suggestions) {
          const button = make("button", "suggestion", suggestion);
          button.type = "button";
          button.addEventListener("click", () => this.ask(suggestion));
          list.appendChild(button);
        }
        empty.appendChild(list);
      }
      this.log.appendChild(empty);
    },
    setSaveStatus(text) {
      this.saveStatus.textContent = text;
    },
    showHistory(saved, problem) {
      // Titles come from the server as plain text, and go in with textContent only.
      if (!saved) this.$emit("glimpse_history", {});
      else if (!this.historyBox) return;  // Closed while it was loading.
      this.hideHistory();
      const box = make("div", "history");
      box.setAttribute("role", "region");
      box.setAttribute("aria-label", this.t("history"));
      const back = make("button", "back", this.t("history_back"));
      back.type = "button";
      back.addEventListener("click", () => this.hideHistory());
      box.appendChild(back);
      if (problem) box.appendChild(make("p", "problem", problem));
      if (!saved) box.appendChild(make("p", "", this.t("history_loading")));
      else if (!saved.length && !problem) box.appendChild(make("p", "", this.t("history_empty")));
      for (const item of saved || []) box.appendChild(this.savedRow(item));
      this.historyBox = box;
      this.log.hidden = true;
      this.log.after(box);
      this.historyButton.setAttribute("aria-expanded", "true");
    },
    savedRow(item) {
      const row = make("div", "saved");
      const open = make("button", "reopen");
      open.type = "button";
      open.appendChild(make("span", "title", item.title));
      open.appendChild(make("span", "when", this.dateText(item.updated)));
      open.title = item.title;
      open.addEventListener("click", () => {
        open.disabled = true;
        this.$emit("glimpse_history_open", { id: item.id });
      });
      const remove = make("button", "remove", this.t("history_delete"));
      remove.type = "button";
      remove.setAttribute("aria-label", this.t("history_delete_this", { title: item.title }));
      remove.addEventListener("click", () => {
        if (!remove.classList.contains("sure")) {
          remove.classList.add("sure");
          remove.textContent = this.t("history_confirm");
          remove.removeAttribute("aria-label");
          return;
        }
        remove.disabled = true;
        this.$emit("glimpse_history_delete", { id: item.id });
      });
      row.append(open, remove);
      return row;
    },
    hideHistory() {
      if (!this.historyBox) return;
      this.historyBox.remove();
      this.historyBox = null;
      this.log.hidden = false;
      this.historyButton.setAttribute("aria-expanded", "false");
    },
    dateText(seconds) {
      return new Date(seconds * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
    },
    clear() {
      this.turnNodes.clear();
      this.setBusy(false);
      this.setSaveStatus("");
      this.showEmpty();
    },
    setBusy(busy) {
      this.busy = busy;
      this.sendButton.textContent = this.t(busy ? "stop" : "send");
      this.sendButton.classList.toggle("stop", busy);
    },
    upsert(turn) {
      let nodes = this.turnNodes.get(turn.id);
      if (!nodes) {
        if (this.turnNodes.size === 0) {
          this.log.replaceChildren();
          if (this.connectBox) this.log.appendChild(this.connectBox);
        }
        // Follow-ups only belong under the latest answer.
        for (const other of this.turnNodes.values()) this.setFollowUps(other, []);
        const root = make("div", "turn");
        root.appendChild(make("div", turn.agent ? "question agent" : "question", turn.question));
        // An answer from before may hold old numbers, so it says when it was.
        if (turn.restored && turn.asked_at) root.appendChild(make("div", "asked", this.dateText(turn.asked_at)));
        const answer = make("div", "answer");
        root.appendChild(answer);
        this.log.appendChild(root);
        nodes = { root, answer, inspection: null, open: false };
        this.turnNodes.set(turn.id, nodes);
      }
      this.renderTurn(turn, nodes);
      const active = ["reading", "thinking", "streaming"].includes(turn.status);
      const latest = [...this.turnNodes.values()].pop() === nodes;
      this.setFollowUps(nodes, latest && !active && this.config.chat !== false ? turn.follow_ups || [] : []);
      this.setBusy(active);
      if (this.follow) this.log.scrollTop = this.log.scrollHeight;
    },
    setFollowUps(nodes, questions) {
      // Questions the assistant suggests asking next. They came from the server as plain text, set with textContent.
      if (nodes.followUps) nodes.followUps.remove();
      nodes.followUps = null;
      if (!questions.length) return;
      const list = make("div", "suggestions follow-ups");
      list.setAttribute("role", "group");
      list.setAttribute("aria-label", this.t("follow_ups"));
      for (const question of questions) {
        const button = make("button", "follow-up", question);
        button.type = "button";
        button.addEventListener("click", () => {
          if (this.busy) return;
          this.setFollowUps(nodes, []);
          this.ask(question);
        });
        list.appendChild(button);
      }
      nodes.root.appendChild(list);
      nodes.followUps = list;
    },
    renderTurn(turn, nodes) {
      const answer = nodes.answer;
      const details = nodes.details;
      answer.replaceChildren();
      const sources = new Map(turn.sources.map((source) => [source.id, { ...source, turn: turn.id, restored: !!turn.restored }]));
      if (turn.blocks.length) {
        const body = make("div", "body");
        for (const block of turn.blocks) body.appendChild(this.renderBlock(block, sources));
        answer.appendChild(body);
      }
      if (turn.actions && turn.actions.length) answer.appendChild(this.renderActions(turn.actions, turn.id));
      if (turn.approval) answer.appendChild(this.renderApproval(turn.approval));
      if (turn.progress) answer.appendChild(make("div", "progress", turn.progress));
      if (turn.error) answer.appendChild(make("div", "error", turn.error));
      for (const notice of turn.notices) answer.appendChild(make("div", "notice", notice));
      if (turn.sources.length) {
        const meta = make("div", "meta");
        meta.appendChild(make("span", "", this.t("sources")));
        for (const source of sources.values()) {
          const chip = make("button", "source", source.label);
          chip.type = "button";
          if (source.restored) {
            // The page was reloaded since this answer, so the element it read may be gone.
            chip.disabled = true;
            chip.title = this.t("old_source");
          } else {
            chip.title = this.t("show_source", { source: source.label });
            chip.addEventListener("click", () => this.reveal(source));
          }
          meta.appendChild(chip);
        }
        answer.appendChild(meta);
      }
      if (["done", "stopped"].includes(turn.status) && turn.blocks.length && !turn.agent) {
        answer.appendChild(this.updateToolbar(turn, nodes));
      }
      if (this.config.inspector && !["reading", "thinking", "streaming"].includes(turn.status) && turn.tokens !== null) {
        answer.appendChild(details || this.buildDetails(turn, nodes));
      }
    },
    toolButton(name, label) {
      const button = make("button", `tool ${name}`);
      button.type = "button";
      button.title = label;
      button.setAttribute("aria-label", label);
      button.appendChild(icon(name));
      return button;
    },
    updateToolbar(turn, nodes) {
      // Built once for each answer and kept, so that a comment being typed survives the answer being drawn again.
      if (!nodes.toolbar) nodes.toolbar = this.buildToolbar(turn, nodes);
      const { bar, copy, thumbs, status, comment } = nodes.toolbar;
      copy.onclick = () => this.copyAnswer(turn, copy, status);
      if (thumbs) {
        const { rating, comment: said, failed } = turn.feedback;
        for (const [name, button] of Object.entries(thumbs)) button.setAttribute("aria-pressed", String(rating === name));
        comment.hidden = !rating || Boolean(said);
        status.textContent = failed ? this.t("feedback_failed") : said ? this.t("feedback_thanks") : "";
      }
      return bar;
    },
    buildToolbar(turn, nodes) {
      const bar = make("div", "toolbar");
      const copy = this.toolButton("copy", this.t("copy"));
      bar.appendChild(copy);
      const status = make("span", "tool-status");
      status.setAttribute("role", "status");
      let thumbs = null;
      let comment = null;
      if (this.config.feedback && turn.rateable) {
        thumbs = { up: this.toolButton("up", this.t("good_answer")), down: this.toolButton("down", this.t("bad_answer")) };
        const send = (rating, text) => this.$emit("glimpse_feedback", { turn: turn.id, rating, comment: text });
        comment = make("div", "comment");
        comment.hidden = true;
        const box = make("textarea");
        box.rows = 1;
        box.maxLength = 2000;
        box.placeholder = this.t("comment_placeholder");
        box.setAttribute("aria-label", this.t("comment"));
        const submit = () => {
          const rating = Object.keys(thumbs).find((name) => thumbs[name].getAttribute("aria-pressed") === "true");
          if (rating && box.value.trim()) send(rating, box.value.trim());
        };
        for (const type of ["keydown", "keyup"]) {
          box.addEventListener(type, (event) => {
            event.stopPropagation();
            if (type === "keydown" && event.key === "Enter" && !event.shiftKey && !event.isComposing) {
              event.preventDefault();
              submit();
            }
          });
        }
        const done = make("button", "", this.t("send_comment"));
        done.type = "button";
        done.addEventListener("click", submit);
        comment.append(box, done);
        for (const [name, button] of Object.entries(thumbs)) {
          button.addEventListener("click", () => {
            if (button.getAttribute("aria-pressed") !== "true") send(name, box.value.trim());
          });
          bar.appendChild(button);
        }
      }
      bar.appendChild(status);
      if (comment) bar.appendChild(comment);
      return { bar, copy, thumbs, status, comment };
    },
    copyAnswer(turn, button, status) {
      const body = make("div");
      for (const block of turn.blocks) body.appendChild(this.renderBlock(block, new Map()));
      for (const chip of body.querySelectorAll(".ref")) chip.remove();
      for (const cell of body.querySelectorAll("td, th")) if (isFormula(cell.textContent.trim())) cell.prepend("'");
      const html = new XMLSerializer().serializeToString(body);
      const text = turn.blocks.map(blockText).join("\n\n");
      const say = (message) => {
        status.textContent = message;
        clearTimeout(button.timer);
        button.timer = setTimeout(() => { if (status.textContent === message) status.textContent = ""; }, 2000);
      };
      writeClipboard(text, html).then(() => say(this.t("copied")), () => say(this.t("copy_failed")));
    },
    renderActions(actions, turnId) {
      const row = make("div", "actions");
      for (const action of actions) {
        const shown = action.arguments.map(([name, value]) => `${name}: ${value}`).join(", ");
        const text = `${this.t(`action_${action.status}`)}: ${action.label}${shown ? ` (${shown})` : ""}`;
        const chip = make("span", `action ${action.status}`, text);
        chip.title = text;
        row.appendChild(chip);
        if (action.undoable) {
          const undo = make("button", "undo", this.t("undo"));
          undo.type = "button";
          undo.title = this.t("undo_action", { action: action.label });
          undo.addEventListener("click", () => {
            undo.disabled = true;
            this.$emit("glimpse_undo", { turn: turnId, index: actions.indexOf(action) });
          });
          row.appendChild(undo);
        }
      }
      return row;
    },
    renderApproval(approval) {
      // Everything here came from the server as plain values, and goes in with textContent only.
      const card = make("div", `approval ${approval.level}`);
      card.setAttribute("role", "group");
      const title = this.t("approve_title", { action: approval.label });
      card.setAttribute("aria-label", title);
      card.appendChild(make("h3", "", title));
      if (approval.description) card.appendChild(make("p", "", approval.description));
      if (approval.arguments.length) {
        const list = make("dl");
        for (const [name, value] of approval.arguments) {
          list.appendChild(make("dt", "", name));
          list.appendChild(make("dd", "", value));
        }
        card.appendChild(list);
      }
      const buttons = make("div", "buttons");
      const approve = make("button", "approve", this.t("approve"));
      approve.type = "button";
      const decline = make("button", "decline", this.t("decline"));
      decline.type = "button";
      const answer = (approved) => {
        approve.disabled = decline.disabled = true;
        this.$emit("glimpse_approve", { id: approval.id, approved });
      };
      approve.addEventListener("click", () => answer(true));
      decline.addEventListener("click", () => answer(false));
      buttons.appendChild(approve);
      buttons.appendChild(decline);
      card.appendChild(buttons);
      return card;
    },
    buildDetails(turn, nodes) {
      const details = make("details");
      details.appendChild(make("summary", "", this.t("inspector")));
      nodes.details = details;
      nodes.inspection = make("div", "inspection");
      details.appendChild(nodes.inspection);
      details.addEventListener("toggle", () => {
        if (details.open && !nodes.inspection.childElementCount) this.$emit("glimpse_inspect", { id: turn.id });
      });
      return details;
    },
    showInspection(data) {
      const nodes = this.turnNodes.get(data.id);
      if (!nodes || !nodes.inspection) return;
      const box = nodes.inspection;
      box.replaceChildren();
      if (!data.available) {
        box.appendChild(make("div", "", this.t("inspector_empty")));
        return;
      }
      if (data.budget === null) {
        box.appendChild(make("div", "", this.t("inspector_no_budget", { tokens: data.tokens.toLocaleString() })));
      } else {
        box.appendChild(make("div", "", this.t("inspector_tokens", { tokens: data.tokens.toLocaleString(), budget: data.budget.toLocaleString() })));
        const meter = make("div", "meter");
        const bar = make("span");
        bar.style.width = `${Math.min(100, (100 * data.tokens) / data.budget)}%`;
        meter.appendChild(bar);
        box.appendChild(meter);
      }
      const parts = make("div", "parts");
      for (const [name, tokens] of data.parts) {
        parts.appendChild(make("span", "", name));
        parts.appendChild(make("span", "", tokens.toLocaleString()));
      }
      box.appendChild(parts);
      if (data.dropped_messages) box.appendChild(make("div", "", this.t("inspector_dropped", { count: data.dropped_messages })));
      if (data.usage && !data.usage.estimated) {
        const cached = data.usage.cached ? this.t("inspector_cached", { tokens: data.usage.cached.toLocaleString() }) : "";
        const cost = data.usage.cost === null ? "" : `, $${data.usage.cost.toFixed(4)}`;
        box.appendChild(make("div", "", this.t("inspector_usage", {
          input: data.usage.input.toLocaleString(), cached, output: data.usage.output.toLocaleString(), cost })));
      }
      if (data.tool_calls.length) {
        box.appendChild(make("div", "", this.t("inspector_tools")));
        box.appendChild(make("pre", "", data.tool_calls.map((call) => `${call.name} ${call.arguments}`).join("\n")));
      }
      if (data.actions && data.actions.length) {
        box.appendChild(make("div", "", this.t("inspector_actions")));
        box.appendChild(make("pre", "", data.actions.map((action) =>
          `${action.name} ${action.arguments} -> ${action.status}${action.confirmed ? ` ${this.t("inspector_approved")}` : ""}${action.result ? `\n  ${action.result}` : ""}`).join("\n")));
      }
      if (data.images && data.images.length) {
        // Images the server captured and checked. They are decoded here and drawn on a canvas, so the panel
        // never has an <img> element, and nothing in it can make the browser load anything from the network.
        box.appendChild(make("div", "", this.t("inspector_images")));
        const row = make("div", "images");
        for (const image of data.images) {
          const match = typeof image.data_url === "string" ? SAFE_IMAGE.exec(image.data_url) : null;
          if (!match) continue;
          const figure = make("figure");
          const canvas = make("canvas");
          canvas.setAttribute("role", "img");
          canvas.setAttribute("aria-label", this.t("inspector_image", { source: image.label }));
          const bytes = Uint8Array.from(atob(match[2]), (character) => character.charCodeAt(0));
          createImageBitmap(new Blob([bytes], { type: `image/${match[1]}` })).then((bitmap) => {
            canvas.width = bitmap.width;
            canvas.height = bitmap.height;
            canvas.getContext("2d").drawImage(bitmap, 0, 0);
            canvas.dataset.drawn = "true";
          }).catch(() => figure.remove());
          figure.appendChild(canvas);
          figure.appendChild(make("figcaption", "", `${image.label} [${image.element_id}], ${image.width}×${image.height}, ${Math.max(1, Math.round(image.bytes / 1024))} KB`));
          row.appendChild(figure);
        }
        box.appendChild(row);
      }
      if (data.system_prompt) {
        box.appendChild(make("div", "", this.t("inspector_system_prompt")));
        box.appendChild(make("pre", "", data.system_prompt));
      }
      if (data.developer_context) {
        box.appendChild(make("div", "", this.t("inspector_context")));
        box.appendChild(make("pre", "", data.developer_context));
      }
      box.appendChild(make("div", "", this.t("inspector_page")));
      box.appendChild(make("pre", "", data.page));
    },
    reveal(source) {
      const find = () => (source.dom ? document.getElementById(source.dom) : null);
      const show = (target) => {
        target.scrollIntoView({ behavior: "smooth", block: "center" });
        target.animate(
          [{ outline: "3px solid #3b5bdb", outlineOffset: "2px" }, { outline: "3px solid transparent", outlineOffset: "2px" }],
          { duration: 1600, easing: "ease-out" },
        );
      };
      const target = find();
      if (target) return show(target);
      if (!source.reveal) return;
      // The source is on another tab. The server opens it, as a click on the tab would, and then it can be shown.
      this.$emit("glimpse_reveal", { turn: source.turn, id: source.id });
      const deadline = performance.now() + 2000;
      const wait = () => {
        const found = find();
        if (found) requestAnimationFrame(() => show(found));
        else if (performance.now() < deadline) setTimeout(wait, 50);
      };
      setTimeout(wait, 50);
    },
    renderBlock(block, sources) {
      switch (block.t) {
        case "h":
          return this.withInline(make(`h${Math.min(block.level + 2, 4)}`), block.c, sources);
        case "code": {
          const pre = make("pre");
          pre.appendChild(make("code", "", block.v));
          return pre;
        }
        case "hr":
          return make("hr");
        case "quote":
          return this.withInline(make("blockquote"), block.c, sources);
        case "ul":
        case "ol": {
          const list = make(block.t);
          for (const item of block.items) list.appendChild(this.withInline(make("li"), item, sources));
          return list;
        }
        case "table": {
          const wrap = make("div", "tablewrap");
          const table = make("table");
          const head = make("tr");
          for (const cell of block.head) head.appendChild(this.withInline(make("th"), cell, sources));
          table.appendChild(head);
          for (const row of block.rows) {
            const tr = make("tr");
            for (const cell of row) tr.appendChild(this.withInline(make("td"), cell, sources));
            table.appendChild(tr);
          }
          wrap.appendChild(table);
          return wrap;
        }
        default:
          return this.withInline(make("p"), block.c || [], sources);
      }
    },
    withInline(parent, nodes, sources) {
      for (const node of nodes) parent.appendChild(this.renderInline(node, sources));
      return parent;
    },
    renderInline(node, sources) {
      switch (node.t) {
        case "b":
          return this.withInline(make("strong"), node.c, sources);
        case "i":
          return this.withInline(make("em"), node.c, sources);
        case "code":
          return make("code", "", node.v);
        case "note":
          return make("span", "note", node.v);
        case "a": {
          // The server already checked this. The browser refuses anything else as a second line of defence.
          if (!/^(https?:\/\/|\/(?![\/\\]))/i.test(node.href)) return this.withInline(make("span"), node.c, sources);
          const link = this.withInline(make("a"), node.c, sources);
          link.href = node.href;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          return link;
        }
        case "ref": {
          const source = sources.get(node.id);
          const chip = make("button", "ref", source ? source.label : node.id);
          chip.type = "button";
          if (source && !source.restored) chip.addEventListener("click", () => this.reveal(source));
          return chip;
        }
        default:
          return document.createTextNode(node.v);
      }
    },
  },
};
