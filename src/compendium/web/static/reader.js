/* ARCA embedded reader (reader wave Tasks 4-5): chrome behavior + PDF.js
 * viewer + epub.js rendition.
 *
 * Four jobs, all same-origin (offline rule): theme select (server default
 * from data-theme, per-device override in localStorage; theme listeners let
 * the epub rendition follow the same plumbing), the sidebar (inline column
 * above the nav breakpoint, overlay drawer + scrim below), the PDF viewer —
 * a hand-rolled page renderer on the vendored pdf.js core API (getDocument +
 * TextLayer), lazy-rendering pages near the viewport and re-rendering on
 * zoom — and the EPUB rendition (vendored epub.js: spread display, topbar
 * prev/next + arrow/page keys, reading location persisted per document so
 * re-opening resumes). All chrome text is server-rendered (status strings
 * ride data attributes); this file holds no UI text of its own except the
 * zoom percentage. Storage keys: "arca.reader.theme.v1",
 * "arca.reader.epub-loc.v1:" + rawUrl.
 */
(function () {
  "use strict";

  var body = document.body;
  if (!body || !body.classList.contains("reader")) return;

  // --- theme: server default, per-device override ---------------------------

  var THEME_KEY = "arca.reader.theme.v1";
  var THEMES = ["light", "dark", "system"];
  var themeListeners = []; // epub rendition follows theme changes (initEpub)

  function resolveTheme(theme) {
    // "system" resolves against the OS preference; the pdf side needs no
    // JS for this (pure CSS) but the epub theme lives inside the iframe.
    if (theme !== "system") return theme;
    return window.matchMedia("(prefers-color-scheme: dark)").matches
      ? "dark"
      : "light";
  }

  function storedTheme() {
    try {
      var value = localStorage.getItem(THEME_KEY);
      return THEMES.indexOf(value) !== -1 ? value : null;
    } catch (e) {
      return null; // storage blocked: the server default stands
    }
  }

  function applyTheme(theme, persist) {
    body.setAttribute("data-theme", theme);
    document.querySelectorAll(".reader-theme-option").forEach(function (btn) {
      btn.setAttribute(
        "aria-pressed",
        String(btn.getAttribute("data-theme-option") === theme)
      );
    });
    if (persist) {
      try {
        localStorage.setItem(THEME_KEY, theme);
      } catch (e) {} // storage blocked: the choice just does not persist
    }
    themeListeners.forEach(function (fn) {
      fn(theme);
    });
  }

  function initTheme() {
    var buttons = document.querySelectorAll(".reader-theme-option");
    if (!buttons.length) return;
    var initial = storedTheme() || body.getAttribute("data-theme") || "system";
    applyTheme(initial, false);
    buttons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        applyTheme(btn.getAttribute("data-theme-option"), true);
      });
    });
  }

  // --- sidebar: column on desktop, drawer + scrim on mobile -----------------

  var NAV_BREAKPOINT = 720; // keep in sync with --arca-bp-nav (tokens.css)

  function initSidebar() {
    var sidebar = document.getElementById("reader-sidebar");
    var toggle = document.querySelector(".reader-sidebar-toggle");
    if (!sidebar || !toggle) return; // no nav: no sidebar chrome at all
    var scrim = document.querySelector(".reader-scrim");
    var close = sidebar.querySelector(".reader-sidebar-close");
    var mobile = window.matchMedia(
      "(max-width: " + NAV_BREAKPOINT + "px)"
    );

    function setOpen(open) {
      toggle.setAttribute("aria-expanded", String(open));
      sidebar.classList.toggle("open", open);
      if (scrim) scrim.hidden = !(open && mobile.matches);
    }

    function defaultOpen() {
      // Mobile is always closed by default; desktop follows the server.
      return !mobile.matches && body.getAttribute("data-sidebar-default") === "open";
    }

    toggle.addEventListener("click", function () {
      setOpen(!sidebar.classList.contains("open"));
    });
    if (close) close.addEventListener("click", function () {
      setOpen(false);
    });
    if (scrim) scrim.addEventListener("click", function () {
      setOpen(false);
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") setOpen(false);
    });
    var onModeChange = function () {
      setOpen(defaultOpen());
    };
    if (mobile.addEventListener) mobile.addEventListener("change", onModeChange);
    else mobile.addListener(onModeChange); // pre-Safari 14 engines
    setOpen(defaultOpen());
  }

  // --- PDF viewer (vendored pdf.js core API) --------------------------------

  function initPdf() {
    if (body.getAttribute("data-format") !== "pdf") return;
    var host = document.getElementById("reader-pages");
    var status = document.getElementById("reader-status");
    var rawUrl = body.getAttribute("data-raw-url");
    if (!host || !status || !rawUrl) return;

    var MIN_SCALE = 0.5;
    var MAX_SCALE = 3;
    var ZOOM_STEP = 1.2;
    var scale = 1;
    var generation = 0; // bumped on zoom: stale renders/text layers bail
    var views = [];
    var visible = []; // views currently intersecting the viewport
    var pdfjs = null;
    var zoomLevel = document.querySelector(".reader-zoom-level");

    function setZoomLabel() {
      if (zoomLevel) zoomLevel.textContent = String(Math.round(scale * 100)) + "%";
    }

    function render(view) {
      if (!pdfjs) return;
      var gen = generation;
      var cssViewport = view.page.getViewport({ scale: scale });
      var dpr = window.devicePixelRatio || 1;
      var outViewport = view.page.getViewport({ scale: scale * dpr });
      view.div.style.width = cssViewport.width + "px";
      view.div.style.height = cssViewport.height + "px";
      view.div.style.setProperty("--scale-factor", String(scale));
      view.canvas.width = Math.max(1, Math.floor(outViewport.width));
      view.canvas.height = Math.max(1, Math.floor(outViewport.height));
      view.canvas.style.width = cssViewport.width + "px";
      view.canvas.style.height = cssViewport.height + "px";
      if (view.renderTask) {
        try {
          view.renderTask.cancel();
        } catch (e) {}
      }
      view.renderTask = view.page.render({
        canvasContext: view.canvas.getContext("2d"),
        viewport: outViewport,
      });
      view.renderedScale = scale;
      return view.renderTask.promise
        .then(function () {
          if (gen !== generation) return; // zoom moved on: leave re-render to it
          if (view.textLayer) {
            view.textLayer.cancel();
            view.textLayer = null;
          }
          view.textDiv.textContent = "";
          view.textLayer = new pdfjs.TextLayer({
            textContentSource: view.page.streamTextContent(),
            container: view.textDiv,
            viewport: cssViewport,
          });
          return view.textLayer.render();
        })
        .catch(function () {
          // Cancelled renders (zoom raced us) end here; nothing to surface.
        });
    }

    var observer = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          var view = entry.target.__view;
          var at = visible.indexOf(view);
          if (entry.isIntersecting) {
            if (at === -1) visible.push(view);
            if (view.renderedScale !== scale) render(view);
          } else if (at !== -1) {
            visible.splice(at, 1);
          }
        });
      },
      { root: host.parentNode, rootMargin: "100% 0px" }
    );

    function makeView(page) {
      var div = document.createElement("div");
      div.className = "page reader-page";
      var canvas = document.createElement("canvas");
      var textDiv = document.createElement("div");
      textDiv.className = "textLayer";
      div.appendChild(canvas);
      div.appendChild(textDiv);
      var view = {
        page: page,
        div: div,
        canvas: canvas,
        textDiv: textDiv,
        textLayer: null,
        renderTask: null,
        renderedScale: null,
      };
      div.__view = view;
      views.push(view);
      host.appendChild(div);
      observer.observe(div);
    }

    document.querySelectorAll(".reader-zoom").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var factor = btn.getAttribute("data-zoom") === "in" ? ZOOM_STEP : 1 / ZOOM_STEP;
        scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, scale * factor));
        generation++;
        setZoomLabel();
        visible.forEach(render);
      });
    });

    import("/static/vendor/pdfjs/pdf.min.mjs")
      .then(function (module) {
        pdfjs = module;
        pdfjs.GlobalWorkerOptions.workerSrc =
          "/static/vendor/pdfjs/pdf.worker.min.mjs";
        return pdfjs.getDocument({ url: rawUrl }).promise;
      })
      .then(function (doc) {
        status.hidden = true;
        // getPage per page, sequentially: cheap loopback calls, ordered DOM.
        var chain = Promise.resolve();
        for (var n = 1; n <= doc.numPages; n++) {
          (function (num) {
            chain = chain.then(function () {
              return doc.getPage(num).then(makeView);
            });
          })(n);
        }
      })
      .catch(function () {
        status.textContent = status.getAttribute("data-error");
        status.hidden = false;
      });
  }

  // --- EPUB rendition (vendored epub.js; jszip loads before it, template) ---

  function initEpub() {
    if (body.getAttribute("data-format") !== "epub") return;
    var host = document.getElementById("reader-pages");
    var status = document.getElementById("reader-status");
    var rawUrl = body.getAttribute("data-raw-url");
    if (!host || !status || !rawUrl) return;

    var LOC_PREFIX = "arca.reader.epub-loc.v1:";
    var rendition = null;
    var currentTheme = body.getAttribute("data-theme") || "system";

    function fail() {
      // Corrupt/unopenable book: the status line reports it and the
      // topbar download button stays as the fallback way to read.
      status.textContent = status.getAttribute("data-error");
      status.hidden = false;
    }

    if (typeof ePub !== "function") {
      fail(); // vendored epub.min.js missing or jszip failed to load
      return;
    }

    function storedLoc() {
      try {
        return localStorage.getItem(LOC_PREFIX + rawUrl);
      } catch (e) {
        return null; // storage blocked: always start at the beginning
      }
    }

    function syncTheme(theme) {
      currentTheme = theme || currentTheme;
      if (!rendition) return; // applies once the rendition exists too
      rendition.themes.select(resolveTheme(currentTheme));
    }
    themeListeners.push(syncTheme);
    var scheme = window.matchMedia("(prefers-color-scheme: dark)");
    var onSchemeChange = function () {
      if (body.getAttribute("data-theme") === "system") syncTheme("system");
    };
    if (scheme.addEventListener) scheme.addEventListener("change", onSchemeChange);
    else scheme.addListener(onSchemeChange); // pre-Safari 14 engines

    document.querySelectorAll(".reader-page-nav").forEach(function (btn) {
      btn.addEventListener("click", function () {
        if (!rendition) return;
        if (btn.getAttribute("data-nav") === "next") rendition.next();
        else rendition.prev();
      });
    });

    document.addEventListener("keydown", function (event) {
      if (!rendition) return;
      var tag = (event.target && event.target.tagName) || "";
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(tag)) return;
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      if (event.key === "ArrowRight" || event.key === "PageDown") {
        event.preventDefault();
        rendition.next();
      } else if (event.key === "ArrowLeft" || event.key === "PageUp") {
        event.preventDefault();
        rendition.prev();
      }
    });

    window.addEventListener("resize", function () {
      if (rendition) rendition.resize();
    });

    var book = ePub(rawUrl);
    // openFailed, not book.ready, is the corrupt-book signal: the Book
    // constructor swallows open() rejections and emits this instead, so a
    // hang on ready would leave the status line spinning forever.
    book.on("openFailed", fail);
    book.ready
      .then(function () {
        rendition = book.renderTo(host, {
          width: "100%",
          height: "100%",
          // Spread (two-page) on wide viewports, single page on narrow:
          // "always" would force two columns on phones.
          spread: "auto",
          minSpreadWidth: 768,
        });
        rendition.themes.register("light", {
          body: { background: "#ffffff", color: "#1a1c20" },
        });
        rendition.themes.register("dark", [
          // epub.js 0.3.93 rule form: [selector, [[prop, value, important]]].
          // The {selector: [[prop, value, important]]} object form is NOT
          // supported by its registerRules serializer (live-smoke finding:
          // it emits empty `body {}` rules) — !important keeps publisher
          // styles from overriding night-reading colors.
          ["body", [["background", "#141519", true], ["color", "#e6e8eb", true]]],
        ]);
        syncTheme();
        rendition.on("relocated", function (location) {
          var cfi = location && location.start && location.start.cfi;
          if (!cfi) return;
          try {
            localStorage.setItem(LOC_PREFIX + rawUrl, cfi);
          } catch (e) {} // storage blocked: resume just does not persist
        });
        return rendition.display(storedLoc() || undefined);
      })
      .then(function () {
        status.hidden = true;
      })
      .catch(fail);
  }

  function init() {
    initTheme();
    initSidebar();
    initPdf();
    initEpub();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
