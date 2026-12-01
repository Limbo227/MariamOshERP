/* Entry tables (production, sale): product typed or picked from suggestions, then a number.
   Shows the unit, stock and weight as soon as the product is recognised, keeps totals,
   Enter jumps to the next cell and adds a row at the end. The server checks everything again. */
(function () {
  "use strict";

  function key(text) {
    return (text || "").trim().replace(/\s+/g, " ").toLowerCase();
  }

  function num(text) {
    var raw = (text || "").replace(/[\s ]/g, "").replace(",", ".");
    if (!raw) return null;
    var value = Number(raw);
    return isFinite(value) ? value : NaN;
  }

  function fmt(value, decimals) {
    if (value === null || isNaN(value)) return "—";
    var parts = value.toFixed(decimals || 0).split(".");
    parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, " ");
    if (parts[1] && /^0+$/.test(parts[1])) return parts[0];
    return parts.join(",");
  }

  function priceText(raw) {
    return String(raw).replace(/\.00$/, "").replace(".", ",");
  }

  var lastTotal = 0;

  function setAll(selector, value) {
    document.querySelectorAll(selector).forEach(function (el) { el.textContent = value; });
  }

  document.querySelectorAll("[data-lines]").forEach(function (table) {
    var info = JSON.parse(document.getElementById(table.dataset.lines).textContent);
    var byKey = {};
    Object.keys(info).forEach(function (name) { byKey[key(name)] = info[name]; });
    var tbody = table.querySelector("tbody");

    function update() {
      var sacks = 0, kg = 0, sum = 0;
      tbody.querySelectorAll("tr").forEach(function (tr, index) {
        var n = tr.querySelector("[data-n]");
        if (n) n.textContent = index + 1;
        var product = byKey[key(tr.querySelector("[name=product]").value)];
        var count = num(tr.querySelector("[name=count]").value);
        var price = tr.querySelector("[name=price]");
        var unit = tr.querySelector("[data-unit]");
        var stock = tr.querySelector("[data-stock]");
        var weight = tr.querySelector("[data-kg]");
        var amount = tr.querySelector("[data-amount]");
        if (unit) unit.textContent = product ? product.unit : "";
        if (stock) stock.textContent = product ? "на складе " + product.stock : "";
        if (price && !price.dataset.touched) {
          if (product && product.price) { price.value = priceText(product.price); price.dataset.auto = "1"; }
          else if (price.dataset.auto) { price.value = ""; delete price.dataset.auto; }
        }
        var kgValue = product && product.kg && count ? count * Number(product.kg) : null;
        if (weight) weight.textContent = kgValue ? fmt(kgValue) + " кг" : "";
        if (product && count) {
          if (product.unit === "меш.") sacks += count;
          if (kgValue) kg += kgValue;
        }
        if (amount) {
          var p = price ? num(price.value) : null;
          var a = count && p ? count * p : null;
          amount.textContent = a ? fmt(a, 2) : "";
          if (a) sum += a;
        }
      });
      setAll("[data-total-sacks]", fmt(sacks));
      setAll("[data-total-kg]", fmt(kg));
      setAll("[data-total-sum]", fmt(sum, 2));
      lastTotal = sum;
      document.dispatchEvent(new CustomEvent("lines:total", { detail: { sum: sum } }));
    }

    function addRow() {
      var row = tbody.lastElementChild.cloneNode(true);
      row.querySelectorAll("input").forEach(function (input) {
        input.value = "";
        input.classList.remove("is-error");
        delete input.dataset.touched;
        delete input.dataset.auto;
      });
      row.querySelectorAll("[data-error]").forEach(function (el) { el.textContent = ""; });
      tbody.appendChild(row);
      update();
      return row;
    }

    tbody.addEventListener("input", function (event) {
      if (event.target.name === "price") {
        event.target.dataset.touched = "1";
        delete event.target.dataset.auto;
      }
      update();
    });
    tbody.addEventListener("change", update);
    tbody.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" || event.target.tagName !== "INPUT") return;
      event.preventDefault();
      var inputs = Array.prototype.slice.call(tbody.querySelectorAll("input"));
      var next = inputs[inputs.indexOf(event.target) + 1];
      if (!next) next = addRow().querySelector("input");
      next.focus();
    });
    tbody.addEventListener("click", function (event) {
      var button = event.target.closest("[data-remove]");
      if (!button) return;
      if (tbody.children.length > 1) button.closest("tr").remove();
      else button.closest("tr").querySelectorAll("input").forEach(function (input) { input.value = ""; });
      update();
    });
    document.querySelectorAll('[data-add-row="' + table.id + '"]').forEach(function (button) {
      button.addEventListener("click", function () { addRow().querySelector("input").focus(); });
    });
    update();
  });

  // Sale: cash goes to a cash desk, QR and transfer to a bank account. The list shows only those.
  var methods = document.querySelector("[data-pay-method]");
  var accountSelect = document.querySelector("select[name=account]");
  if (methods && accountSelect) {
    var syncAccounts = function () {
      var checked = methods.querySelector("input:checked");
      var kind = checked && checked.value === "CASH" ? "CASH" : "BANK";
      var current = accountSelect.options[accountSelect.selectedIndex];
      var firstFit = null;
      Array.prototype.forEach.call(accountSelect.options, function (option) {
        var fits = option.dataset.kind === kind;
        option.hidden = !fits;
        option.disabled = !fits;
        if (fits && !firstFit) firstFit = option;
      });
      if (!current || current.dataset.kind !== kind) {
        if (firstFit) firstFit.selected = true;
      }
    };
    methods.addEventListener("change", syncAccounts);
    syncAccounts();
  }

  // Sale: «в долг» and «долг после продажи» follow the total and the amount paid now.
  var paid = document.getElementById("paid");
  if (paid) {
    var total = lastTotal;
    var refresh = function () {
      var got = num(paid.value) || 0;
      var debt = Number(paid.dataset.debt || 0);
      setAll("[data-credit]", fmt(Math.max(total - got, 0), 2));
      setAll("[data-debt-after]", fmt(debt + total - got, 2));
    };
    document.addEventListener("lines:total", function (event) { total = event.detail.sum; refresh(); });
    paid.addEventListener("input", refresh);
    document.querySelectorAll("[data-pay-all]").forEach(function (button) {
      button.addEventListener("click", function () { paid.value = fmt(total, 2); refresh(); });
    });
    document.body.addEventListener("htmx:afterSwap", function () {
      var box = document.querySelector("[data-customer-debt]");
      paid.dataset.debt = box ? box.dataset.customerDebt : "0";
      refresh();
    });
    refresh();
  }
})();
