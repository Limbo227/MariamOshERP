/* The star in a page's title (apps/ui/templatetags/ui_format.favorite_star): adds the page to
 * «Избранное» or takes it out (apps/ui/favorites.py). Inside a workplace window the list on the
 * left follows at once (static/js/workspace.js).
 */
(function () {
  "use strict";

  var FAILED = "Не получилось. Обновите страницу (F5) и попробуйте снова.";

  function host() {
    try {
      return window.top !== window ? window.parent.ErpTabs : null;
    } catch (e) {
      return null;
    }
  }

  document.addEventListener("click", function (event) {
    var star = event.target.closest ? event.target.closest("[data-favorite-star]") : null;
    if (!star || star.disabled) return;
    event.preventDefault();
    var heading = document.querySelector("[data-tab-title]");
    var body = new URLSearchParams();
    body.append("url", star.getAttribute("data-url"));
    body.append("title", heading ? heading.textContent.replace(/\s+/g, " ").trim() : document.title);
    star.disabled = true;
    fetch(star.getAttribute("data-action"), {
      method: "POST",
      body: body,
      credentials: "same-origin",
      headers: { "X-CSRFToken": star.getAttribute("data-csrf") },
    })
      .then(function (response) {
        return response
          .json()
          .catch(function () {
            return {};
          })
          .then(function (data) {
            if (!response.ok || !Array.isArray(data.items)) throw new Error(data.error || FAILED);
            return data;
          });
      })
      .then(function (data) {
        star.classList.toggle("is-on", data.on);
        star.setAttribute("aria-pressed", data.on ? "true" : "false");
        star.title = data.on ? "Убрать из избранного" : "Добавить в избранное";
        var tabs = host();
        if (tabs && tabs.favoritesChanged) tabs.favoritesChanged(data.items);
      })
      .catch(function (error) {
        window.alert(error.message);
      })
      .then(function () {
        star.disabled = false;
      });
  });
})();
