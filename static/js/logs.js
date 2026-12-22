/**
 * Operation log page: client-side filtering.
 */
(function () {
    'use strict';

    document.addEventListener('DOMContentLoaded', function () {
        var input = document.getElementById('log-filter');
        var table = document.getElementById('log-table');
        var empty = document.getElementById('log-empty');
        if (!input || !table) {
            return;
        }
        var level = 'all';
        var buttons = document.querySelectorAll('[data-level]');

        function apply() {
            var term = input.value.trim().toLowerCase();
            var shown = 0;
            table.querySelectorAll('tbody tr').forEach(function (row) {
                var rowLevel = row.getAttribute('data-level');
                var levelOk = level === 'all' || rowLevel === 'WARNING' || rowLevel === 'ERROR' || rowLevel === 'CRITICAL';
                var match = levelOk && row.textContent.toLowerCase().indexOf(term) !== -1;
                row.hidden = !match;
                if (match) {
                    shown++;
                }
            });
            empty.hidden = shown > 0;
        }

        input.addEventListener('input', apply);
        buttons.forEach(function (button) {
            if (!button.closest('tr')) {
                button.addEventListener('click', function () {
                    level = button.getAttribute('data-level');
                    buttons.forEach(function (b) {
                        if (!b.closest('tr')) {
                            b.setAttribute('aria-pressed', String(b === button));
                        }
                    });
                    apply();
                });
            }
        });
    });
})();
