// Forwards allowlisted incoming UTM values onto the booking form's hidden fields.
// Values are only assigned to existing input.value properties (never parsed as HTML).
(function () {
  "use strict";
  var KEYS = ["utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term"];
  var SAFE = /^[A-Za-z0-9_-]{1,64}$/;
  var params;
  try { params = new URLSearchParams(window.location.search); } catch (e) { return; }
  var forms = document.querySelectorAll("form[data-utm-forward]");
  for (var i = 0; i < forms.length; i++) {
    for (var k = 0; k < KEYS.length; k++) {
      var value = params.get(KEYS[k]);
      var input = forms[i].elements.namedItem(KEYS[k]);
      if (value === null || !SAFE.test(value) || !input || input.type !== "hidden") continue;
      input.value = value;
      input.disabled = false;
    }
  }
})();
