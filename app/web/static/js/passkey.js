// Passkey login and registration. The form carries the addresses and the CSRF token:
// <form data-passkey="prihlaseni|registrace" data-url="...">.
(function () {
  "use strict";

  function toBytes(text) {
    var bin = atob(text.replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(bin, function (c) { return c.charCodeAt(0); });
  }

  function toText(buffer) {
    var bin = "";
    new Uint8Array(buffer).forEach(function (b) { bin += String.fromCharCode(b); });
    return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  async function post(url, token, body) {
    var response = await fetch(url, {
      method: "POST",
      headers: { "X-CSRF-Token": token, "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : null,
    });
    var type = response.headers.get("content-type") || "";
    var data = type.indexOf("application/json") === 0 ? await response.json() : {};
    if (!response.ok) {
      throw new Error(data.chyba || "Požadavek se nepovedl. Obnovte stránku a zkuste to znovu.");
    }
    return data;
  }

  async function run(form) {
    var login = form.dataset.passkey === "prihlaseni";
    var token = form.elements.namedItem("csrf_token").value;
    var options = await post(form.dataset.url + "/moznosti", token);
    options.challenge = toBytes(options.challenge);
    var credential, response;
    if (login) {
      credential = await navigator.credentials.get({ publicKey: options });
      response = {
        authenticatorData: toText(credential.response.authenticatorData),
        signature: toText(credential.response.signature),
        userHandle: credential.response.userHandle ? toText(credential.response.userHandle) : null,
      };
    } else {
      options.user.id = toBytes(options.user.id);
      (options.excludeCredentials || []).forEach(function (c) { c.id = toBytes(c.id); });
      credential = await navigator.credentials.create({ publicKey: options });
      response = { attestationObject: toText(credential.response.attestationObject) };
    }
    response.clientDataJSON = toText(credential.response.clientDataJSON);
    var body = {
      klic: {
        id: credential.id,
        rawId: toText(credential.rawId),
        type: credential.type,
        response: response,
      },
    };
    var next = form.elements.namedItem("next");
    var name = form.elements.namedItem("nazev");
    if (next) body.next = next.value;
    if (name) body.nazev = name.value;
    var result = await post(form.dataset.url, token, body);
    if (new URL(result.url, location.href).pathname === location.pathname) {
      history.replaceState(null, "", result.url);
      location.reload();
    } else {
      location.assign(result.url);
    }
  }

  function message(error) {
    if (error.name === "NotAllowedError") return "Ověření bylo zrušeno nebo vypršel čas. Zkuste to znovu.";
    if (error.name === "InvalidStateError") return "Toto zařízení už přístupový klíč má.";
    if (error.name === "SecurityError") return "Přístupový klíč funguje jen na veřejné adrese aplikace.";
    return error.message;
  }

  document.querySelectorAll("form[data-passkey]").forEach(function (form) {
    var output = form.querySelector("[data-passkey-error]");
    var button = form.querySelector("button[type=submit]");
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      output.hidden = true;
      button.disabled = true;
      run(form).catch(function (error) {
        output.textContent = message(error);
        output.hidden = false;
      }).finally(function () { button.disabled = false; });
    });
    if (!window.PublicKeyCredential) {
      button.disabled = true;
      output.textContent = "Tento prohlížeč přístupové klíče nepodporuje.";
      output.hidden = false;
    }
  });
})();
