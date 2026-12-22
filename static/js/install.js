/**
 * Install page: package name suggestions (server-side search) and details link.
 */
(function () {
    'use strict';

    var PWA = window.PipWebAdmin;

    document.addEventListener('DOMContentLoaded', function () {
        var input = document.getElementById('package_name');
        var list = document.getElementById('package-suggestions');
        var status = document.getElementById('suggestion-status');
        var detailsButton = document.getElementById('view_details_btn');
        var timer = null;
        var lastTerm = '';

        function baseName(value) {
            // "uvicorn[standard]>=0.20" -> "uvicorn"
            return value.trim().split(/[\[<>=!~,;\s]/)[0];
        }

        input.addEventListener('input', function () {
            clearTimeout(timer);
            var term = baseName(input.value);
            if (term.length < 2 || term === lastTerm || input.value.trim() !== term) {
                return;
            }
            timer = setTimeout(function () {
                lastTerm = term;
                PWA.getJSON('/api/search?q=' + encodeURIComponent(term)).then(function (data) {
                    list.textContent = '';
                    (data.results || []).forEach(function (name) {
                        var option = document.createElement('option');
                        option.value = name;
                        list.appendChild(option);
                    });
                }).catch(function (error) {
                    status.textContent = '候補を取得できませんでした: ' + error.message;
                });
            }, 300);
        });

        detailsButton.addEventListener('click', function () {
            var name = baseName(input.value);
            if (!name) {
                window.alert('パッケージ名を入力してください。');
                input.focus();
                return;
            }
            window.location.href = PWA.url('/package_details?package_name=' + encodeURIComponent(name));
        });
    });
})();
