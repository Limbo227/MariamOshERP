// Date boxes everywhere: typed as ДД/ММ/ГГГГ (the slashes appear by themselves),
// and a calendar button that opens the browser's own date picker.
(function () {
  var ICON =
    '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">' +
    '<rect x="3.5" y="5" width="17" height="15" rx="2"></rect><path d="M3.5 9.5h17M8 3v4M16 3v4"></path></svg>';

  function toIso(text) {
    var m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec((text || "").trim());
    return m ? m[3] + "-" + m[2] + "-" + m[1] : "";
  }

  function fromIso(value) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec((value || "").trim());
    return m ? m[3] + "/" + m[2] + "/" + m[1] : "";
  }

  function mask(input) {
    var iso = fromIso(input.value);
    if (iso) {
      input.value = iso;
      return;
    }
    var digits = input.value.replace(/\D/g, "").slice(0, 8);
    var out = digits.slice(0, 2);
    if (digits.length > 2) out += "/" + digits.slice(2, 4);
    if (digits.length > 4) out += "/" + digits.slice(4);
    input.value = out;
  }

  function enhance(input) {
    // A property, not an attribute: a copied row gets a fresh calendar button.
    if (input._dateBound) return;
    input._dateBound = true;
    var wrap = input.parentNode;
    if (wrap && wrap.classList && wrap.classList.contains("date-box")) {
      wrap.querySelectorAll(".date-box-picker, .date-box-button").forEach(function (node) {
        node.remove();
      });
    } else {
      wrap = document.createElement("span");
      wrap.className = "date-box" + (input.classList.contains("w-full") || input.classList.contains("block") ? " date-box-wide" : "");
      input.parentNode.insertBefore(wrap, input);
      wrap.appendChild(input);
    }

    var picker = document.createElement("input");
    picker.type = "date";
    picker.tabIndex = -1;
    picker.className = "date-box-picker";
    picker.setAttribute("aria-hidden", "true");
    wrap.appendChild(picker);

    var button = document.createElement("button");
    button.type = "button";
    button.className = "date-box-button";
    button.title = "Календарь";
    button.setAttribute("aria-label", "Открыть календарь");
    button.innerHTML = ICON;
    button.disabled = input.disabled || input.readOnly;
    wrap.appendChild(button);

    button.addEventListener("click", function (event) {
      event.preventDefault();
      picker.value = toIso(input.value);
      if (typeof picker.showPicker === "function") {
        try {
          picker.showPicker();
          return;
        } catch (error) {
          /* fall through */
        }
      }
      picker.focus();
      picker.click();
    });
    picker.addEventListener("change", function () {
      if (!picker.value) return;
      input.value = fromIso(picker.value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
    });
    input.addEventListener("input", function (event) {
      if (event.inputType && event.inputType.indexOf("delete") === 0) return;
      mask(input);
    });
  }

  function enhanceAll(root) {
    (root || document).querySelectorAll("input[data-date]").forEach(enhance);
  }

  enhanceAll(document);
  // Rows added by a form's «+ строка» copy a template row: give their date boxes the button too.
  new MutationObserver(function (records) {
    records.forEach(function (record) {
      record.addedNodes.forEach(function (node) {
        if (node.nodeType === 1) enhanceAll(node);
      });
    });
  }).observe(document.body, { childList: true, subtree: true });
})();
