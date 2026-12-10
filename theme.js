/* Világos/sötét téma: az első betöltéskor a rendszerbeállítást követi, gombnyomás után a választást megjegyzi a böngésző. */
(function () {
  var K = "bf.theme", r = document.documentElement, mq = window.matchMedia("(prefers-color-scheme:dark)");
  try { var s = localStorage.getItem(K); if (s === "light" || s === "dark") r.setAttribute("data-theme", s); } catch (e) {}
  var cur = function () { return r.getAttribute("data-theme") || (mq.matches ? "dark" : "light"); };
  function paint(b) {
    var dark = cur() === "dark", t = dark ? "Váltás világos témára" : "Váltás sötét témára";
    b.setAttribute("aria-label", t); b.title = t;
    b.innerHTML = '<svg class="ic" aria-hidden="true"><use href="#i-' + (dark ? "sun" : "moon") + '"/></svg>';
  }
  document.addEventListener("DOMContentLoaded", function () {
    var b = document.getElementById("themeBtn"); if (!b) return;
    paint(b);
    b.addEventListener("click", function () {
      var n = cur() === "dark" ? "light" : "dark";
      r.setAttribute("data-theme", n);
      try { localStorage.setItem(K, n); } catch (e) {}
      paint(b);
    });
    var f = function () { paint(b); };
    if (mq.addEventListener) mq.addEventListener("change", f); else if (mq.addListener) mq.addListener(f);
  });
})();
