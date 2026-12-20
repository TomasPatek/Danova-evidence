// Small enhancements on top of plain HTML forms. Everything works without them too
// (the content security policy allows only scripts from this folder, no inline code).
(function () {
  "use strict";

  // <form data-confirm="Uzamknout rok {rok}?">: ask before an irreversible action.
  // {name} is replaced with the current value of the form field of that name.
  document.addEventListener(
    "submit",
    function (event) {
      var form = event.target;
      if (!(form instanceof HTMLFormElement)) return;
      var text = form.getAttribute("data-confirm");
      if (!text) return;
      text = text.replace(/\{([a-z_]+)\}/g, function (match, name) {
        var field = form.elements.namedItem(name);
        return field && typeof field.value === "string" ? field.value : match;
      });
      if (!window.confirm(text)) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    },
    true
  );

  // <form data-autosubmit>: send the form as soon as a file is chosen (photo of a receipt).
  // A normal submit, so the server's answer, including an error, shows as a page.
  document.addEventListener("change", function (event) {
    var input = event.target;
    if (!(input instanceof HTMLInputElement) || input.type !== "file") return;
    var form = input.form;
    if (!form || !form.hasAttribute("data-autosubmit") || !input.files.length) return;
    form.classList.add("busy");
    if (typeof form.requestSubmit === "function") form.requestSubmit();
    else form.submit();
  });

  // A page shown as the answer to a POST (a form with errors) replaces its history entry
  // with a plain URL, so the browser's Back button never asks to resend the form.
  var replaceUrl = document.body && document.body.getAttribute("data-replace-url");
  if (replaceUrl && window.history && window.history.replaceState) {
    window.history.replaceState(null, "", replaceUrl + window.location.hash);
  }
})();
