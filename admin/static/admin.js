/* Fruitcraft Admin — inline editing helpers (vanilla JS) */
(function () {
  'use strict';

  var statusEl = document.getElementById('save-status');

  function showStatus(text, ok) {
    if (!statusEl) return;
    statusEl.innerHTML = '<span class="' + (ok ? 'ok' : 'err') + '">' + text + '</span>';
  }

  /* Inline player field editor: any element with data-pid + data-field
     saves via POST /admin_api/player/<pid>/set when its value changes. */
  document.querySelectorAll('input[data-pid][data-field], select[data-pid][data-field]')
    .forEach(function (el) {
      var original = el.value;
      function save() {
        var pid = el.getAttribute('data-pid');
        var field = el.getAttribute('data-field');
        var type = el.getAttribute('data-type') || 'text';
        var value = el.value;
        if (value === original) return;
        fetch('/admin_api/player/' + pid + '/set', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'same-origin',
          body: JSON.stringify({ field: field, value: value })
        }).then(function (r) { return r.json(); }).then(function (res) {
          if (res.ok) {
            original = value;
            showStatus(field + ' saved ✓', true);
          } else {
            el.value = original;
            showStatus(field + ': ' + (res.error || 'save failed'), false);
          }
        }).catch(function (e) {
          el.value = original;
          showStatus(field + ': network error (' + e + ')', false);
        });
      }
      // dropdowns and number fields save on change, text inputs on Enter/blur
      if (el.tagName === 'SELECT') {
        el.addEventListener('change', save);
      } else {
        el.addEventListener('change', save);
        el.addEventListener('keydown', function (ev) {
          if (ev.key === 'Enter') { ev.preventDefault(); save(); }
        });
      }
    });

  /* Auto-hide flash messages after a few seconds */
  document.querySelectorAll('.flash').forEach(function (el) {
    setTimeout(function () {
      el.style.transition = 'opacity .6s';
      el.style.opacity = '0';
      setTimeout(function () { el.remove(); }, 700);
    }, 4000);
  });
})();
