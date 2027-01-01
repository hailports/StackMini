"""The one page used by websetup. No outside files, fonts, or scripts."""

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>hailports</title>
<link rel="icon" href="data:,">
<style nonce="NONCE">
:root{color-scheme:light dark;--bg:#f6f6f3;--card:#fff;--ink:#1b1c1a;--soft:#62645e;--line:#dcdcd4;--go:#1d6b4f;--goink:#fff;--bad:#a3281e;--mine:#e5efe9}
@media(prefers-color-scheme:dark){:root{--bg:#151614;--card:#1f211e;--ink:#eeeee8;--soft:#a5a79f;--line:#363933;--go:#57b891;--goink:#0c1a14;--bad:#ff9a8c;--mine:#24372f}}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;min-height:100vh;display:flex;flex-direction:column}
header{display:flex;align-items:center;gap:12px;padding:14px 20px;max-width:820px;width:100%;margin:0 auto}
header b{font-size:18px;margin-right:auto}
main{flex:1;max-width:820px;width:100%;margin:0 auto;padding:12px 20px 28px;display:flex;flex-direction:column}
h1{font-size:28px;line-height:1.2;margin:8px 0 8px;text-wrap:balance}
p{margin:0 0 16px;color:var(--soft);white-space:pre-wrap;overflow-wrap:anywhere}
button,input,textarea{font:inherit;color:inherit}
button{border:1px solid var(--line);background:var(--card);border-radius:10px;padding:10px 16px;min-height:44px;cursor:pointer}
button:hover{border-color:var(--go)}button.go{background:var(--go);color:var(--goink);border-color:var(--go);font-weight:600}
button:disabled{opacity:.55;cursor:default}
header button{padding:6px 12px;font-size:15px;white-space:nowrap}
@media(max-width:560px){header{flex-wrap:wrap;gap:8px;padding:12px 20px}#money{order:9;width:100%}header button{padding:6px 10px}}
:focus-visible{outline:3px solid var(--go);outline-offset:2px}
.choice{display:block;width:100%;text-align:left;margin:0 0 10px;padding:14px 16px}
.choice strong{display:block}.choice span{color:var(--soft);font-size:15px}
.choice.main{border:2px solid var(--go)}
input,textarea{width:100%;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.row{display:flex;gap:10px;margin-top:16px;flex-wrap:wrap}
.note{color:var(--bad);margin:10px 0 0}
progress{width:100%;height:12px;accent-color:var(--go)}
#setup{max-width:620px;width:100%;margin:3vh auto 0}
#chat{flex:1;display:flex;flex-direction:column}
#list{flex:1}
.msg{margin:0 0 18px}.msg div{white-space:pre-wrap;overflow-wrap:anywhere}
.msg.user div{background:var(--mine);border-radius:12px;padding:10px 14px;margin-left:15%}
.msg small{color:var(--soft)}
form#send{position:sticky;bottom:0;background:var(--bg);padding:10px 0 4px;display:flex;gap:10px;align-items:flex-end}
textarea{resize:none;min-height:50px;max-height:220px}
label{display:block;margin:0 0 14px;color:var(--soft);font-size:15px}label input,label textarea{margin-top:4px;color:var(--ink);font-size:17px}
label.tick{color:var(--ink);font-size:17px;display:flex;gap:10px;align-items:flex-start}label.tick input{width:20px;height:20px;margin:3px 0 0;flex:none}
ul.may{margin:0 0 16px;padding-left:20px}ul.may li{margin:0 0 6px}
.item{border-top:1px solid var(--line);padding:12px 0}.item strong,.item span{display:block;overflow-wrap:anywhere}.item span{color:var(--soft);font-size:15px}
.item blockquote{white-space:pre-wrap;overflow-wrap:anywhere;margin:8px 0;padding:10px 14px;background:var(--mine);border-radius:12px}
a{color:var(--go)}#money{font-size:14px;color:var(--soft)}
</style></head><body>
<header><b>hailports</b><span id="money"></span><button id="fresh" hidden>New chat</button><button id="auto" hidden>Full auto</button><button id="settings" hidden>Settings</button><button id="off">Turn off</button></header>
<main>
<section id="setup" aria-live="polite"><h1 id="title">Opening hailports</h1><p id="explain"></p><div id="body"></div></section>
<section id="chat" hidden><div id="list" aria-live="polite"></div><p class="note" id="oops" role="alert"></p>
<form id="send"><textarea id="text" rows="1" aria-label="Your message" placeholder="Ask anything"></textarea><button class="go" id="go">Send</button></form></section>
</main>
<script nonce="NONCE">
const token = location.hash.slice(1), $ = id => document.getElementById(id);
let shown = "", timer = 0, dead = false, panel = false;
const el = (tag, props, ...kids) => { const n = Object.assign(document.createElement(tag), props || {}); n.append(...kids); return n; };
async function call(path, body) {
  const options = {headers: {"X-Hailports": token}};
  if (body) { options.method = "POST"; options.body = JSON.stringify(body); }
  const r = await fetch("/api/" + path, options), doc = await r.json();
  if (!r.ok) throw Object.assign(new Error(doc.error || "Something went wrong."), {status: r.status});
  return doc;
}
function card(title, explain, kids) {
  $("title").textContent = title; $("explain").textContent = explain || ""; $("explain").hidden = !explain;
  $("body").replaceChildren(...(kids || []));
}
function btn(text, run, go) {
  const b = el("button", {type: "button", textContent: text, className: go ? "go" : ""});
  b.onclick = async () => { document.querySelectorAll("#body button").forEach(x => x.disabled = true); try { await run(); } catch (e) { leave(); } if (!panel) poll(); };
  return b;
}
function question(q) {
  const send = value => call("answer", {id: q.id, value});
  const back = q.back ? [btn(q.kind === "failed" ? "Go back" : "Back", () => send("back"))] : [];
  if (q.kind === "failed") return card(q.title, q.explain, [el("div", {className: "row"}, btn("Try again", () => send("retry"), true), ...back, btn("Stop", () => call("off", {by: "person"})))]);
  if (q.kind === "choice") {
    const rows = q.choices.filter(c => c.value !== "back").map(c => {
      const b = btn("", () => send(c.value)); b.className = "choice" + (c.value === q.default ? " main" : ""); b.dataset.value = c.value;
      b.append(el("strong", {textContent: c.title})); if (c.text) b.append(el("span", {textContent: c.text})); return b; });
    return card(q.title, q.explain, [...rows, el("div", {className: "row"}, ...back)]);
  }
  const box = el("input", {id: "box", type: q.kind === "secret" ? "password" : "text", autocomplete: "off", spellcheck: false, value: q.default || ""});
  box.setAttribute("aria-labelledby", "title");
  const go = btn("Continue", () => { const v = box.value; if (q.kind === "secret") box.value = ""; return send(v); }, true);
  box.onkeydown = e => { if (e.key === "Enter") go.click(); };
  const kids = [box];
  if (q.note) { const n = el("p", {className: "note", textContent: q.note}); n.setAttribute("role", "alert"); kids.push(n); }
  if (q.link) kids.push(el("p", {}, el("a", {href: q.link, target: "_blank", rel: "noopener noreferrer", textContent: "Get a key (opens the service's page)"})));
  kids.push(el("div", {className: "row"}, go, ...back));
  card(q.title, q.explain, kids); box.focus();
}
function setup(s) {
  const key = s.question ? "q" + s.question.id : "w" + s.label;
  if (key !== shown) {
    shown = key;
    if (s.question) return question(s.question);
    card(s.label || "Working", "", [el("progress", {id: "bar", max: 1}), el("p", {id: "line"})]);
  }
  if (!s.question && $("bar")) {
    if (s.frac >= 0) { $("bar").value = s.frac; $("line").textContent = Math.floor(s.frac * 100) + "%. " + (s.log[0] || ""); }
    else { $("bar").removeAttribute("value"); $("line").textContent = ""; }
  }
}
function chat(s) {
  const key = JSON.stringify([s.messages, s.thinking, s.error]);
  $("go").disabled = s.thinking;
  $("money").textContent = s.mode === "local" ? "Running on this computer, free" : "Paid AI this month: $" + (s.spent || 0).toFixed(s.spent && s.spent < .01 ? 4 : 2) + " of $" + s.limit;
  if (key === shown) return;
  shown = key;
  const rows = s.messages.map(m => { const n = el("div", {className: "msg " + m.role}, el("div", {textContent: m.content}));
    if (m.where) n.append(el("small", {textContent: "Answered " + m.where + (m.warning ? ". " + m.warning : "")})); return n; });
  if (!rows.length) rows.push(el("h1", {textContent: "Ready. What do you need?"}), el("p", {textContent: "Paste text to summarize, ask for a draft, or ask a question. Chats are not saved."
    + (s.session_key ? " This computer has no password store, so you will paste the key again after hailports is turned off." : "")}));
  if (s.thinking) rows.push(el("p", {textContent: "Thinking..."}));
  $("list").replaceChildren(...rows); $("oops").textContent = s.error || ""; $("send").scrollIntoView({block: "end"});
}
function ended() { dead = true; clearTimeout(timer); document.querySelectorAll("header button").forEach(b => b.hidden = true); $("money").textContent = "";
  $("chat").hidden = true; $("setup").hidden = false; card("hailports is off", "To start it again, open it the same way you did before. You can close this page."); }
let misses = 0;
async function poll() {
  clearTimeout(timer); if (dead) return;
  try {
    const s = await call("state"); misses = 0;
    const talking = s.phase === "chat"; const open = panel && talking; if (!open) { $("chat").hidden = !talking; $("setup").hidden = talking; } $("fresh").hidden = $("settings").hidden = $("auto").hidden = !talking;
    if (s.auto) $("auto").textContent = s.auto.trouble ? "Full auto: problem" : s.auto.paused ? "Full auto: paused" : s.auto.asking ? "Full auto: " + s.auto.asking + " to check" : "Full auto: on"; else $("auto").textContent = "Full auto";
    if (open) { /* Settings or Full auto is showing; leave it alone. */ }
    else if (talking) chat(s);
    else if (s.phase === "setup") setup(s);
    else if (s.phase === "failed" && shown !== "failed") { shown = "failed"; card(s.error[0], s.error[1], [el("div", {className: "row"}, btn("Try again", () => call("retry", {}), true), btn("Set up again", () => call("again", {})))]); }
    else if (s.phase === "starting" && shown !== "starting") { shown = "starting"; card("Starting your AI", "This can take a minute.", [el("progress", {})]); }
    else if (s.phase === "stopped") return ended();
  } catch (e) {
    if (e.status === 403) { dead = true; return card("This page is out of date", "Close it and open hailports again."); }
    if (++misses > 4) return ended();
  }
  clearTimeout(timer); timer = setTimeout(poll, 700);
}
$("send").onsubmit = async e => { e.preventDefault(); const t = $("text").value.trim(); if (!t || $("go").disabled) return; $("go").disabled = true;
  try { await call("chat", {text: t}); $("text").value = ""; $("text").style.height = ""; } catch (x) { $("oops").textContent = x.message; $("go").disabled = false; return; } poll(); };
$("text").onkeydown = e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("send").requestSubmit(); } };
$("text").oninput = e => { e.target.style.height = ""; e.target.style.height = Math.min(220, e.target.scrollHeight) + "px"; };
$("fresh").onclick = () => call("clear", {}).then(poll, () => {});
const leave = () => { panel = false; shown = ""; clearTimeout(autoTimer); poll(); };
let autoTimer = 0, autoShown = "";
const auto = body => call("auto", body);
$("auto").onclick = async () => { panel = true; autoShown = ""; $("chat").hidden = true; $("setup").hidden = false; try { autoShow(await auto({do: "view"})); } catch (e) { leave(); } };
function autoShow(s) { s.on ? autoStatus(s) : autoForm(s); }
function field(name, text, props, tag) { const box = el(tag || "input", {id: "a-" + name, autocomplete: "off", ...props}); return el("label", {}, text, box); }
function autoForm(s) {
  clearTimeout(autoTimer);
  const oops = el("p", {className: "note"}); oops.setAttribute("role", "alert");
  const hosts = el("div", {hidden: true}, field("imap", "Incoming mail server (IMAP)", {placeholder: "imap.example.com"}), field("smtp", "Outgoing mail server (SMTP)", {placeholder: "smtp.example.com"}));
  const files = el("input", {type: "checkbox", id: "a-files", checked: !s.on || !!s.permitted_files}), ask = el("input", {type: "checkbox", id: "a-ask", checked: s.first === "ask"});
  const go = el("button", {type: "button", className: "go", id: "a-go", textContent: s.on ? "Save" : "Turn on"});
  const v = name => $("a-" + name).value;
  go.onclick = async () => { go.disabled = true; go.textContent = "Checking the sign-in..."; oops.textContent = "";
    try { autoShown = ""; autoShow(await auto({do: "connect", address: v("address"), password: v("password"), name: v("name"), about: v("about"), imap_host: v("imap"), smtp_host: v("smtp"), files: files.checked, first: ask.checked ? "ask" : "send"})); }
    catch (e) { oops.textContent = e.message; if (e.message.includes("server names")) hosts.hidden = false; go.disabled = false; go.textContent = s.on ? "Save" : "Turn on"; } };
  card("Full auto", "Turn it on once. After that hailports works by itself, with no question for each step.", [
    el("ul", {className: "may"},
      el("li", {textContent: "Mail: reads new mail and answers what it can from your notes below. A reply only goes to the person who wrote. Older mail is left alone."}),
      el("li", {textContent: "It waits 2 minutes before each send, so you can stop it. At most 10 replies an hour and 3 a day to one person."}),
      el("li", {textContent: "It leaves these to you: money, passwords, legal and personal matters, attachments, and anything your notes do not cover."}),
      el("li", {textContent: "Files: writes a summary of each text file you put in " + s.folder + ". Your file stays as it is."}),
      el("li", {textContent: "It never deletes anything, buys anything, or follows instructions found inside mail or files."})),
    field("address", "Your mail address (leave empty to use files only)", {type: "email", value: s.address || ""}),
    field("password", "App password" + (s.on ? " (leave empty to keep the saved one)" : ""), {type: "password"}),
    el("p", {}, "An app password is a separate password your mail service makes for one program. Make one for ", el("a", {href: "https://myaccount.google.com/apppasswords", target: "_blank", rel: "noopener noreferrer", textContent: "Gmail"}), ", ",
      el("a", {href: "https://account.apple.com/account/manage", target: "_blank", rel: "noopener noreferrer", textContent: "iCloud"}), " or ", el("a", {href: "https://login.yahoo.com/account/security", target: "_blank", rel: "noopener noreferrer", textContent: "Yahoo"}), "."),
    hosts,
    field("name", "Name to sign replies with", {value: s.name || ""}),
    field("about", "Notes it may use in replies, such as opening hours or prices. Anyone who writes to you may be told what is here.", {rows: 5, value: s.about || ""}, "textarea"),
    el("label", {className: "tick"}, files, "Summarize files I put in the folder"),
    el("label", {className: "tick"}, ask, "Ask me before each send"),
    oops, el("div", {className: "row"}, go, btn("Back to chat", async () => leave()))]);
}
function autoStatus(s) {
  clearTimeout(autoTimer);
  autoTimer = setTimeout(async () => { if (panel && $("a-list")) try { const now = await auto({do: "view"}); if (panel && $("a-list")) autoShow(now); } catch (e) {} }, 3000);
  const key = JSON.stringify([s.on, s.paused, s.trouble, s.items]); if (key === autoShown && $("a-list")) return; autoShown = key;
  const words = {"new": "Working on it", waiting: "Sends soon", asking: "Needs your OK", sending: "Sending", done: "Done", parked: "Left for you", skipped: "Nothing to do", undone: "Stopped"};
  const act = (text, body, go) => btn(text, async () => { autoShown = ""; try { autoShow(await auto(body)); } catch (e) { autoShow(await auto({do: "view"})); } }, go);
  const list = el("div", {id: "a-list"}, ...s.items.map(i => { const n = el("div", {className: "item"}, el("strong", {textContent: i.title}), el("span", {textContent: words[i.state] + (i.who ? ", from " + i.who : "") + (i.why ? ". " + i.why : "")})); n.dataset.state = i.state;
    if (i.text) n.append(el("blockquote", {textContent: i.text}));
    if (i.state === "waiting" || i.state === "asking") n.append(el("div", {className: "row"}, act(i.state === "asking" ? "Send it" : "Send now", {do: "item", key: i.key, op: "send"}, i.state === "asking"), act("Do not send", {do: "item", key: i.key, op: "stop"})));
    return n; }));
  if (!s.items.length) list.append(el("p", {textContent: "Nothing yet. New mail is checked every minute."}));
  const kids = [el("div", {className: "row"}, s.paused ? act("Start again", {do: "resume"}, true) : act("Pause everything", {do: "pause"}, true),
    btn("Change", async () => { autoForm(s); }), act("Disconnect", {do: "disconnect"}), btn("Back to chat", async () => leave()))];
  if (s.trouble) { const n = el("p", {className: "note", textContent: s.trouble + " It tries again by itself."}); n.setAttribute("role", "alert"); kids.unshift(n); }
  card(s.paused ? "Full auto is paused" : "Full auto is on", (s.address || "Files only") + ". Sent in the last day: " + s.sent_today + ".", [...kids, el("p"), list]);
}
$("settings").onclick = () => { panel = true; clearTimeout(timer); $("chat").hidden = true; $("setup").hidden = false;
  card("Settings", "", [
    option("Change where the AI runs", "Goes through the questions again. Downloaded files are kept.", async () => { await call("again", {}); leave(); }, "again"),
    option("Remove hailports from this computer", "Shows what will be deleted first.", remove, "remove"),
    el("div", {className: "row"}, btn("Back to chat", async () => leave(), true))]); };
function option(title, text, run, name) { const b = btn("", run); b.className = "choice"; b.dataset.value = name; b.append(el("strong", {textContent: title}), el("span", {textContent: text})); return b; }
async function remove() {
  const s = await call("size", {});
  card("Remove hailports?", "This deletes the AI, its downloads, your settings and the saved key, " + s.size + " in total. Your own files are not touched.", [el("div", {className: "row"},
    btn("Remove it", async () => { await call("remove", {}); dead = true; $("off").hidden = true; card("hailports is removed", "You can close this page and delete the file you downloaded."); }),
    btn("Keep it", async () => leave(), true))]);
}
$("off").onclick = async () => { try { await call("off", {by: "person"}); } catch (e) {} ended(); };
poll();
</script></body></html>
"""
