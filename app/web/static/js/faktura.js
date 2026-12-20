// Invoice form: remove a line, keep line numbers and line totals up to date.
// Totals are computed on the server (/faktury/soucet); this only places them.
(function () {
  "use strict";

  function lines() {
    return Array.prototype.slice.call(document.querySelectorAll("#polozky .line"));
  }

  function renumber() {
    lines().forEach(function (line, i) {
      var no = line.querySelector(".line-no");
      if (no) no.textContent = "Položka " + (i + 1);
    });
  }

  function recompute() {
    var box = document.getElementById("polozky");
    if (box && window.htmx) window.htmx.trigger(box, "input");
  }

  function placeTotals() {
    var items = document.querySelectorAll("#soucet .line-totals li");
    lines().forEach(function (line, i) {
      var item = items[i];
      var sum = line.querySelector(".line-sum");
      var price = line.querySelector("input[name=cena]");
      var invalid = item ? item.getAttribute("data-stav") === "invalid" : false;
      line.classList.toggle("line-invalid", invalid);
      if (price) {
        if (invalid) price.setAttribute("aria-invalid", "true");
        else price.removeAttribute("aria-invalid");
      }
      if (!sum) return;
      sum.textContent = "";
      if (invalid) {
        var warn = document.createElement("span");
        warn.className = "warn";
        warn.textContent = "neplatné množství nebo cena";
        sum.appendChild(warn);
      } else if (item) {
        sum.textContent = item.textContent;
      }
    });
  }

  document.addEventListener("click", function (event) {
    var button = event.target.closest ? event.target.closest(".line-remove") : null;
    if (!button) return;
    var line = button.closest(".line");
    if (!line) return;
    if (lines().length > 1) {
      line.remove();
    } else {
      // The last line stays; it is only emptied.
      line.querySelectorAll("input").forEach(function (input) {
        if (input.name === "mnozstvi") input.value = "1";
        else if (input.name === "jednotka") input.value = "ks";
        else input.value = "";
      });
    }
    renumber();
    recompute();
  });

  document.addEventListener("htmx:afterSwap", function (event) {
    var target = event.detail && event.detail.target;
    if (!target) return;
    if (target.id === "polozky") renumber();
    if (target.id === "soucet" || target.closest("#soucet")) placeTotals();
  });
  document.addEventListener("htmx:afterSettle", function (event) {
    var target = event.detail && event.detail.target;
    if (target && target.id === "soucet") placeTotals();
  });
})();
