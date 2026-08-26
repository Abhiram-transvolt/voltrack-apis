/*
 * Enhances the per-endpoint grant grid on a token's admin change page:
 *   - a "Select all" / "Select none" toggle inside each section
 *   - a search box that filters endpoints by name across every section,
 *     auto-expanding any section that has a match
 *   - a "default limit" input that fills every currently-checked (granted)
 *     endpoint's limit field in one action, instead of typing the same
 *     number into every row by hand
 *
 * Written against the actual rendered admin markup (Django 5.1's <details>-
 * based collapsible fieldsets), using input[name^="grant_"/"limit_"]
 * selectors throughout since those names are the one thing guaranteed not
 * to change with an admin theme or Django version.
 */
document.addEventListener("DOMContentLoaded", function () {
  var grantInputs = document.querySelectorAll('input[name^="grant_"]');
  if (grantInputs.length === 0) return; // not the ApiAuth change form

  var codeOf = function (input) {
    return input.name.split("_")[1];
  };

  // ---- index every endpoint row once: code -> {grantRow, limitInput, label, fieldset} ----
  var rows = [];
  grantInputs.forEach(function (grantInput) {
    var code = codeOf(grantInput);
    var grantRow = grantInput.closest(".form-row");
    var limitInput = document.querySelector('input[name="limit_' + code + '"]');
    var limitRow = limitInput ? limitInput.closest(".form-row") : null;
    var label = grantRow ? grantRow.querySelector("label") : null;
    var details = grantInput.closest("details") || grantInput.closest("fieldset");

    rows.push({
      code: code,
      grantInput: grantInput,
      limitInput: limitInput,
      grantRow: grantRow,
      limitRow: limitRow,
      text: label ? label.textContent.toLowerCase() : "",
      details: details,
    });
  });

  // ---- per-section "select all / none" toggle ----
  var sectionRoot = grantInputs[0].closest("fieldset").parentElement;
  var sectionFieldsets = sectionRoot.querySelectorAll("fieldset");

  sectionFieldsets.forEach(function (fieldset) {
    var sectionGrants = fieldset.querySelectorAll('input[name^="grant_"]');
    if (sectionGrants.length === 0) return; // the base-fields fieldset, skip

    var summary = fieldset.querySelector("summary") || fieldset.querySelector("h2");
    if (!summary) return;

    var toolbar = document.createElement("div");
    toolbar.className = "endpoint-grid-section-toolbar";
    toolbar.innerHTML =
      '<button type="button" class="button" data-action="all">Select all</button> ' +
      '<button type="button" class="button" data-action="none">Select none</button> ' +
      '<span class="endpoint-grid-count"></span>';

    var updateCount = function () {
      var checked = 0;
      sectionGrants.forEach(function (g) {
        if (g.checked) checked++;
      });
      toolbar.querySelector(".endpoint-grid-count").textContent =
        checked + " / " + sectionGrants.length + " granted";
    };

    toolbar.querySelector('[data-action="all"]').addEventListener("click", function () {
      sectionGrants.forEach(function (g) {
        g.checked = true;
      });
      updateCount();
    });
    toolbar.querySelector('[data-action="none"]').addEventListener("click", function () {
      sectionGrants.forEach(function (g) {
        g.checked = false;
      });
      updateCount();
    });
    sectionGrants.forEach(function (g) {
      g.addEventListener("change", updateCount);
    });

    (summary.tagName === "SUMMARY" ? summary : fieldset).insertAdjacentElement(
      "afterend",
      toolbar
    );
    updateCount();
  });

  // ---- top toolbar: search + bulk-fill default limit ----
  var firstFieldset = document.querySelector("fieldset.module");
  var topToolbar = document.createElement("div");
  topToolbar.className = "endpoint-grid-top-toolbar";
  topToolbar.innerHTML =
    '<p class="endpoint-grid-toolbar-title">Endpoint grid tools</p>' +
    '<div class="endpoint-grid-toolbar-row">' +
    '  <label for="endpoint-search">Search endpoints:</label>' +
    '  <input type="text" id="endpoint-search" placeholder="e.g. vehicle, soc, battery…" autocomplete="off">' +
    '</div>' +
    '<div class="endpoint-grid-toolbar-row">' +
    '  <label for="endpoint-default-limit">Set limit for checked endpoints to:</label>' +
    '  <input type="number" id="endpoint-default-limit" min="0" placeholder="e.g. 60" style="width:6em">' +
    '  <label class="endpoint-grid-inline-checkbox">' +
    '    <input type="checkbox" id="endpoint-overwrite-existing"> overwrite already-set limits' +
    '  </label>' +
    '  <button type="button" class="button" id="endpoint-apply-limit">Apply to checked</button>' +
    '</div>';
  firstFieldset.insertAdjacentElement("beforebegin", topToolbar);

  // ---- search: filters rows across every section, expands matching sections ----
  var searchInput = document.getElementById("endpoint-search");
  searchInput.addEventListener("input", function () {
    var query = searchInput.value.trim().toLowerCase();

    var sectionHasMatch = new Map();

    rows.forEach(function (row) {
      var match = query === "" || row.text.indexOf(query) !== -1;
      if (row.grantRow) row.grantRow.style.display = match ? "" : "none";
      if (row.limitRow) row.limitRow.style.display = match ? "" : "none";

      if (match && row.details) {
        sectionHasMatch.set(row.details, true);
      }
    });

    if (query !== "") {
      sectionHasMatch.forEach(function (_v, details) {
        if (details.tagName === "DETAILS") details.open = true;
      });
    }
  });

  // ---- bulk-fill: applies the typed limit to every currently-checked endpoint ----
  document.getElementById("endpoint-apply-limit").addEventListener("click", function () {
    var value = document.getElementById("endpoint-default-limit").value;
    if (value === "") return;
    var overwrite = document.getElementById("endpoint-overwrite-existing").checked;

    var applied = 0;
    rows.forEach(function (row) {
      if (!row.grantInput.checked || !row.limitInput) return;
      if (row.limitInput.value !== "" && !overwrite) return; // don't clobber a deliberate value
      row.limitInput.value = value;
      applied++;
    });

    var status = document.createElement("span");
    status.className = "endpoint-grid-apply-status";
    status.textContent = " applied to " + applied + " endpoint(s)";
    var button = document.getElementById("endpoint-apply-limit");
    var old = button.parentElement.querySelector(".endpoint-grid-apply-status");
    if (old) old.remove();
    button.insertAdjacentElement("afterend", status);
  });
});
