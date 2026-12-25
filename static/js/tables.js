// The heading of a long table stays in sight while the page scrolls.
// A box that scrolls sideways would hold its heading inside itself, so a table that fits its box
// gets the class is-fitting (static/src/app.css): its box does not scroll and the heading sticks to the page.
(function () {
  function measure(box) {
    var table = box.querySelector(":scope > .data-table");
    if (!table) return;
    // A box of a limited height scrolls by itself: it must keep its scrolling.
    var free = getComputedStyle(box).maxHeight === "none";
    box.classList.toggle("is-fitting", free && table.offsetWidth <= box.clientWidth + 1);
  }

  var boxes = document.querySelectorAll(".overflow-x-auto:has(> .data-table)");
  if (!boxes.length || !window.ResizeObserver) return;
  var bar = document.querySelector("[data-embed-header]");
  function top() {
    var sticky = bar && getComputedStyle(bar).position === "sticky";
    document.documentElement.style.setProperty("--table-top", (sticky ? bar.offsetHeight : 0) + "px");
  }
  var watcher = new ResizeObserver(function (entries) {
    top();
    entries.forEach(function (entry) {
      measure(entry.target);
    });
  });
  boxes.forEach(function (box) {
    watcher.observe(box);
  });
})();
