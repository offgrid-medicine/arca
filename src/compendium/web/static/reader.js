/* ARCA embedded reader (reader wave Task 4): chrome behavior + PDF.js
 * viewer.
 *
 * Three jobs, all same-origin (offline rule): theme select (server default
 * from data-theme, per-device override in localStorage), the sidebar
 * (inline column above the nav breakpoint, overlay drawer + scrim below,
 * default per data-sidebar-default on desktop and closed on mobile), and
 * the PDF viewer — a hand-rolled page renderer on the vendored pdf.js core
 * API (getDocument + TextLayer), lazy-rendering pages near the viewport
 * and re-rendering on zoom. All chrome text is server-rendered (status
 * strings ride data attributes); this file holds no UI text of its own
 * except the zoom percentage. Storage keys: "arca.reader.theme.v1".
 */
(function () {
  "use strict";

  var body = document.body;
  if (!body || !body.classList.contains("reader")) return;

  // --- theme: server default, per-device override ---------------------------

  var THEME_KEY = "arca.reader.theme.v1";
  var THEMES = ["light", "dark", "system"];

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

  function init() {
    initTheme();
    initSidebar();
    initPdf();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
