/* ARCA per-device school progress (hub-ux Task 7).
 *
 * Storage schema — the ONLY one, versioned in the key:
 *   localStorage["arca.progress.v1"] = {"<school_id>": {"<module_index>": true}}
 * <module_index> is the 1-based module number on the school page (the
 * checkbox's data-module). The most recently touched school (page opened or
 * box toggled) is a bare id in the sibling key "arca.progress.v1.last".
 * Privacy: everything stays in localStorage — no network calls of any kind
 * (a static guard test enforces the ban). i18n: strings arrive server-
 * rendered in data attributes (data-progress-template with a {pct}
 * placeholder, data-continue-label); this file holds no text of its own.
 */
(function () {
  "use strict";

  var KEY = "arca.progress.v1";
  var LAST_KEY = "arca.progress.v1.last";

  function readState() {
    try {
      var state = JSON.parse(localStorage.getItem(KEY) || "{}");
      return state && typeof state === "object" ? state : {};
    } catch (e) {
      return {};
    }
  }

  function writeState(state) {
    try {
      localStorage.setItem(KEY, JSON.stringify(state));
    } catch (e) {} // storage blocked/full: progress does not persist
  }

  function readLast() {
    try {
      return localStorage.getItem(LAST_KEY) || "";
    } catch (e) { return ""; }
  }

  function writeLast(schoolId) {
    try {
      localStorage.setItem(LAST_KEY, schoolId);
    } catch (e) {}
  }

  function renderProgress(el, done, total) {
    var template = el.getAttribute("data-progress-template") || "{pct}%";
    var pct = total > 0 ? Math.round((done * 100) / total) : 0;
    el.textContent = "";
    if (el.hasAttribute("data-bar")) {
      var bar = document.createElement("progress");
      bar.max = 100;
      bar.value = pct;
      el.appendChild(bar);
    }
    el.appendChild(document.createTextNode(template.replace("{pct}", String(pct))));
    el.hidden = false;
  }

  function initSchoolPage(state) {
    var boxes = document.querySelectorAll("input.module-check-input[data-school][data-module]");
    if (!boxes.length) return;
    var schoolId = boxes[0].getAttribute("data-school");
    var bar = document.querySelector(".school-progress[data-bar]");

    function refresh() {
      var done = 0;
      boxes.forEach(function (box) {
        if (box.checked) done += 1;
      });
      if (bar) renderProgress(bar, done, boxes.length);
    }

    boxes.forEach(function (box) {
      var idx = box.getAttribute("data-module");
      box.checked = Boolean(state[schoolId] && state[schoolId][idx]);
      var label = box.closest(".module-check");
      if (label) label.hidden = false;
      box.addEventListener("change", function () {
        var current = readState();
        if (!current[schoolId]) current[schoolId] = {};
        if (box.checked) current[schoolId][idx] = true;
        else delete current[schoolId][idx];
        writeState(current);
        writeLast(schoolId);
        refresh();
      });
    });
    writeLast(schoolId); // opening the school page counts as touching it
    refresh();
  }

  function initHub(state) {
    var cards = document.querySelectorAll(".school-card[data-school]");
    if (!cards.length) return;
    var candidates = [];
    cards.forEach(function (card) {
      var sid = card.getAttribute("data-school");
      var modules = [];
      try {
        modules = JSON.parse(card.getAttribute("data-modules") || "[]");
      } catch (e) {}
      var done = 0;
      modules.forEach(function (m) {
        if (state[sid] && state[sid][String(m.n)]) done += 1;
      });
      var placeholder = card.querySelector(".school-progress");
      if (placeholder) renderProgress(placeholder, done, modules.length);
      candidates.push({ id: sid, modules: modules, done: done });
    });

    var strip = document.getElementById("continue-strip");
    if (!strip) return;
    // Most recently touched school first, then page order (stable sort).
    var last = readLast();
    candidates.sort(function (a, b) {
      return (b.id === last) - (a.id === last);
    });
    for (var i = 0; i < candidates.length; i++) {
      var c = candidates[i];
      var next = c.modules.filter(function (m) {
        return !(state[c.id] && state[c.id][String(m.n)]);
      })[0];
      if (!next) continue; // school fully complete: try the next candidate
      var heading = strip.querySelector("h2");
      var label = (heading && heading.getAttribute("data-continue-label")) || "";
      var lang = document.documentElement.lang || "en";
      var link = document.createElement("a");
      link.href = "/schools/" + encodeURIComponent(c.id) +
        "?lang=" + encodeURIComponent(lang) +
        "#module-" + encodeURIComponent(next.id);
      link.textContent = (label ? label + ": " : "") + next.t;
      var p = document.createElement("p");
      p.appendChild(link);
      strip.appendChild(p);
      strip.hidden = false;
      break;
    }
  }

  function init() {
    var state = readState();
    initSchoolPage(state);
    initHub(state);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
